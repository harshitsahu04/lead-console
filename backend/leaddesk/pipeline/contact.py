"""Stage 3: the contact ladder. Apollo and Hunter take turns finding the person, and stand in for each other."""
import re
import time
from collections import Counter

import httpx

from .. import rubrics
from .clients import Apollo, Hunter
from .person import career

NO_CREDITS = {402, 429}
MEANS = {"Hunter": {400: " (it can't search for this name or site)", 401: " (the key was refused)", 451: " (this person asked not to be found, so don't add them)"},
         "Apollo": {403: " (this key may not search people: it needs a master key and an Apollo plan with API access)"}}


def meaning(source: str, code: int) -> str:
    return " (rate limit or credits used up)" if code in NO_CREDITS else MEANS.get(source, {}).get(code, "")


def doubt(found: dict) -> str:
    """What to know before trusting an address from Hunter, or ''."""
    if (found.get("verification") or {}).get("status") == "valid":
        return ""
    how = "worked this address out from the company's usual pattern" if found.get("provenance") == "inferred" else "found this address but couldn't confirm it"
    return f"Hunter {how} ({found.get('score') or 0}% sure), so it may bounce."


def rung_of(title: str) -> int | None:
    t = f" {title.lower()} "
    for rung, words in rubrics.LADDER.items():
        for w in words:
            if re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", t):
                return rung
    return None


def pick(people: list[dict], headcount: int | None) -> tuple[dict, int] | None:
    """Highest rung that exists. Under ~50 people, go to the CTO or a founder (rungs 3 and 4)."""
    ranked = [(rung_of(p.get("title") or ""), p) for p in people]
    ranked = [(r, p) for r, p in ranked if r]
    if headcount and headcount < rubrics.EARLY_STAGE_HEADCOUNT:
        early = [(r, p) for r, p in ranked if r >= 3]
        ranked = early or ranked
    if not ranked:
        return None
    r, p = min(ranked, key=lambda rp: rp[0])
    return p, r


def all_titles() -> list[str]:
    return [t for words in rubrics.LADDER.values() for t in words]


class ApolloSource:
    """Searching is free and hides the email; revealing it costs a credit, so only for leads that qualify."""

    name = "Apollo"

    def __init__(self, client: Apollo, reveal: bool, stats: dict):
        self.client, self.reveal, self.stats = client, reveal, stats

    def find(self, domain: str, qualified: bool) -> tuple[dict, int | None] | None:
        people = self.client.search_people(domain, all_titles())
        chosen = pick(people, None)
        if not chosen:
            return None
        person, rung = chosen
        contact = {"name": " ".join(x for x in [person.get("first_name"), person.get("last_name") or person.get("last_name_obfuscated")] if x),
                   "title": person.get("title") or "", "email": "", "rung": rung}
        headcount = None
        if qualified and self.reveal and person.get("id"):
            full = self.client.reveal(person["id"], domain)
            self.stats["apolloReveals"] += 1
            contact["name"] = full.get("name") or contact["name"]
            contact["email"] = full.get("email") or ""
            if past := career(full):
                contact["career"] = past
            if size := (full.get("organization") or {}).get("estimated_num_employees"):
                headcount = int(size)
                # Early-stage rule: re-pick with the real headcount.
                again = pick(people, headcount)
                if again and again[0] is not person:
                    contact["note"] = f"Under {rubrics.EARLY_STAGE_HEADCOUNT} people: the CTO or a founder fits better ({again[0].get('title')})."
        if not contact["email"]:
            contact["note"] = contact.get("note") or "Email not revealed yet."
        return contact, headcount


class HunterSource:
    """One search gives names, titles and emails together. It doesn't say how big the company is."""

    name = "Hunter"

    def __init__(self, client: Hunter, stats: dict):
        self.client, self.stats = client, stats

    def find(self, domain: str, qualified: bool) -> tuple[dict, int | None] | None:
        people = self.client.people(domain)
        self.stats["hunterSearches"] += bool(people)
        usable = [p | {"title": p.get("position")} for p in people
                  if p.get("value") and p.get("first_name") and p.get("last_name") and (p.get("verification") or {}).get("status") != "invalid"]
        chosen = pick(usable, None)
        if not chosen:
            return None
        person, rung = chosen
        contact = {"name": f"{person['first_name']} {person['last_name']}", "title": person["title"], "email": person["value"], "rung": rung}
        if person.get("provenance") == "inferred" and (person.get("verification") or {}).get("status") != "valid":
            contact["note"] = f"Hunter worked this address out from the company's usual pattern ({person.get('confidence') or 0}% sure), so it may bounce."
        return contact, None


def find_contact(sources: list, turn: int, domain: str, band: str, company: str, log,
                 stats: Counter | None = None) -> tuple[dict | None, int | None, str | None]:
    """The person, the headcount if known, and why there's nobody. `turn` says who looks first; the other steps in
    when the first one fails, knows nobody on the ladder, or has no email for a lead that qualifies."""
    stats = Counter() if stats is None else stats
    first = turn % len(sources)
    nameless, trouble, empty = None, [], []
    for source in sources[first:] + sources[:first]:
        at = f"contact/{source.name}"
        stats[f"{at}/asked"] += 1
        stats[f"{at}/wanted"] += band == "qualify"  # emails are only looked for then
        started = time.monotonic()
        try:
            found = source.find(domain, band == "qualify")
        except httpx.HTTPStatusError as e:
            code = e.response.status_code
            stats[f"{at}/failed"] += 1
            trouble.append(f"{source.name} answered {code}{meaning(source.name, code)}")
        except httpx.HTTPError as e:
            stats[f"{at}/failed"] += 1
            trouble.append(f"{source.name} didn't answer ({type(e).__name__})")
        else:
            if not found:
                empty.append(source.name)
                continue
            contact, headcount = found
            contact["foundBy"] = source.name
            stats[f"{at}/found"] += 1
            stats[f"{at}/emails"] += band == "qualify" and bool(contact["email"])
            if contact["email"] or band != "qualify":
                _report(trouble, company, log)
                return contact, headcount, None
            nameless = nameless or (contact, headcount)
        finally:
            stats[f"{at}/ms"] += round((time.monotonic() - started) * 1000)
    _report(trouble, company, log)
    if nameless:
        return *nameless, None
    nobody = f"No one on the ladder in {' or '.join(empty)}: human triage." if empty else "Contact not looked up."
    return None, None, " ".join([*(f"{t}." for t in trouble), nobody])


def _report(trouble: list[str], company: str, log) -> None:
    for t in trouble:
        log(f"{company}: {t}")
