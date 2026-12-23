"""Stage 2: read a company's own pages and score the six signals, each with a quote and its URL.

Rules only, no AI: every verdict comes from a sentence on the page that matched the rubric's
keywords, so a reviewer can check it. The evidence map decides which pages to read:
the homepage, then the security or trust page, careers, and customers or pricing.
"""
import re
from datetime import date
from urllib.parse import urlparse

from .. import rubrics

NEWS_HOSTS = (
    "techcrunch.com", "inc42.com", "entrackr.com", "yourstory.com", "economictimes", "livemint.com", "moneycontrol.com",
    "crunchbase.com", "tracxn.com", "linkedin.com", "twitter.com", "x.com", "facebook.com", "instagram.com", "youtube.com",
    "wikipedia.org", "medium.com", "news.google.com", "google.com", "bloomberg.com", "reuters.com", "forbes.com",
    "businesswire.com", "prnewswire.com", "vccircle.com", "thehindu", "indiatimes.com", "glassdoor", "ambitionbox.com",
    "pitchbook.com", "zaubacorp.com", "g2.com", "capterra.com", "apollo.io", "zoominfo.com", "dealroom.co",
)
JOB_HOSTS = ("lever.co", "greenhouse.io", "ashbyhq.com", "workable.com", "keka.com", "darwinbox", "zohorecruit", "freshteam.com")


def host_of(url: str) -> str:
    h = urlparse(url if "://" in url else f"https://{url}").hostname or ""  # without the port: it isn't part of the domain
    return h[4:] if h.startswith("www.") else h


def site_label(host: str) -> str:
    """The part of a host that names its owner: 'acme' in acme.ai and app.acme.ai."""
    return re.sub(r"[^a-z0-9]", "", host.split(".")[0] if not host.startswith("app.") else host.split(".")[1])


def pick_domains(name_key: str, results: list[dict]) -> list[str]:
    """Hosts from search results that may be the company's own site: not a news or data site, and the host carries the name."""
    picked = []
    for r in results:
        h = host_of(r["url"])
        if not h or any(n in h for n in NEWS_HOSTS):
            continue
        label = site_label(h)
        if label and (name_key[:6] in label or label in name_key) and h not in picked:
            picked.append(h)
    return picked


# ---------- text helpers ----------

def sentences(markdown: str) -> list[str]:
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", markdown)  # images
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # links -> their words
    text = re.sub(r"[#>*_`|]+", " ", text)
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [re.sub(r"\s+", " ", p).strip() for p in parts if len(p.strip()) > 3]


def quote(markdown: str, pattern: str) -> str | None:
    rx = re.compile(pattern, re.I)
    for s in sentences(markdown):
        if rx.search(s):
            return s if len(s) <= 220 else s[:217].rsplit(" ", 1)[0] + "…"
    return None


def distinct(markdown: str, words: list[str]) -> list[str]:
    low = markdown.lower()
    return [w for w in words if re.search(rf"\b{re.escape(w)}\b", low)]


# How data sites and LinkedIn word it: "Company size: 51-200 employees", "Rox has 204 employees as of Nov 26".
SIZE = re.compile(r"company size:?\s*(?P<a>[\d,]+)\s*(?:-|\u2013|to)\s*(?P<b>[\d,]+)\s*employees|\b(?:has|have|with)\s+(?:about |around |approximately |over )?(?P<n>[\d,]+)\s+employees\b", re.I)


def company_size(name: str, domain: str, results: list[dict]) -> dict | None:
    """{low, high, quote, source} from search results about this company; None when none of them says so.
    A result counts only when its title starts with the company's name and it names the site or is a company profile."""
    for r in results:
        title, text, url = r.get("title") or "", re.sub(r"\s+", " ", r.get("content") or ""), r["url"]
        profile = re.search(r"linkedin\.com/company/|tracxn\.com/d/companies/|crunchbase\.com/organization/", url)
        if not re.match(rf"{re.escape(name)}\b", title.strip(), re.I) or not (domain in text or (profile and re.sub(r"[^a-z0-9]", "", name.lower()) in re.sub(r"[^a-z0-9]", "", url.lower()))):
            continue
        if m := SIZE.search(text):
            n = lambda k: int(m.group(k).replace(",", ""))  # noqa: B023, E731
            low, high = (n("n"), n("n")) if m.group("n") else (n("a"), n("b"))
            return {"low": low, "high": high, "quote": m.group(0).strip(), "source": url}
    return None


# ---------- which pages to read ----------

PAGE_KINDS = [
    ("security", r"/(security|trust|trust-center|compliance)(/|$)|^trust\.", "/security"),
    ("careers", r"/(careers|jobs|join-us|work-with-us|hiring)(/|$)|^(careers|jobs)\.", "/careers"),
    ("customers", r"/(customers|case-studies|customer-stories|clients)(/|$)", None),
    ("pricing", r"/(pricing|plans)(/|$)", None),
]


def plan_pages(domain: str, home_links: list[str]) -> list[tuple[str, str]]:
    """Up to FETCH_LIMIT pages beyond the homepage, preferring links the homepage actually has."""
    chosen: list[tuple[str, str]] = []
    for kind, rx, guess in PAGE_KINDS:
        if kind == "pricing" and any(k == "customers" for k, _ in chosen):
            continue  # pricing only stands in when there's no customers page
        hit = None
        for link in home_links:
            h = host_of(link)
            own = h == domain or h.endswith("." + domain)
            jobs = kind == "careers" and any(j in h for j in JOB_HOSTS)
            if not (own or jobs):
                continue
            path = urlparse(link).path.lower() or "/"
            if re.search(rx, path) or re.search(rx, h):
                hit = link.split("#")[0]
                break
        if not hit and guess:
            hit = f"https://{domain}{guess}"
        if hit and all(hit != u for _, u in chosen):
            chosen.append((kind, hit))
    return chosen[: rubrics.FETCH_LIMIT]


# ---------- B2B software? (evidence map, row 2) ----------

B2B_SIGNS = re.compile(
    r"\b(book a demo|request a demo|get a demo|schedule a demo|see a demo|talk to sales|contact sales|for teams|for businesses|"
    r"for enterprises?|enterprise|b2b|api|apis|sdk|integrations?|our customers|our clients|case stud(y|ies)|pricing|"
    r"start (a )?free trial|platform for|workflow|dashboard)\b",
    re.I,
)


def reads_b2b(markdown: str) -> str | None:
    """The sentence that shows a business buyer, or None when the homepage shows none."""
    return quote(markdown, B2B_SIGNS.pattern)


# ---------- the six signals ----------

CERT = r"\b(soc ?2|iso[ /]?(iec )?27001)\b"
CERT_DONE = (
    r"\b(certified|certification achieved|compliant|type (ii|2) (report|audit|attested)|attestation|audited|"
    r"holds?|maintains?|achieved|obtained|earned|completed|received|compliance demonstrates?)\b"
)
CERT_TYPE = r"\bsoc ?2,? \(?type ?(ii?|1|2)\b[^?]*$"  # only a report has a type, so naming one is enough, except in a question
CERT_PENDING = r"\b(in progress|working towards|working toward|pursuing|preparing|not yet|underway|on track|coming soon|soon|planned|roadmap)\b"
CERT_FOR_BUYERS = r"\b(help(s|ing)?|get(s|ting)?|mak(e|es|ing)) (you|your|teams|companies|customers|businesses|startups|organi[sz]ations)\b"  # what they sell


def certified_quote(markdown: str) -> str | None:
    for s in sentences(markdown):
        if not re.search(CERT, s, re.I) or re.search(CERT_PENDING, s, re.I) or re.search(CERT_FOR_BUYERS, s, re.I):
            continue
        if re.search(CERT_DONE, s, re.I) or re.search(CERT_TYPE, s, re.I):
            return s[:220]
    return None


JOB_LINE = re.compile(r"\b(engineer|developer|manager|lead|designer|analyst|executive|specialist|head of|architect|scientist|associate|intern)\b", re.I)


def open_roles(markdown: str) -> int:
    lines = [line for line in sentences(markdown) if len(line) < 90 and JOB_LINE.search(line)]
    return len(set(lines))


# A page that is there but gave us no text may well name a certificate, so this isn't "none found".
UNREAD_SECURITY = "Their security or trust page couldn't be read, so it's unknown whether they're certified."


def none() -> dict:
    return {"verdict": "none"}


def judge(pages: dict[str, dict], news: dict, unread: dict[str, str] | None = None) -> tuple[dict, bool, list[dict]]:
    """pages: kind -> {url, markdown}; unread: kind -> url of a page that exists but couldn't be read.
    Returns (signals, certified, fetches)."""
    signals = {k: none() for k in rubrics.WEIGHTS}
    found: dict[str, list[str]] = {p["url"]: [] for p in pages.values()}

    def mark(sig: str, verdict: str, evidence: str, url: str):
        cur = signals[sig]["verdict"]
        if rubrics.VERDICT_SHARE[verdict] > rubrics.VERDICT_SHARE[cur]:
            signals[sig] = {"verdict": verdict, "evidence": evidence, "source": url}
            if url in found and sig not in found[url]:
                found[url].append(sig)

    # Already certified? Any page counts. It's scored like the others, and the email talks about keeping the certificate up.
    named = next(((q, p["url"]) for p in pages.values() if (q := certified_quote(p["markdown"]))), None)
    if named:
        found[named[1]].append("certified")

    # Certification need: a certificate to keep up, or a security or trust page read with none named.
    sec = pages.get("security")
    if named:
        mark("certGap", "strong", *named)
    elif sec and sec["markdown"].strip():
        pending = quote(sec["markdown"], CERT)
        mark("certGap", "strong", pending or "Security page names no SOC 2 or ISO 27001 certification.", sec["url"])
    elif unread and "security" in unread:
        mark("certGap", "partial", UNREAD_SECURITY, unread["security"])
    else:
        home = pages["home"]
        mark("certGap", "partial", "No security page found; assumed not certified.", home["url"])

    for kind, p in pages.items():
        md, url = p["markdown"], p["url"]
        # Active compliance intent: GRC or security hiring, or SOC 2 work under way.
        q = quote(md, r"\b(grc|governance,? risk|compliance (lead|manager|analyst|engineer|officer)|security engineer|information security|infosec)\b")
        if q:
            mark("compliance", "strong", q, url)
        else:
            q = quote(md, rf"{CERT}.*{CERT_PENDING}|{CERT_PENDING}.*{CERT}")
            if q:
                mark("compliance", "strong", q, url)
            else:
                q = quote(md, r"\b(compliance|audit|risk management|data protection)\b")
                if q:
                    mark("compliance", "partial", q, url)
        # Enterprise buyer pressure: enterprise tier or named large customers.
        q = quote(md, r"\b(fortune 500|enterprise (plan|tier|customers|clients)|trusted by .{0,60}(bank|enterprise|fortune|global))")
        if q:
            mark("enterprise", "strong", q, url)
        elif kind in ("pricing", "customers") and (q := quote(md, r"\benterprise\b")):
            mark("enterprise", "strong", q, url)
        elif q := quote(md, r"\b(enterprise|trusted by|case stud(y|ies)|banks?)\b"):
            mark("enterprise", "partial", q, url)
        # Security-sensitive buyers: payments, health, lending, personal data.
        words = distinct(md, ["payments", "payroll", "health", "healthcare", "patient", "kyc", "pii", "personal data", "financial data", "lending", "banking", "insurance", "hipaa", "pci"])
        if words:
            q = quote(md, r"\b(" + "|".join(re.escape(w) for w in words) + r")\b")
            if q:
                mark("sensitive", "strong" if len(words) >= 2 else "partial", q, url)
        # Cloud-native stack.
        words = distinct(md, ["aws", "amazon web services", "gcp", "google cloud", "azure", "kubernetes", "terraform", "docker"])
        if words:
            q = quote(md, r"\b(" + "|".join(re.escape(w) for w in words) + r")\b")
            if q:
                mark("cloud", "strong" if len(words) >= 2 else "partial", q, url)

    # Growth momentum: a fresh round, and 5+ open roles makes it strong.
    roles = open_roles(pages["careers"]["markdown"]) if "careers" in pages else 0
    fresh = news.get("funded_on") and (date.today() - date.fromisoformat(news["funded_on"])).days <= rubrics.GROWTH_WINDOW_DAYS
    if fresh:
        text = f"{news['title']} ({news['source']}, {news['funded_on']})."
        if news.get("stage_estimated") and news.get("round_usd_m"):
            text += f" Round not named; ${news['round_usd_m']:.0f}M suggests {news['stage']}."
        if roles >= 5:
            mark("growth", "strong", f"{text} About {roles} open roles on the careers page.", pages["careers"]["url"])
        else:
            mark("growth", "partial", text, news.get("link") or pages["home"]["url"])

    return signals, named is not None, fetch_list(pages, found)


def fetch_list(pages: dict[str, dict], found: dict[str, list[str]]) -> list[dict]:
    out = []
    for p in pages.values():
        u = urlparse(p["url"])
        path = (u.path or "/") if host_of(p["url"]).endswith(p.get("domain", "")) else p["url"]
        out.append({"path": path, "found": found.get(p["url"], [])})
    return out
