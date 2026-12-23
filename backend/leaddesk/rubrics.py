"""The three rubrics from Session 2, kept in step with the dashboard's src/lib/rubrics.ts, and the ICP rules from Session 5."""
import re

WEIGHTS = {"enterprise": 25, "compliance": 25, "growth": 15, "certGap": 15, "sensitive": 10, "cloud": 10}
VERDICT_SHARE = {"strong": 1.0, "partial": 0.5, "none": 0.0}
FETCH_LIMIT = 4  # fetches beyond the homepage
GROWTH_WINDOW_DAYS = 548  # funded in the last 18 months


def score(signals: dict) -> int:
    # Each signal is rounded half up first, as the dashboard does, so the points shown add up to the score.
    return sum(int(WEIGHTS[k] * VERDICT_SHARE[v["verdict"]] + 0.5) for k, v in signals.items())


def band(score_: int) -> str:
    """A certificate changes nothing here: a certified company still has to keep it up."""
    if score_ >= 70:
        return "qualify"
    if score_ >= 40:
        return "review"
    return "drop"


# Session 5's ICP definition. The round and "B2B software?" are settled before a company is saved (feeds.py, evidence.py);
# what is left is checked here, each time a lead is shown, so a changed rule applies to the saved ones too.
SIZE_BAND = (50, 200)
SIZE_CLOSE = (40, 250)  # "reasonably close": 45 and 220 people pass, 600 doesn't
CONSUMER_BUYERS = re.compile(r"\b(young|retail|individual|everyday|new) (investors|traders|savers)\b|\bpersonal finance\b|\b(shoppers|gamers|students|parents|travellers|travelers|diners)\b", re.I)


def size_of(lead: dict) -> tuple[int, int] | None:
    if n := lead.get("headcount"):
        return n, n
    s = lead.get("size")
    return (s["low"], s["high"]) if s else None


def icp(lead: dict, accept_certified: bool = False) -> dict:
    """{fit, reason}: the first rule that rules the company out, or what was close or couldn't be checked."""
    if CONSUMER_BUYERS.search(lead.get("oneLiner") or ""):
        return {"fit": False, "reason": "not B2B SaaS"}
    if lead.get("certified") and not accept_certified:
        return {"fit": False, "reason": "already certified"}
    size = size_of(lead)
    if not size:
        return {"fit": True, "reason": "size not found, so not checked"}
    low, high = size
    shown = f"{low} people" if low == high else f"{low} to {high} people"
    band_ = f"{SIZE_BAND[0]} to {SIZE_BAND[1]}"
    if high < SIZE_CLOSE[0] or low > SIZE_CLOSE[1]:
        return {"fit": False, "reason": f"{shown}, far outside {band_}"}
    if high < SIZE_BAND[0] or low > SIZE_BAND[1]:
        return {"fit": True, "reason": f"{shown}, just outside {band_} but close enough"}
    return {"fit": True, "reason": f"{shown}, within {band_}" if SIZE_BAND[0] <= low and high <= SIZE_BAND[1] + 1 else f"{shown}, overlaps {band_}"}


def band_of(lead: dict, accept_certified: bool = False) -> str:
    return band(score(lead["signals"])) if icp(lead, accept_certified)["fit"] else "drop"


# Stage 1: the shortlist. Binary rules, no AI.
ROUNDS_ALLOWED = ["series a", "series b", "series c"]
ROUNDS_REJECTED = ["seed", "pre-seed", "pre-series", "angel", "series d", "series e", "series f", "ipo", "debt"]
B2B_KEYWORDS = [
    "saas", "b2b", "software-as-a-service", "enterprise software", "platform for businesses", "for enterprises",
    "for businesses", "api platform", "devtools", "developer platform", "hr tech", "hrtech", "fintech infrastructure",
    "payments infrastructure", "cybersecurity", "workflow automation", "crm", "analytics platform", "cloud platform",
    "b2b software", "vertical saas",
]
CONSUMER_KEYWORDS = [
    "d2c", "direct-to-consumer", "consumer brand", "food delivery", "quick commerce", "fashion", "apparel", "beauty",
    "skincare", "snack", "beverage", "restaurant", "gaming studio", "dating app", "k-12", "real estate developer",
    "ev maker", "electric scooter",
]

# Stage 3: the contact ladder. Highest rung that exists wins.
LADDER = {
    1: ["head of security", "ciso", "chief information security officer", "head of compliance", "compliance head",
        "head of information security", "vp security"],
    2: ["head of it", "head of infrastructure", "director of infrastructure", "it director", "director of it"],
    3: ["cto", "chief technology officer", "vp engineering", "vp of engineering", "vice president engineering",
        "head of engineering"],
    4: ["founder", "co-founder", "cofounder", "ceo", "chief executive officer"],
}
EARLY_STAGE_HEADCOUNT = 50  # under this, go to the CTO or a founder
