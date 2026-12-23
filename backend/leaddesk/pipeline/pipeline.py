"""One run: news (Tavily and RSS) → shortlist → company pages (our own scraper) → six signals → contact (Apollo or Hunter) → research on them → draft.

Each company takes one Tavily search (or a few guesses) to find its website and up to 5 page reads.
Apollo's people search is free; revealing the email costs 1 credit, and only for leads that qualify.
Hunter's search costs 1 credit and includes the emails. The two take turns, and whoever starts changes every run.
Leads that qualify also take two Tavily searches about the person.
The run's stats say what each step cost and brought: `pages/careers/notFound`, `contact/Hunter/emails`, `ms/draft` (time in all)
with `times/draft` (how often), `news/Inc42/shortlisted`, and what was paid for: `tavily/credits`, `hunterSearches`, `groq/<model>/in`. The dashboard's Performance page reads them (src/lib/pipeline.ts).
A run wants a few companies that fit (`icp_target`). While it has fewer, it makes another pass over new ones, and never lowers the bar.
Nearly all of a run is waiting for other sites, so the news searches run together and so do a few companies at a time.
"""
import re
import time
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from itertools import count

import httpx

from .. import rubrics
from ..config import Settings
from ..drafts.draft import draft, write
from ..llm import Groq
from ..scraper import evidence
from ..scraper.scraper import Scraper, outcome
from ..scraper.website import find_website
from . import feeds
from .clients import Apollo, Hunter, Tavily, TavilyError
from .contact import ApolloSource, HunterSource, find_contact, rung_of
from .person import research


PASS_NEEDS = 60  # seconds that must be left of the time budget to start another pass


def slug(key: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-") or "company"


def one_liner(home: dict) -> str:
    text = (home.get("description") or "").strip()
    if not text:
        sents = [s for s in evidence.sentences(home.get("markdown", "")) if 30 <= len(s) <= 180]
        text = sents[0] if sents else ""
    return text[:180]


@contextmanager
def timed(stats: Counter, step: str):
    started = time.monotonic()
    try:
        yield
    finally:
        stats[f"ms/{step}"] += round((time.monotonic() - started) * 1000)
        stats[f"times/{step}"] += 1


def contact_sources(settings: Settings, client: httpx.Client, stats: Counter) -> list:
    sources: list = []
    if settings.apollo_key:
        sources.append(ApolloSource(Apollo(settings.apollo_key, client), settings.apollo_reveal_emails, stats))
    if settings.hunter_key:
        sources.append(HunterSource(Hunter(settings.hunter_key, client), stats))
    return sources


def reach(lead: dict, settings: Settings, store, client: httpx.Client, model: Groq | None, log, given: dict | None = None) -> dict:
    """A saved lead that never got an email address: look again, or take the contact a person typed in (`given`), then draft.
    A run never comes back to a company it has scored, so without this one refused key leaves its leads stuck for good.
    Someone asked for this lead, so it gets an email address and a draft even in the review band."""
    if given:
        contact, headcount, note = {k: v for k, v in given.items() if v} | {"rung": rung_of(given["title"]) or 4}, None, None
    else:
        contact, headcount, note = find_contact(contact_sources(settings, client, Counter()), 0, lead["domain"], "qualify", lead["company"], log)
    patch: dict = {"contact": contact or lead.get("contact"), "contactNote": note, "headcount": headcount or lead.get("headcount")}
    if contact and contact["email"]:
        lead = lead | patch
        found = research(lead, Tavily(settings.tavily_key, client) if settings.tavily_key else None, model, log)
        if found is not None:
            contact["research"] = found
        patch["draft"] = write(lead, settings.sender_name, model, log, store.reviews())
    store.update_lead(lead["id"], patch)
    return lead | patch


def handle(news: dict, settings: Settings, store, run_id: int, client: httpx.Client, web: Scraper, tavily: Tavily | None, model: Groq | None,
           turns: Iterator[int], stats: Counter, log, sleep) -> None:
    """One company, from its name in the news to a saved lead. Several of these run at once, so each gets its own `web` and `stats`."""
    sources = contact_sources(settings, client, stats)
    name, key = news["name"], news["key"]
    searched = False  # whether Tavily answered

    def search(query: str) -> list[dict]:
        nonlocal searched
        try:
            found = tavily.search(query) if tavily else []
            searched = tavily is not None
            return found
        except (TavilyError, httpx.HTTPError) as e:
            log(f"{name}: Tavily search failed ({e}); trying the obvious addresses")
            return []

    # 1. Find the company's own website. The dashboard lists the companies of a search from this line and the one that ends each company.
    log(f"{name}: opening its website")
    with timed(stats, "site"):
        domain, home = find_website(news, web, search)
    if not domain or not home:
        log(f"{name}: couldn't confirm its website, skipped")
        if searched:  # guessing alone misses many sites, so leave those for a run that can search
            store.mark_seen(key, "no website found")
        stats["noWebsite"] += 1
        return

    # 2. Read the homepage, then up to four pages the evidence map points to.
    stats[f"site/{home['via']}"] += 1
    stats[f"pages/home/{outcome(home)}"] += 1
    pages: dict[str, dict] = {}
    if not home["markdown"]:
        # Not marked as seen, so a later run can try again: the site may only have been slow.
        log(f"{name}: https://{domain} couldn't be read ({home['error']}), skipped")
        stats["unreadable"] += 1
        return
    pages["home"] = {**home, "domain": domain}
    if not evidence.reads_b2b(home["markdown"]):
        log(f"{name} ({domain}): homepage shows no business buyer, skipped")
        store.mark_seen(key, "not B2B software")
        stats["notB2b"] += 1
        return
    with timed(stats, "pages"):
        for kind, url in evidence.plan_pages(evidence.host_of(home["url"]), home["links"]):
            sleep(settings.request_delay)
            page = web.scrape(url)
            stats[f"pages/{kind}/{outcome(page)}"] += 1
            if not page["markdown"]:
                log(f"{name}: {url} skipped ({page['error']})")
                continue
            pages[kind] = {**page, "domain": domain}

    signals, certified, fetched = evidence.judge(pages, news)
    for kind, read in zip(pages, fetched, strict=True):
        stats[f"pages/{kind}/useful"] += bool(read["found"])
    score = rubrics.score(signals)
    if certified:
        stats["certified"] += 1

    lead = {
        "id": slug(key),
        "runId": run_id,
        "company": name,
        "domain": domain,
        "sector": news["sector"],
        "stage": news["stage"],
        "stageEstimated": bool(news.get("stage_estimated")),
        "fundedOn": news["funded_on"],
        "fundingSource": news["source"],
        "newsUrl": news.get("link") or None,
        "headcount": None,
        "size": None,
        "oneLiner": one_liner(home) or f"{news['sector']} company.",
        "certified": certified,
        "signals": signals,
        "contact": None,
        "contactNote": None,
        "fetches": fetched,
    }

    # The ICP rules. The size costs a search, so it's only looked up for a company that would pass without it.
    band = rubrics.band_of(lead, settings.accept_certified)
    if band != "drop" and tavily:
        lead["size"] = evidence.company_size(name, domain, search(f'"{name}" {domain} company size number of employees'))
        band = rubrics.band_of(lead, settings.accept_certified)

    # 3. Contact: only for qualify and review. Drop skips the search (Session 2).
    if band in ("qualify", "review") and sources:
        with timed(stats, "contact"):
            lead["contact"], headcount, lead["contactNote"] = find_contact(sources, next(turns), domain, band, name, log, stats)
        lead["headcount"] = headcount
        band = rubrics.band_of(lead, settings.accept_certified)  # Apollo may know the size
    elif band == "drop":
        why = rubrics.icp(lead, settings.accept_certified)
        lead["contactNote"] = "Score under 40: contact search skipped." if why["fit"] else f"Not an ICP fit ({why['reason']}): contact search skipped."
        stats["notIcp"] += not why["fit"]

    if band == "qualify" and lead["contact"] and lead["contact"]["email"]:
        with timed(stats, "research"):
            found = research(lead, tavily, model, log, pages)
        if found is not None:
            lead["contact"]["research"] = found
            log(f"{name}: {len(found)} findings about {lead['contact']['name']}")
        with timed(stats, "draft"):
            lead["draft"] = write(lead, settings.sender_name, model, log, store.reviews())
        stats["draft/template" if lead["draft"] == draft(lead, settings.sender_name) else "draft/ai"] += 1

    with timed(stats, "save"):
        store.save_lead(run_id, key, lead)
        store.mark_seen(key, band)
    stats[f"news/{news['via']}/qualified"] += band == "qualify"
    stats["fit"] += band == "qualify" and bool((lead["contact"] or {}).get("email"))
    stats["saved"] += 1
    log(f"{name} ({domain}): {score}, {band}")


def run(settings: Settings, store, run_id: int, client: httpx.Client | None = None, sleep=time.sleep, model: Groq | None = None) -> dict:
    own_client = client is None
    client = client or httpx.Client(headers={"User-Agent": settings.user_agent}, follow_redirects=True)
    log = lambda line: store.log(run_id, line)  # noqa: E731
    stats = Counter({"stories": 0, "shortlisted": 0, "saved": 0, "fit": 0, "passes": 0, "target": settings.icp_target, "noWebsite": 0, "certified": 0, "pageCalls": 0, "apolloReveals": 0, "hunterSearches": 0})
    tavily = None

    def finish(status: str, error: str | None = None) -> None:
        """Saves the numbers with what the run used, also when it failed: those credits are gone too."""
        if tavily:
            stats["tavily/credits"] = tavily.credits
        stats.update({k: n for k, n in getattr(model, "used", {}).items() if n})
        store.finish_run(run_id, status, stats, error)

    try:
        if not settings.apollo_key and not settings.hunter_key:
            log("No Apollo or Hunter key: leads will have no contact and no draft")
        model = model or (Groq(settings.groq_key, settings.groq_model) if settings.groq_key else None)
        if not model:
            log("No Groq key: drafts use the built-in template")
        tavily = Tavily(settings.tavily_key, client) if settings.tavily_key else None

        with timed(stats, "news"):
            items = feeds.collect(client, settings.max_age_days, log, tavily, stats)
        stats["stories"] = len(items)
        started = time.monotonic()
        turns = count(run_id)  # who looks for the contact first; a run often needs only one or two, so the runs alternate too
        errors: list[str] = []

        def one(news: dict) -> Counter:
            """What this company adds to the stats. Whatever goes wrong with it stays with it."""
            mine: Counter = Counter()
            if settings.time_budget and time.monotonic() - started > settings.time_budget:
                mine["leftForNextRun"] = 1
                return mine
            web = Scraper(client, settings.user_agent, sleep)
            try:
                handle(news, settings, store, run_id, client, web, tavily, model, turns, mine, log, sleep)
            except Exception as e:
                # Not marked as seen, so the next run tries it again.
                mine["failed"] += 1
                errors.append(f"{type(e).__name__}: {e}")
                log(f"{news['name']}: failed, skipped ({errors[-1]})")
            mine["pageCalls"] = web.reads
            return mine

        tried: set[str] = set()  # some companies aren't marked as seen, so that a later run tries them again; a later pass shouldn't
        said: set[str] = set()

        def once(line: str) -> None:
            """Every pass goes through the same stories, so it would drop the same ones out loud again."""
            if line not in said:
                said.add(line)
                log(line)

        def choose() -> list[dict]:
            return feeds.shortlist(items, store.known() | tried, settings.max_new_companies, once)

        while True:
            stats["passes"] += 1
            if stats["passes"] > 1:
                log(f"{stats['fit']} of {settings.icp_target} fit so far: pass {stats['passes']} over new companies")
            picked = choose()
            if stats["passes"] > 1 and len(picked) < settings.max_new_companies:
                days = settings.max_age_days * stats["passes"]
                log(f"Looking {days} days back for more")
                extra: Counter = Counter()
                with timed(stats, "news"):
                    more = feeds.collect(client, days, log, tavily, extra)
                have = {i["link"] for i in items}
                fresh = [i for i in more if i["link"] not in have]
                items += fresh
                stats["stories"] += len(fresh)
                stats.update(f"news/{i['via']}/stories" for i in fresh)  # not `extra`: it counts the earlier stories again
                stats |= Counter({k: 1 for k in extra if k.endswith("/failed")})  # at most once a run, however many passes ask
                picked = choose()
            tried |= {news["key"] for news in picked}
            stats["shortlisted"] += len(picked)
            stats.update(f"news/{news['via']}/shortlisted" for news in picked)
            log(f"Shortlist: {len(picked)} new Series A to C companies")
            with ThreadPoolExecutor(settings.companies_at_once) as pool:
                for mine in pool.map(one, picked):
                    stats.update(mine)
            late = settings.time_budget and time.monotonic() - started > settings.time_budget - PASS_NEEDS
            if stats["fit"] >= settings.icp_target or stats["passes"] >= settings.max_passes or late or (errors and not stats["saved"]):
                break
        log(f"{stats['fit']} of {settings.icp_target} companies fit and have an email, after {stats['passes']} pass{'es' if stats['passes'] > 1 else ''}")
        if left := stats["leftForNextRun"]:
            log(f"Time limit reached: {left} companies left for the next run")
        if errors and not stats["saved"]:  # nothing worked, so it's probably not the companies
            finish("failed", errors[0])
            log(f"Stopped: {errors[0]}")
        else:
            finish("done")
            log("Run finished")
    except Exception as e:  # keep the server up and say what broke
        finish("failed", f"{type(e).__name__}: {e}")
        log(f"Stopped: {type(e).__name__}: {e}")
    finally:
        if own_client:
            client.close()
    return stats
