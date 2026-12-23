"""Thin clients for Tavily (news and web search), and Apollo and Hunter (the person to email).

All take an httpx.Client so tests can swap in recorded responses.
"""
import threading

import httpx

TAVILY = "https://api.tavily.com"
APOLLO = "https://api.apollo.io/api/v1"
HUNTER = "https://api.hunter.io/v2"


class TavilyError(Exception):
    pass


class Tavily:
    def __init__(self, key: str, client: httpx.Client):
        self.client = client
        self.headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        self.credits = 0  # used so far: a basic search is 1, and a refused one is free
        self.lock = threading.Lock()

    def _search(self, body: dict) -> list[dict]:
        r = self.client.post(f"{TAVILY}/search", json={**body, "search_depth": "basic"}, headers=self.headers, timeout=30)
        why = {401: "Tavily key was refused", 429: "Tavily rate limit hit", 432: "Tavily credits are used up", 433: "Tavily pay-as-you-go limit reached"}
        if r.status_code in why:
            raise TavilyError(why[r.status_code])
        r.raise_for_status()
        with self.lock:  # the news searches run together
            self.credits += 1
        return [x for x in r.json().get("results") or [] if x.get("url")]

    def news(self, query: str, since: str, limit: int = 20) -> list[dict]:
        """News stories published since a date (YYYY-MM-DD), each with its publish date. 1 credit."""
        found = self._search({"query": query, "topic": "news", "start_date": since, "max_results": limit})
        return [x for x in found if x.get("title")]

    def search(self, query: str, limit: int = 5) -> list[dict]:
        """Web pages, used to find a company's own site. 1 credit."""
        return self._search({"query": query, "topic": "general", "max_results": limit})


class Apollo:
    def __init__(self, key: str, client: httpx.Client):
        self.client = client
        self.headers = {"x-api-key": key, "Content-Type": "application/json", "Cache-Control": "no-cache"}

    def search_people(self, domain: str, titles: list[str]) -> list[dict]:
        """People at a company with ladder titles. Uses no credits and returns no emails."""
        params = [("q_organization_domains_list[]", domain), ("include_similar_titles", "true"), ("per_page", "25"), ("page", "1")]
        params += [("person_titles[]", t) for t in titles]
        r = self.client.post(f"{APOLLO}/mixed_people/api_search", params=params, headers=self.headers, timeout=30)
        r.raise_for_status()
        return r.json().get("people") or []

    def reveal(self, person_id: str, domain: str) -> dict:
        """Full name, work email and company size for one person. 1 credit when an email is found."""
        params = {"id": person_id, "domain": domain, "reveal_personal_emails": "false", "reveal_phone_number": "false"}
        r = self.client.post(f"{APOLLO}/people/match", params=params, headers=self.headers, timeout=30)
        r.raise_for_status()
        return r.json().get("person") or {}


class Hunter:
    def __init__(self, key: str, client: httpx.Client):
        self.client = client
        self.headers = {"X-API-KEY": key}

    def people(self, domain: str) -> list[dict]:
        """Up to 10 named people at a company, with their emails. 1 credit when there's at least one.

        No job title, seniority, location or verification filter: from 12 Jan 2027 those cost a credit per email.
        """
        params = {"domain": domain, "type": "personal", "department": "executive,it,management,legal", "required_field": "full_name,position", "limit": "10"}
        r = self.client.get(f"{HUNTER}/domain-search", params=params, headers=self.headers, timeout=30)
        r.raise_for_status()
        return (r.json().get("data") or {}).get("emails") or []

    def email_of(self, name: str, domain: str) -> dict | None:
        """One named person's address: {email, score, position, provenance, verification}, or None. 1 credit when there's one."""
        r = self.client.get(f"{HUNTER}/email-finder", params={"full_name": name, "domain": domain}, headers=self.headers, timeout=30)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        data = r.json().get("data") or {}
        return data if data.get("email") else None
