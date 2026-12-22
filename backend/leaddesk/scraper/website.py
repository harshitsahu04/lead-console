"""Finds a company's own website: Tavily's search results first, then the obvious addresses.

A guessed address counts only if its homepage names the company and shares words with the news story, so a
namesake in another business isn't mistaken for the company we'd be emailing.
"""
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from .evidence import host_of, pick_domain

ENDINGS = (".com", ".ai", ".io", ".in", ".co")
COMMON = set("""raises raised raise secures secured bags lands closes gets funding round series million billion crore from with that this their
    will have into over than more after amid lead leads leading backed investors investor startup startups company companies platform software
    make makes helps help business businesses india indian based news says valuation capital ventures partners growth expand build""".split())


def plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def topic_words(news: dict) -> set[str]:
    words = set(re.findall(r"[a-z]{4,}", f"{news['title']} {news.get('summary', '')}".lower()))
    return words - COMMON - set(re.findall(r"[a-z]+", news["name"].lower()))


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
    key, unread = news["key"], (None, None)
    found = pick_domain(key, search(f'"{news["name"]}" {news["sector"]} official website')) if search else None
    if found:
        home = web.scrape(f"https://{found}") | {"via": "search"}
        if home["markdown"]:
            return settled(found, home, key), home
        unread = (found, home)

    words, best, best_score = topic_words(news), unread, 0
    domains = [d for d in guesses(news) if d != found]
    with ThreadPoolExecutor(len(domains)) as pool:
        homes = list(pool.map(lambda d: web.scrape(f"https://{d}"), domains))
    for domain, home in zip(domains, homes, strict=True):
        text = f"{home['title']} {home['description']} {home['markdown']}".lower()
        score = len(words & set(re.findall(r"[a-z]{4,}", text))) if key in plain(text) else 0
        if score > best_score:
            best, best_score = (settled(domain, home, key), home | {"via": "guess"}), score
    return best
