"""The three rubrics from Session 2, kept in step with the dashboard's src/lib/rubrics.ts."""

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
