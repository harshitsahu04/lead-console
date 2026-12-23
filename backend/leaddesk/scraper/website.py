"""Finds a company's own website: Tavily's search results first, then the obvious addresses.

A guessed address counts only if its homepage names the company and shares words with the news story, so a
namesake in another business isn't mistaken for the company we'd be emailing. So does a search result whose
address says more than the name: for "Northwood", northwoodsoftware.com could be anyone's.
"""
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from .evidence import host_of, pick_domains, site_label

ENDINGS = (".com", ".ai", ".io", ".in", ".co")
COMMON = set("""raises raised raise secures secured bags lands closes gets funding round series million billion crore from with that this their
    will have into over than more after amid lead leads leading backed investors investor startup startups company companies platform software
    make makes helps help business businesses india indian based news says valuation capital ventures partners growth expand build your team teams""".split())


def plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def topic_words(news: dict) -> set[str]:
    """What the story is about: the headline's words, or the summary's when the headline has none.
    A summary can run to a paragraph, and its everyday words ("also", "years") are on any homepage."""
    skip = COMMON | set(re.findall(r"[a-z]+", news["name"].lower()))
    return next((w for text in (news["title"], news.get("summary", "")) if (w := set(re.findall(r"[a-z]{4,}", text.lower())) - skip)), set())


def text_of(home: dict) -> str:
    return f"{home['title']} {home['description']} {home['markdown']}".lower()


def shared(words: set[str], home: dict) -> int:
    return len(words & set(re.findall(r"[a-z]{4,}", text_of(home))))


def guesses(news: dict) -> list[str]:
    name = news["name"].lower().replace(" ", "")
    written = [name] if re.fullmatch(r"[a-z0-9-]+\.[a-z]{2,}", name) else []
    return written + [news["key"] + end for end in ENDINGS] + [f"get{news['key']}.com", f"{news['key']}hq.com"]


def settled(domain: str, home: dict, key: str) -> str:
    """Where the site really lives, when the address redirects to another one of the company's."""
    end = host_of(home["url"])
    return end if key[:6] in plain(end) else domain


def find_website(news: dict, web, search: Callable[[str], list[dict]] | None) -> tuple[str | None, dict | None]:
    """(domain, homepage), or (None, None). The homepage is empty when the site was found but can't be read now, and its
    `via` says whether the search or a guess found it."""
    key, words, unread = news["key"], topic_words(news), (None, None)
    found = pick_domains(key, search(f'"{news["name"]}" {news["sector"]} official website')) if search else []
    for domain in found:
        home = web.scrape(f"https://{domain}") | {"via": "search"}
        if not home["markdown"]:
            unread = unread if unread[0] else (domain, home)
        elif key in (site_label(domain), plain(domain)) or shared(words, home):
            return settled(domain, home, key), home

    best, best_score = unread, 0
    domains = [d for d in guesses(news) if d not in found]
    with ThreadPoolExecutor(len(domains)) as pool:
        homes = list(pool.map(lambda d: web.scrape(f"https://{d}"), domains))
    for domain, home in zip(domains, homes, strict=True):
        score = shared(words, home) if key in plain(text_of(home)) else 0
        if score > best_score:
            best, best_score = (settled(domain, home, key), home | {"via": "guess"}), score
    return best
