"""Settings come from environment variables, or a .env file next to the backend.

API keys live only here, on the server. Never put them in the dashboard's VITE_ variables:
those are bundled into the page and anyone who opens it can read them.
"""
import hashlib
import hmac
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path = ROOT / ".env") -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def env(name: str, default: str = "") -> str:
    """Pasted keys often carry stray spaces, newlines or quotes; strip them."""
    return os.getenv(name, default).strip().strip("\"'").strip()


def resend_env(name: str) -> str:
    """A Resend key, even when it was pasted with the line of code or the setting's name around it."""
    value = env(name)
    found = re.search(r"\bre_[A-Za-z0-9_]{20,}", value)
    return found.group() if found else value


def _flag(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    tavily_key: str = ""
    groq_key: str = ""  # writes the drafts and reads the replies
    groq_model: str = "openai/gpt-oss-120b"
    second_model: str = "openai/gpt-oss-20b"  # reads each reply again, to see where the two disagree
    gmail_address: str = ""  # with an app password, your own Gmail sends and reads instead of Resend
    gmail_password: str = ""
    resend_key: str = ""  # reads the replies: needs Full access
    resend_send_key: str = ""  # sends the emails; the same key if there's only one
    email_from: str = "onboarding@resend.dev"  # until a domain is verified, Resend only emails the account's own address
    reply_domain: str = ""  # where replies arrive: something.resend.app, or your own domain with receiving on
    public_url: str = ""  # this backend's address, so Resend can tell it about replies
    desk_email: str = ""  # gets a copy of every invite
    calendar_ics_url: str = ""  # a private calendar link, so the agent avoids your own meetings
    meeting_link: str = ""  # your own video room; otherwise each meeting gets a new Jitsi one
    test_mode: bool = True  # every email and invite goes to test_inbox instead of the prospect
    test_inbox: str = ""
    timezone: str = "Asia/Kolkata"  # meeting times are offered in this zone
    meeting_minutes: int = 15
    meeting_hours: tuple[int, int] = (10, 18)  # weekdays only
    quiet_days: int = 14  # no reply for this long: stop checking
    reply_check_minutes: float = 5  # local runs only; on Vercel, Supabase calls POST /outreach/check
    apollo_key: str = ""
    hunter_key: str = ""
    hubspot_key: str = ""  # the CRM; without it leads stay in the bookkeeping store
    hubspot_page: str = ""  # which scheduling page books the meetings; your default one if empty, "off" for the built-in way
    apollo_reveal_emails: bool = True  # 1 Apollo credit per qualified lead; off = names only
    max_new_companies: int = 10  # Session 2: shortlist 10 per run
    max_age_days: int = 30  # how far back the news feeds look
    icp_target: int = 3  # companies that qualify and have an email; with fewer, a run makes another pass
    accept_certified: bool = False  # Session 5: a certified company already has what we sell; True lets them in again
    max_passes: int = 3
    auto_send: int = 3  # drafts sent by themselves after a run, in test mode only; 0 = a person sends every one
    sender_name: str = "Your name"
    db_path: Path = ROOT / "data" / "leads.db"
    allowed_origins: list[str] = field(default_factory=list)
    user_agent: str = "SprintoLeadDesk/0.1 (student project)"
    companies_at_once: int = 3  # more would hit Groq's free limit of 10 requests a minute
    request_delay: float = 1.0  # seconds between page fetches for one company
    supabase_url: str = ""
    supabase_key: str = ""
    desk_key: str = ""  # shared key the dashboard sends; required on Vercel
    public_access: bool = False  # anyone with the address can read the leads and send; the desk key is then ignored
    on_vercel: bool = False
    time_budget: float | None = None  # seconds a run may take before it stops starting new companies

    def missing_for_sending(self) -> list[str]:
        """What still has to be set before an email can go out."""
        need = {"GROQ_LLM_KEY": self.groq_key}
        if not self.uses_gmail:
            need |= {"RESEND_API_KEY": self.resend_key, "REPLY_DOMAIN": self.reply_domain}
        if self.test_mode:
            need["OUTREACH_TEST_INBOX"] = self.test_inbox
        return [k for k, v in need.items() if not v]

    @property
    def uses_gmail(self) -> bool:
        return bool(self.gmail_address and self.gmail_password)

    @property
    def sender(self) -> str:
        return f"{self.sender_name} <{self.email_from}>"

    @property
    def inbound_token(self) -> str:
        """The secret part of the address Resend calls. Derived from the desk key, so there's nothing more to set."""
        return hmac.new(self.desk_key.encode(), b"inbound", hashlib.sha256).hexdigest()[:32] if self.desk_key else ""

    @property
    def webhook_url(self) -> str:
        return f"{self.public_url}/inbound/{self.inbound_token}" if self.public_url and self.inbound_token else ""

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        origins = os.getenv("ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173")
        hours = re.findall(r"\d+", os.getenv("MEETING_HOURS", "10-18"))
        return cls(
            tavily_key=env("TAVILY_API_KEY"),
            groq_key=env("GROQ_LLM_KEY"),
            groq_model=env("GROQ_MODEL") or "openai/gpt-oss-120b",
            second_model=env("GROQ_SECOND_MODEL") or "openai/gpt-oss-20b",
            gmail_address=env("GMAIL_ADDRESS"),
            gmail_password=env("GMAIL_APP_PASSWORD").replace(" ", ""),  # Google shows it in four groups
            resend_key=resend_env("RESEND_FULL_ACCESS_API") or resend_env("RESEND_API_KEY"),
            resend_send_key=resend_env("RESEND_API_KEY") or resend_env("RESEND_FULL_ACCESS_API"),
            email_from=env("EMAIL_FROM") or "onboarding@resend.dev",
            reply_domain=env("REPLY_DOMAIN").lower(),
            public_url=(env("PUBLIC_URL") or (f"https://{env('VERCEL_PROJECT_PRODUCTION_URL')}" if env("VERCEL_PROJECT_PRODUCTION_URL") else "")).rstrip("/"),
            desk_email=env("DESK_EMAIL"),
            calendar_ics_url=env("CALENDAR_ICS_URL"),
            meeting_link=env("MEETING_LINK"),
            # Only an explicit "false" turns test mode off, so a typo can't email a real person.
            test_mode=env("OUTREACH_TEST_MODE", "true").lower() not in {"false", "0", "no", "off"},
            test_inbox=env("OUTREACH_TEST_INBOX"),
            timezone=env("DESK_TIMEZONE") or "Asia/Kolkata",
            meeting_hours=(int(hours[0]), int(hours[1])),
            quiet_days=int(env("QUIET_DAYS") or 14),
            reply_check_minutes=float(env("REPLY_CHECK_MINUTES") or 5),
            apollo_key=env("APOLLO_API_KEY"),
            hunter_key=env("HUNTER_API_KEY"),
            hubspot_key=env("HUBSPOT_SERVICE_KEY"),
            hubspot_page="off" if env("HUBSPOT_MEETING_PAGE").lower() == "off" else env("HUBSPOT_MEETING_PAGE"),
            apollo_reveal_emails=_flag("APOLLO_REVEAL_EMAILS", True),
            max_new_companies=int(os.getenv("MAX_NEW_COMPANIES", "6" if os.getenv("VERCEL") else "10")),
            companies_at_once=max(1, int(env("COMPANIES_AT_ONCE") or 3)),
            max_age_days=int(os.getenv("MAX_AGE_DAYS", "30")),
            icp_target=int(env("ICP_TARGET") or 3),
            max_passes=max(1, int(env("MAX_PASSES") or 3)),
            accept_certified=_flag("ICP_ACCEPT_CERTIFIED", False),
            auto_send=max(0, int(env("AUTO_SEND") or 3)),
            sender_name=os.getenv("SENDER_NAME", "Your name"),
            db_path=Path(os.getenv("LEADS_DB", str(ROOT / "data" / "leads.db"))),
            allowed_origins=[o.strip() for o in origins.split(",") if o.strip()],
            request_delay=float(os.getenv("REQUEST_DELAY", "0.5" if os.getenv("VERCEL") else "1.0")),
            supabase_url=env("SUPABASE_URL"),
            supabase_key=env("SUPABASE_SECRET_KEY") or env("SUPABASE_SERVICE_ROLE_KEY"),
            desk_key=env("DESK_KEY"),
            public_access=_flag("PUBLIC_ACCESS", False),
            on_vercel=bool(os.getenv("VERCEL")),
            # Vercel Hobby stops a function at 300 seconds; leave time to save and answer.
            time_budget=float(os.getenv("TIME_BUDGET", "230" if os.getenv("VERCEL") else "0")) or None,
        )
