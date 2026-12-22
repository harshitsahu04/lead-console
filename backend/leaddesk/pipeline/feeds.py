"""Stage 1: read funding news and shortlist Series A to C B2B software companies.

Stories come from Tavily's news search, Google News RSS, TechCrunch's venture feed and Inc42's feed for
Indian rounds. A source that fails is logged and skipped; the run carries on.
"""
import html
import re
import urllib.parse
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import httpx

from .. import rubrics
from .clients import Tavily, TavilyError

GOOGLE = "Google News RSS"

# Worded like headlines: in tests on 21 Dec 2026 these returned up to 20 dated stories each, while
# keyword-style queries often returned fewer than 5.
NEWS_QUERIES = [
    "SaaS startup raises Series A round led by",
    "B2B software startup raises Series B funding",
    "startup raises Series C",
    "AI software company raises $ million Series A",
    "Indian startup raises Series A crore",
    "Indian B2B software startup raises Series B funding",
]
GOOGLE_NEWS_QUERIES = [
    '"Series A" SaaS raises',
    '"Series B" SaaS raises',
    '"Series C" SaaS raises',
    '"Series A" OR "Series B" B2B startup raises India',
]
FEEDS = [
    ("TechCrunch", "https://techcrunch.com/category/venture/feed/"),
    ("Inc42", "https://inc42.com/feed/"),
]


def google_news_url(query: str, days: int) -> str:
    q = urllib.parse.quote(f"{query} when:{days}d")
    return f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"


def clean(text: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return re.sub(r"\s+", " ", text).strip()


def parse_rss(xml_text: str, source: str) -> list[dict]:
    items = []
    root = ET.fromstring(xml_text)
    for it in root.iter("item"):
        def g(tag: str, it=it) -> str:
            el = it.find(tag)
            return (el.text or "").strip() if el is not None and el.text else ""

        title = clean(g("title"))
        if source == GOOGLE:
            title = without_publisher(title)
        items.append({"title": title, "link": g("link"), "summary": clean(g("description")),
                      "published": iso_day(g("pubDate")), "source": source})
    return items


def without_publisher(title: str) -> str:
    """'Acme raises $20M - TechCrunch' without the publisher Google and Tavily add."""
    return re.sub(r"\s+-\s+[^-]+$", "", title)


def iso_day(text: str | None) -> str:
    """'Tue, 11 Mar 2025 17:00:00 GMT' or '2025-03-11T17:00:00Z' as '2025-03-11'; '' when it's neither."""
    text = (text or "").strip()
    if re.match(r"\d{4}-\d{2}-\d{2}", text):
        return text[:10]
    try:
        return parsedate_to_datetime(text).date().isoformat()
    except (TypeError, ValueError):
        return ""


def from_tavily(result: dict) -> dict:
    return {"title": without_publisher(clean(result.get("title", ""))), "link": result.get("url", ""), "summary": clean(result.get("content", "")),
            "published": iso_day(result.get("published_date")), "source": "Tavily"}


def collect(client: httpx.Client, days: int, log, tavily: Tavily | None = None, stats: Counter | None = None) -> list[dict]:
    """Each story's `via` is the search or feed it came from. `stats` counts what each of them brought."""
    stats = Counter() if stats is None else stats
    since = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
    items: list[dict] = []
    if not tavily:
        log("No Tavily key: reading only the RSS feeds")
    sources = [(GOOGLE, google_news_url(q, days)) for q in GOOGLE_NEWS_QUERIES] + FEEDS

    def read(url: str) -> str:
        r = client.get(url, timeout=20)
        r.raise_for_status()
        return r.text

    # All at the same time: a Tavily news search takes 3 to 7 seconds, and most of that is waiting.
    queries = NEWS_QUERIES if tavily else []
    with ThreadPoolExecutor(len(queries) + len(sources)) as pool:
        searches = [pool.submit(tavily.news, q, since) for q in queries]
        reads = [pool.submit(read, url) for _, url in sources]
        refused = set()
        for query, search in zip(queries, searches, strict=True):
            try:
                got = [from_tavily(r) | {"via": query} for r in search.result()]
                log(f"Tavily: {len(got)} stories for '{query}'")
                stats[f"news/{query}/stories"] += len(got)
                items += got
            except TavilyError as e:
                stats[f"news/{query}/failed"] += 1
                if str(e) not in refused:  # a refused key or used-up credits is the same answer for every search
                    log(f"Tavily: no answer to some searches ({e})")
                refused.add(str(e))
            except (httpx.HTTPError, ValueError) as e:
                stats[f"news/{query}/failed"] += 1
                log(f"Tavily: skipped '{query}' ({type(e).__name__})")
        for (source, _), page in zip(sources, reads, strict=True):
            try:
                got = [i | {"via": source} for i in parse_rss(page.result(), source)]
                log(f"{source}: {len(got)} stories")
                stats[f"news/{source}/stories"] += len(got)
                items += got
            except (httpx.HTTPError, ET.ParseError) as e:
                stats[f"news/{source}/failed"] += 1
                log(f"{source}: skipped ({type(e).__name__})")
    # Two searches can return the same story; count it once.
    items = list({i["link"]: i for i in items}.values())
    return [i for i in items if not i["published"] or i["published"] >= since]


# "Acme raises $20M Series B", "Bengaluru-based Acme secures ...", "SaaS startup Acme bags ...", "Acme Raises ..."
NAME_PATTERNS = [
    re.compile(r"^(?:[\w\-]+-based\s+)?(?:(?:[\w\-]+\s+){0,3}(?i:startup|platform|company|firm|insurtech|fintech)\s+)?(?P<name>[A-Z][\w.&'\-]*(?:\s+[A-Z][\w.&'\-]*){0,3})\s+(?i:raises|raised|secures|secured|bags|lands|closes|nets|gets|picks up|scores)\b"),
]
ROUND_RE = re.compile(r"\b(pre-?series\s*[a-z]\b|series\s*[a-f]\b|pre-?seed|seed|angel|ipo|debt)", re.I)
SECTOR_WORDS = [
    ("payments infrastructure", "Payments infrastructure"), ("payroll", "Payroll software"), ("lending", "Lending software"),
    ("fintech", "Fintech"), ("workflow automation", "Workflow automation"), ("hr tech", "HR tech"),
    ("hrtech", "HR tech"), ("healthtech", "Health tech"), ("cybersecurity", "Cybersecurity"), ("devtools", "Developer tools"),
    ("developer platform", "Developer tools"), ("crm", "CRM"), ("analytics", "Analytics"), ("logistics", "Logistics software"),
    ("legal", "Legal tech"), ("edtech", "Ed tech"), ("ai", "AI software"), ("saas", "SaaS"),
]


def extract_name(title: str) -> str | None:
    for pat in NAME_PATTERNS:
        m = pat.search(title.strip())
        if m:
            name = m.group("name").strip(" -:'\"")
            if name.lower() in {"startup", "the", "this", "indian", "saas", "first in", "all purpose", "how", "why", "what", "who"}:
                return None
            if 1 < len(name) <= 40:
                return name
    return None


def detect_round(text: str) -> str | None:
    m = ROUND_RE.search(text)
    return re.sub(r"\s+", " ", m.group(1).lower()) if m else None


def sector_of(text: str) -> str:
    low = text.lower()
    for word, label in SECTOR_WORDS:
        if re.search(rf"\b{re.escape(word)}\b", low):
            return label
    return "B2B software"


# Headlines rarely name the buyer, so stage 1 only rules out what is plainly not a fit; the company's own
# site settles "B2B software?" in stage 2 (evidence map, row 2).
TECH_WORDS = rubrics.B2B_KEYWORDS + [
    "ai", "a.i.", "platform", "software", "api", "apis", "cloud", "data", "fintech", "infrastructure", "infra",
    "automation", "analytics", "enterprise", "security", "compliance", "workflow", "developer", "agentic", "agents",
    "llm", "genai", "machine learning", "tech", "techstartup", "regtech", "insurtech", "healthtech", "legaltech",
    "martech", "adtech", "hrms", "erp", "payments", "lending", "observability", "devops",
]
INVESTOR_WORDS = re.compile(r"\b(ventures|capital|partners|fund|vc|investments|holdings|asset management|securities|angels?)\b", re.I)
FUND_NEWS = re.compile(r"\b(fund (i|ii|iii|iv|v)\b|new fund|maiden fund|closes? (its )?(\w+ )?fund|corpus|lp commitments?)", re.I)
AMOUNT = re.compile(
    r"(?:(?P<usd>\$|usd\s?|us\$)\s?(?P<n1>\d+(?:\.\d+)?)\s?(?P<u1>million|mn|m|billion|bn|b)\b)"
    r"|(?:(?P<inr>₹|rs\.?\s?|inr\s?)\s?(?P<n2>\d+(?:,\d+)*(?:\.\d+)?)\s?(?P<u2>crore|cr|lakh|million|mn)\b)",
    re.I,
)


def amount_usd_m(text: str) -> float | None:
    """The round size in US$ millions, from '$30M', '$1.2 Bn', 'Rs 250 Cr' or '₹40 crore'. Rough INR rate."""
    m = AMOUNT.search(text)
    if not m:
        return None
    if m.group("usd"):
        n, u = float(m.group("n1")), m.group("u1").lower()
        return n * 1000 if u in ("billion", "bn", "b") else n
    n, u = float(m.group("n2").replace(",", "")), m.group("u2").lower()
    if u in ("crore", "cr"):
        return n * 10 / 85  # 1 crore = 10 million rupees
    if u == "lakh":
        return n * 0.1 / 85
    return n / 85  # rupee millions


def stage_from_amount(usd_m: float) -> str | None:
    """Typical round sizes: A about $2–15M, B about $15–40M, C about $40–120M."""
    if 2 <= usd_m < 15:
        return "series a"
    if 15 <= usd_m < 40:
        return "series b"
    if 40 <= usd_m <= 120:
        return "series c"
    return None


def passes(name: str, text: str) -> tuple[bool, str, bool]:
    """(ok, round or reason, round_estimated). `text` is every story about this company, joined."""
    low = text.lower()
    if INVESTOR_WORDS.search(name) or FUND_NEWS.search(low):
        return False, "an investor or fund, not a company", False
    if any(k in low for k in rubrics.CONSUMER_KEYWORDS):
        return False, "consumer business", False
    estimated = False
    rnd = detect_round(low)
    if not rnd:
        usd = amount_usd_m(low)
        rnd = stage_from_amount(usd) if usd else None
        if not rnd:
            return False, "no round named and no amount in the A to C range" if not usd else f"round size ${usd:.0f}M is outside A to C", False
        estimated = True
    if any(p in rnd for p in rubrics.ROUNDS_REJECTED) or rnd not in rubrics.ROUNDS_ALLOWED:
        return False, f"round is {rnd}", False
    if not any(re.search(rf"(?<![a-z]){re.escape(k)}(?![a-z])", low) for k in TECH_WORDS):
        return False, "no sign of a tech or software business", False
    return True, rnd, estimated


def norm_name(name: str) -> str:
    s = name.lower()
    s = re.sub(r"\b(inc|ltd|pvt|private|limited|technologies|technology|labs|hq)\b", " ", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def shortlist(items: list[dict], known: set[str], limit: int, log) -> list[dict]:
    # Group the stories by company first: the newest headline may not name the round while an older one does.
    groups: dict[str, dict] = {}
    for it in sorted(items, key=lambda i: i["published"], reverse=True):
        name = extract_name(it["title"])
        key = norm_name(name) if name else ""
        if not key or key in known:
            continue  # Masterclass II: a repeat run must bring new companies
        g = groups.setdefault(key, {"name": name, "items": []})
        g["items"].append(it)

    picked = []
    for key, g in groups.items():
        text = " ".join(f"{i['title']} {i['summary']}" for i in g["items"])
        ok, why, estimated = passes(g["name"], text)
        newest = g["items"][0]
        if not ok:
            log(f"Shortlist: dropped {g['name']} ({why}): {newest['title'][:90]}")
            continue
        named = next((i for i in g["items"] if detect_round(f"{i['title']} {i['summary']}".lower())), newest)
        picked.append({
            **named,
            "name": g["name"],
            "key": key,
            "stage": why.title(),
            "stage_estimated": estimated,
            "round_usd_m": amount_usd_m(text.lower()),
            "sector": sector_of(text),
            "funded_on": named["published"] or date.today().isoformat(),
        })
        if len(picked) >= limit:
            break
    return picked
