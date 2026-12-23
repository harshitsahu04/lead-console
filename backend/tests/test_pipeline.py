"""The whole run against recorded-style responses: no network, no keys."""
import json
import time
from datetime import timedelta
from email.utils import format_datetime
from datetime import datetime, timezone

import httpx
from fastapi.testclient import TestClient

from leaddesk.scraper import evidence
from leaddesk.pipeline import feeds
from leaddesk.api import create_app
from leaddesk.pipeline.clients import Tavily
from leaddesk.config import Settings
from leaddesk.pipeline.contact import pick, rung_of
from leaddesk.pipeline.pipeline import run
from leaddesk.storage.store import Store

RECENT = format_datetime(datetime.now(timezone.utc) - timedelta(days=2))


def rss(items: list[tuple[str, str]]) -> str:
    body = "".join(f"<item><title>{t}</title><link>https://news.example/{i}</link><description>{d}</description><pubDate>{RECENT}</pubDate></item>" for i, (t, d) in enumerate(items))
    return f"<?xml version='1.0'?><rss><channel>{body}</channel></rss>"


TAVILY = [{"title": t, "url": f"https://news.example/{i}", "content": d, "published_date": RECENT} for i, (t, d) in enumerate([
    ("Payrail raises $30M Series B for payroll SaaS - Inc42", "B2B SaaS payroll platform for businesses"),
    ("Snackly raises $10M Series A - YourStory", "D2C snack brand"),
    ("Certly Secures $20M Series B to grow its SaaS platform - TechCrunch", "B2B SaaS for enterprises"),
    ("Seedco raises seed round for SaaS - ET", "seed SaaS"),
])]
EMPTY = rss([])

PAGES = {
    "https://payrail.io": {
        "markdown": "# Payrail\nPayroll and payments infrastructure for growing companies.\nTrusted by leading banks and enterprise customers across India.\nWe run on AWS and Kubernetes.",
        "links": ["https://payrail.io/security", "https://payrail.io/careers", "https://payrail.io/pricing", "https://twitter.com/payrail"],
        "metadata": {"title": "Payrail", "description": "Payroll infrastructure for Indian businesses.", "statusCode": 200},
    },
    "https://payrail.io/security": {"markdown": "Security at Payrail. We encrypt personal data at rest. Our SOC 2 audit is in progress.", "metadata": {"statusCode": 200}},
    "https://payrail.io/careers": {
        "markdown": "We're hiring!\n- GRC Lead\n- Backend Engineer\n- Product Designer\n- Data Analyst\n- Sales Manager\n- Security Engineer",
        "metadata": {"statusCode": 200},
    },
    "https://payrail.io/pricing": {"markdown": "Starter. Growth. Enterprise plan with SSO and a dedicated manager.", "metadata": {"statusCode": 200}},
    "https://certly.com": {
        "markdown": "Certly. Workflow automation for enterprises. We are SOC 2 Type II certified and ISO 27001 compliant.",
        "links": ["https://certly.com/security"], "metadata": {"statusCode": 200},
    },
}
SEARCH = {
    "Payrail": [{"url": "https://inc42.com/payrail-raises"}, {"url": "https://www.payrail.io/"}],
    "Certly": [{"url": "https://certly.com"}],
}


def as_html(page: dict) -> str:
    """The sample pages as the HTML a site would send."""
    meta, links = page["metadata"], "".join(f"<a href='{u}'></a>" for u in page.get("links", []))
    body = "".join(f"<p>{line}</p>" for line in page["markdown"].split("\n"))
    return f"<title>{meta.get('title', '')}</title><meta name='description' content='{meta.get('description', '')}'>{body}{links}"


def handler(calls: list):
    def h(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        host = request.url.host
        if host == "api.tavily.com":
            assert request.headers["authorization"] == "Bearer tvly-test"
            body = json.loads(request.content)
            if body["topic"] == "general":
                return httpx.Response(200, json={"results": SEARCH.get(body["query"].split('"')[1], [])})
            return httpx.Response(200, json={"results": TAVILY if "Series B" in body["query"] else []})
        if host in ("techcrunch.com", "inc42.com", "news.google.com"):
            return httpx.Response(200, text=EMPTY)
        if host != "api.apollo.io":  # a company's own site, read by our scraper
            page = PAGES.get(str(request.url).rstrip("/"))
            return httpx.Response(200, html=as_html(page)) if page else httpx.Response(404)
        if host == "api.apollo.io":
            assert request.headers["x-api-key"] == "ap-test"
            if request.url.path.endswith("/mixed_people/api_search"):
                return httpx.Response(200, json={"people": [
                    {"id": "p2", "first_name": "Ravi", "last_name_obfuscated": "K***r", "title": "CTO"},
                    {"id": "p1", "first_name": "Meera", "last_name_obfuscated": "S***h", "title": "Head of Security"},
                    {"id": "p3", "first_name": "Ana", "last_name_obfuscated": "B***s", "title": "Sales Director"},
                ]})
            if request.url.path.endswith("/people/match"):
                assert request.url.params["id"] == "p1"
                return httpx.Response(200, json={"person": {"name": "Meera Shah", "email": "meera@payrail.io", "organization": {"estimated_num_employees": 180}}})
        return httpx.Response(404)
    return h


def settings(tmp_path) -> Settings:
    return Settings(tavily_key="tvly-test", apollo_key="ap-test", db_path=tmp_path / "t.db", sender_name="Harshit", request_delay=0)


def test_full_run(tmp_path):
    calls: list = []
    st = settings(tmp_path)
    store = Store(st.db_path)
    rid = store.start_run()
    stats = run(st, store, rid, client=httpx.Client(transport=httpx.MockTransport(handler(calls))), sleep=lambda s: None)

    r = store.run(rid)
    assert r["status"] == "done", r
    leads = {x["id"]: x for x in store.leads()}
    assert set(leads) == {"payrail", "certly"}  # snack brand and seed round left out

    p = leads["payrail"]
    assert p["domain"] == "payrail.io"
    assert p["stage"] == "Series B"
    assert p["certified"] is False
    s = p["signals"]
    assert s["compliance"]["verdict"] == "strong"  # SOC 2 audit in progress, or the GRC Lead role
    assert s["enterprise"]["verdict"] == "strong"
    assert s["growth"]["verdict"] == "strong"  # fresh round and 6 open roles
    assert s["cloud"]["verdict"] == "strong"
    assert s["certGap"]["verdict"] == "strong" and s["certGap"]["source"] == "https://payrail.io/security"
    assert p["contact"] == {"name": "Meera Shah", "title": "Head of Security", "email": "meera@payrail.io", "rung": 1, "foundBy": "Apollo"}
    assert p["headcount"] == 180
    assert p["draft"]["body"].startswith("Hi Meera,") and p["draft"]["body"].endswith("Harshit")
    assert len(p["fetches"]) <= 5

    c = leads["certly"]
    assert c["certified"] is True and c["signals"]["certGap"]["verdict"] == "strong" and "SOC 2 Type II certified" in c["signals"]["certGap"]["evidence"]
    assert c["signals"]["growth"]["verdict"] == "partial" and c["contactNote"] == "Not an ICP fit (already certified): contact search skipped."  # scored like the others; its one page shows little
    assert any("certly.com/careers" in u for u in calls)
    assert stats["certified"] == 1

    # A second run finds nothing new: the same companies aren't picked again.
    rid2 = store.start_run()
    stats2 = run(st, store, rid2, client=httpx.Client(transport=httpx.MockTransport(handler([]))), sleep=lambda s: None)
    assert stats2["shortlisted"] == 0


def test_a_certified_company_only_gets_a_draft_with_the_switch_on(tmp_path, monkeypatch):
    page = PAGES["https://payrail.io/security"]
    monkeypatch.setitem(PAGES, "https://payrail.io/security", {**page, "markdown": "Payrail is SOC 2 Type II certified. We encrypt personal data at rest."})
    st = settings(tmp_path)
    store = Store(st.db_path)
    stats = run(st, store, store.start_run(), client=httpx.Client(transport=httpx.MockTransport(handler([]))), sleep=lambda s: None)
    assert store.lead("payrail")["contact"] is None and stats["fit"] == 0  # Session 5: already has what we sell
    st.db_path, st.accept_certified = tmp_path / "on.db", True
    store = Store(st.db_path)
    run(st, store, store.start_run(), client=httpx.Client(transport=httpx.MockTransport(handler([]))), sleep=lambda s: None)
    p = store.lead("payrail")
    assert p["certified"] and p["contact"]["email"] and "SOC 2 Type II certified" in p["draft"]["body"]


def test_the_company_size_comes_from_a_page_about_that_company():
    li = {"url": "https://www.linkedin.com/company/rox-data-corp", "title": "Rox", "content": "Website: https://www.rox.com/ ; Company size: 51-200 employees ; Headquarters: SF"}
    tracxn = {"url": "https://tracxn.com/d/companies/rox/__290", "title": "Rox - 2026 Company Profile", "content": "Rox has 1,204 employees as of Nov 26."}
    assert evidence.company_size("Rox", "rox.com", [li]) == {"low": 51, "high": 200, "quote": "Company size: 51-200 employees", "source": li["url"]}
    assert evidence.company_size("Rox", "rox.com", [tracxn])["low"] == 1204
    other = {"url": "https://www.linkedin.com/company/roxanne", "title": "Roxanne Shoes", "content": "Company size: 11-50 employees"}
    customer = {"url": "https://www.rox.com/x", "title": "Rox customers", "content": "rox.com helps teams. Trusted by a bank with staff in 40 countries."}
    assert evidence.company_size("Rox", "rox.com", [other, customer]) is None


def test_a_far_too_big_company_is_left_out_before_a_contact_is_paid_for(tmp_path, monkeypatch):
    monkeypatch.setitem(SEARCH, "Payrail", [{"url": "https://www.payrail.io/"}, {"url": "https://www.linkedin.com/company/payrail", "title": "Payrail | LinkedIn", "content": "payrail.io. Company size: 501-1,000 employees"}])
    st, calls = settings(tmp_path), []
    store = Store(st.db_path)
    run(st, store, store.start_run(), client=httpx.Client(transport=httpx.MockTransport(handler(calls))), sleep=lambda s: None)
    p = store.lead("payrail")
    assert p["contactNote"] == "Not an ICP fit (501 to 1000 people, far outside 50 to 200): contact search skipped." and not any("apollo" in c for c in calls)


def test_companies_stopped_for_their_certificate_are_looked_at_again(tmp_path):
    store = Store(tmp_path / "t.db")
    store.mark_seen("certly", "disqualified")
    store.mark_seen("payrail", "qualify")
    assert store.known() == {"payrail"}
    run(settings(tmp_path), store, store.start_run(), client=httpx.Client(transport=httpx.MockTransport(handler([]))), sleep=lambda s: None)
    assert store.lead("certly")["signals"]["growth"]["verdict"] == "partial" and store.known() == {"payrail", "certly"}


def test_api(tmp_path):
    st = settings(tmp_path)
    client = httpx.Client(transport=httpx.MockTransport(handler([])))
    app = create_app(st, Store(st.db_path), client=client)
    with TestClient(app) as t:
        assert t.get("/health").json()["tavily"] is True
        assert t.get("/leads").json() == []
        started = t.post("/runs")
        assert started.status_code == 202
        for _ in range(100):
            run_ = t.get("/runs/latest").json()
            if run_["status"] != "running":
                break
            time.sleep(0.05)
        assert run_["status"] == "done", run_
        assert {x["id"] for x in t.get("/leads").json()} == {"payrail", "certly"}


def test_a_run_needs_no_keys_at_all(tmp_path):
    """Without Tavily, Apollo or Claude it still reads the RSS feeds and scores the companies' sites."""
    feed = rss([("Payrail raises $30M Series B for payroll SaaS", "B2B payroll infrastructure platform for businesses")])
    base = handler([])
    client = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, text=feed) if req.url.host == "news.google.com" else base(req)))
    with TestClient(create_app(Settings(db_path=tmp_path / "t.db", request_delay=0, on_vercel=True, desk_key="k"), Store(tmp_path / "t.db"), client=client)) as t:
        t.headers["x-desk-key"] = "k"
        assert t.post("/runs").json()["status"] == "done"
        (lead,) = t.get("/leads").json()
    assert lead["domain"] == "payrail.io" and lead["fundingSource"] == "Google News RSS" and lead["contact"] is None


def test_helpers():
    assert feeds.extract_name("Bengaluru-based Ledgerloop secures $12 Mn in Series A") == "Ledgerloop"
    assert feeds.passes("Acme", "Acme raises Series D for its SaaS platform")[0] is False
    assert feeds.passes("Blume Ventures", "Blume Ventures closes fund V")[0] is False
    ok, rnd, est = feeds.passes("Vegapay", "Vegapay raises $12 Mn to build credit card infrastructure for banks")
    assert ok and rnd == "series a" and est
    ok, rnd, est = feeds.passes("Ripik.ai", "Ripik.ai raises Rs 250 Cr in Series B led by X for its industrial AI platform")
    assert ok and rnd == "series b" and not est
    assert feeds.amount_usd_m("raises ₹40 crore") == 40 * 10 / 85
    assert feeds.amount_usd_m("bags $1.2 Bn") == 1200
    assert feeds.passes("Snackly", "Snackly raises $10M Series A for its snack brand")[0] is False
    # The newest story may not name the round; an older one about the same company can.
    items = [
        {"title": "Payrail opens Bengaluru office", "summary": "", "published": "2026-12-18", "source": "Inc42", "link": "a"},
        {"title": "Payrail raises Series B for its payroll SaaS", "summary": "", "published": "2026-12-10", "source": "Inc42", "link": "b"},
    ]
    picked = feeds.shortlist(items, set(), 5, lambda *_: None)
    assert [p["name"] for p in picked] == ["Payrail"] and picked[0]["link"] == "b"
    assert evidence.reads_b2b("Book a demo with our team") and not evidence.reads_b2b("Tasty snacks delivered to your door")
    assert evidence.pick_domains("acme", [{"url": "https://techcrunch.com/acme"}, {"url": "https://acme.ai/"}]) == ["acme.ai"]
    assert evidence.pick_domains("acme", [{"url": "https://other.com"}]) == []
    assert evidence.certified_quote("We are working towards SOC 2 certification.") is None
    assert evidence.certified_quote("Acme is SOC 2 Type II certified.")
    for held in ("Qdrant holds SOC 2 Type 2 and HIPAA certifications.", "Compliance documentation (SOC 2 Type 2, HIPAA)", "We completed our SOC 2 audit in May.",
                 "ISO 27001 and SOC 2 compliance demonstrate our commitment to protecting your data.", "HIPAA and SOC2 Type 2 compliant infrastructure",
                 "Acme is ISO 27001 certified and our security team keeps your data secure."):
        assert evidence.certified_quote(held) == held
    for not_held in ("Products that help you get ISO27001 and SOC2 compliant.", "We are preparing for our SOC 2 Type 2 audit.", "We are not yet SOC 2 certified.",
                     "What is the difference between SOC 2 Type 1 and Type 2?", "Our controls follow SOC 2."):
        assert evidence.certified_quote(not_held) is None
    assert rung_of("Co-Founder & CEO") == 4 and rung_of("VP Engineering") == 3
    people = [{"title": "Head of Security"}, {"title": "CTO"}]
    assert pick(people, 30)[1] == 3  # early-stage rule
    assert pick(people, 200)[1] == 1


def test_desk_key_and_vercel_mode(tmp_path):
    st = settings(tmp_path)
    st.desk_key = "class-demo-key"
    st.on_vercel = True
    client = httpx.Client(transport=httpx.MockTransport(handler([])))
    with TestClient(create_app(st, Store(st.db_path), client=client)) as t:
        assert t.get("/health").status_code == 200
        assert t.get("/leads").status_code == 401
        assert t.get("/leads", headers={"x-desk-key": "wrong"}).status_code == 401
        h = {"x-desk-key": "class-demo-key"}
        done = t.post("/runs", headers=h).json()
        assert done["status"] == "done"  # on Vercel the request waits for the run
        assert len(t.get("/leads", headers=h).json()) == 2


def test_public_access_needs_no_key(tmp_path):
    for key in ("", "class-demo-key"):
        st = Settings(db_path=tmp_path / "t.db", on_vercel=True, desk_key=key, public_access=True)
        with TestClient(create_app(st, Store(tmp_path / "t.db"))) as client:
            assert client.get("/leads").status_code == 200
            assert client.get("/leads", headers={"x-desk-key": "an old key"}).status_code == 200
            assert client.get("/health").json()["deskKey"] is False


def test_public_access_is_off_unless_asked_for(monkeypatch):
    monkeypatch.delenv("PUBLIC_ACCESS", raising=False)
    assert Settings.from_env().public_access is False
    monkeypatch.setenv("PUBLIC_ACCESS", "true")
    assert Settings.from_env().public_access is True


def test_vercel_needs_desk_key(tmp_path):
    st = settings(tmp_path)
    st.on_vercel = True
    with TestClient(create_app(st, Store(st.db_path))) as t:
        assert t.get("/leads").status_code == 503


def test_supabase_store_requests():
    from leaddesk.storage.supa import SupabaseStore

    seen = []

    def h(req: httpx.Request):
        seen.append((req.method, req.url.path, dict(req.url.params), req.headers.get("prefer"), req.headers.get("apikey")))
        if req.method == "POST" and req.url.path.endswith("/runs"):
            return httpx.Response(201, json=[{"id": 7}])
        if req.method == "GET" and req.url.path.endswith("/leads"):
            return httpx.Response(200, json=[{"data": {"id": "payrail"}}])
        if req.method == "GET" and req.url.path.endswith("/seen"):
            return httpx.Response(200, json=[{"name_key": "payrail"}])
        return httpx.Response(204)

    s = SupabaseStore("https://x.supabase.co", "sb_secret_test", client=httpx.Client(transport=httpx.MockTransport(h)))
    assert s.start_run() == 7
    s.log(7, "hello")
    s.save_lead(7, "payrail", {"id": "payrail"})
    assert s.leads() == [{"id": "payrail"}]
    assert s.known() == {"payrail"}
    assert all(k == "sb_secret_test" for *_, k in seen)
    assert ("POST", "/rest/v1/leads", {"on_conflict": "id"}, "resolution=merge-duplicates", "sb_secret_test") in seen


def test_supabase_errors_and_key_kind(tmp_path):
    from leaddesk.storage.supa import SupabaseStore, key_kind

    assert key_kind("sb_secret_abc") == "secret"
    assert key_kind(" sb_publishable_abc\n").startswith("publishable")
    import base64 as b
    import json as j
    anon = "eyJ0eXAiOiJKV1QifQ." + b.urlsafe_b64encode(j.dumps({"role": "anon"}).encode()).decode().rstrip("=") + ".sig"
    assert key_kind(anon).startswith("anon")

    def h(req):
        return httpx.Response(401, json={"message": "new row violates row-level security policy for table \"runs\""})

    st = settings(tmp_path)
    store = SupabaseStore("https://x.supabase.co", "sb_publishable_x", client=httpx.Client(transport=httpx.MockTransport(h)))
    with TestClient(create_app(st, store)) as t:
        r = t.post("/runs")
        assert r.status_code == 502 and "row-level security" in r.json()["detail"]


def test_tavily_failures_do_not_stop_the_run():
    lines: list[str] = []

    def h(req):
        if req.url.host == "api.tavily.com":
            return httpx.Response(432, json={"detail": "limit"})
        return httpx.Response(200, text=GOOD_FEED if "inc42" in req.url.host else EMPTY)

    GOOD_FEED = rss([("Payrail raises $30M Series B", "payroll SaaS")])
    client = httpx.Client(transport=httpx.MockTransport(h))
    items = feeds.collect(client, 30, lines.append, Tavily("k", client))
    assert [i["title"] for i in items] == ["Payrail raises $30M Series B"]
    assert sum("Tavily" in line for line in lines) == 1 and "credits are used up" in lines[0]


def test_headlines_in_title_case():
    assert feeds.extract_name("Aurascape Raises $55 Million in Series B Funding") == "Aurascape"
    assert feeds.extract_name("Casting Startup Rangeview Raises $20M Series A") == "Rangeview"
    assert feeds.iso_day("Tue, 11 Mar 2025 17:00:00 GMT") == feeds.iso_day("2025-03-11T09:00:00Z") == "2025-03-11"
    assert feeds.iso_day(None) == ""


def test_unreadable_homepage_is_tried_again_later(tmp_path, monkeypatch):
    monkeypatch.delitem(PAGES, "https://payrail.io")
    st = settings(tmp_path)
    store = Store(st.db_path)
    rid = store.start_run()
    stats = run(st, store, rid, client=httpx.Client(transport=httpx.MockTransport(handler([]))), sleep=lambda s: None)
    assert store.run(rid)["status"] == "done" and stats["unreadable"] == 1
    assert "payrail" not in store.known() and "certly" in store.known()


def test_a_company_is_only_given_up_on_after_a_real_search(tmp_path, monkeypatch):
    """Guessing alone misses many sites, so a run without Tavily must not rule a company out for good."""
    monkeypatch.setitem(SEARCH, "Payrail", [])
    monkeypatch.delitem(PAGES, "https://payrail.io")
    feed = rss([("Payrail raises $30M Series B for payroll SaaS", "B2B payroll platform")])
    base = handler([])
    client = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, text=feed) if req.url.host == "news.google.com" else base(req)))
    st, store = settings(tmp_path), Store(tmp_path / "t.db")
    st.tavily_key = ""
    run(st, store, store.start_run(), client=client, sleep=lambda s: None)
    assert "payrail" not in store.known()
    st.tavily_key = "tvly-test"
    run(st, store, store.start_run(), client=client, sleep=lambda s: None)
    assert "payrail" in store.known()


def test_the_score_matches_the_points_the_dashboard_shows():
    """The dashboard rounds each signal (12.5 shows as 13) and adds those up, so HubSpot must say the same."""
    from leaddesk import rubrics

    trackk = {"enterprise": "partial", "compliance": "strong", "growth": "partial", "certGap": "strong", "sensitive": "strong", "cloud": "none"}
    assert rubrics.score({k: {"verdict": v} for k, v in trackk.items()}) == 13 + 25 + 8 + 15 + 10


def test_a_port_in_an_address_is_not_part_of_the_domain():
    """farmart.co redirects to farmart.co:443, and HubSpot refuses that as a domain."""
    from leaddesk.scraper.website import settled

    assert evidence.host_of("https://www.farmart.co:443/about") == "farmart.co"
    assert settled("farmart.co", {"url": "https://farmart.co:443/"}, "farmart") == "farmart.co"


def failing_store(tmp_path, *names):
    """A store that can't save these companies, as when HubSpot refuses one."""
    store = Store(tmp_path / "t.db")
    save = store.save_lead

    def save_lead(run_id, key, lead):
        if lead["company"] in names:
            raise RuntimeError("HubSpot answered 400")
        save(run_id, key, lead)

    store.save_lead = save_lead
    return store


def test_one_company_failing_does_not_stop_the_others(tmp_path):
    store = failing_store(tmp_path, "Payrail")
    rid = store.start_run()
    stats = run(settings(tmp_path), store, rid, client=httpx.Client(transport=httpx.MockTransport(handler([]))), sleep=lambda s: None)
    r = store.run(rid)
    assert r["status"] == "done" and stats["failed"] == 1 and stats["saved"] == 1
    assert any("Payrail" in line and "HubSpot answered 400" in line for line in r["log"])
    assert "payrail" not in store.known() and "certly" in store.known()  # the next run tries it again


def test_a_run_where_every_company_fails_says_why(tmp_path):
    store = failing_store(tmp_path, "Payrail", "Certly")
    rid = store.start_run()
    run(settings(tmp_path), store, rid, client=httpx.Client(transport=httpx.MockTransport(handler([]))), sleep=lambda s: None)
    r = store.run(rid)
    assert r["status"] == "failed" and "HubSpot answered 400" in r["error"]


def meeting(n: int, wanted):
    """The usual answers, but the wanted requests are only answered once `n` of them are waiting at the same time."""
    import threading

    together, base = threading.Barrier(n), handler([])

    def h(req):
        if wanted(req):
            try:
                together.wait(3)
            except threading.BrokenBarrierError:
                raise httpx.ConnectError("asked for one at a time") from None
        return base(req)
    return httpx.Client(transport=httpx.MockTransport(h))


def test_the_news_searches_run_together():
    lines: list[str] = []
    client = meeting(len(feeds.NEWS_QUERIES), lambda req: req.url.host == "api.tavily.com")
    items = feeds.collect(client, 30, lines.append, Tavily("tvly-test", client))
    assert len(items) == len(TAVILY) and not any("skipped" in line for line in lines)


def test_companies_are_handled_together(tmp_path):
    store = Store(tmp_path / "t.db")
    client = meeting(2, lambda req: str(req.url).rstrip("/") in ("https://payrail.io", "https://certly.com"))
    stats = run(settings(tmp_path), store, store.start_run(), client=client, sleep=lambda s: None)
    assert stats["saved"] == 2 and stats["pageCalls"] == 7 and stats["apolloReveals"] == 1  # counted right across companies


def test_no_new_company_is_started_after_the_time_limit(tmp_path):
    st, store = settings(tmp_path), Store(tmp_path / "t.db")
    st.time_budget = -1  # already over
    stats = run(st, store, store.start_run(), client=httpx.Client(transport=httpx.MockTransport(handler([]))), sleep=lambda s: None)
    assert stats["leftForNextRun"] == 2 and stats["saved"] == 0 and store.known() == set()


def test_a_run_measures_each_step(tmp_path, monkeypatch):
    """What the Performance page needs to say where the pipeline loses time, pages and people."""
    monkeypatch.delitem(PAGES, "https://payrail.io/careers")
    st, store = settings(tmp_path), Store(tmp_path / "t.db")
    s = run(st, store, store.start_run(), client=httpx.Client(transport=httpx.MockTransport(handler([]))), sleep=lambda s: None)
    assert s["site/search"] == 2 and s["site/guess"] == 0
    assert s["pages/home/ok"] == 2 and s["pages/security/ok"] == 1 and s["pages/careers/notFound"] == 2
    assert s["pages/security/useful"] == 1 and s["pages/careers/useful"] == 0
    assert (s["contact/Apollo/asked"], s["contact/Apollo/found"], s["contact/Apollo/wanted"], s["contact/Apollo/emails"]) == (1, 1, 1, 1)
    best = "news/B2B software startup raises Series B funding"
    assert s["news/TechCrunch/stories"] == 0 and s[f"{best}/stories"] == len(TAVILY)
    assert sum(n for k, n in s.items() if k.startswith("news/") and k.endswith("/shortlisted")) == 2
    assert sum(n for k, n in s.items() if k.startswith("news/") and k.endswith("/qualified")) == 1
    assert s["draft/template"] == 1 and s["draft/ai"] == 0  # no Groq key here
    assert s["times/site"] == 2 and s["times/pages"] == 2 and s["times/contact"] == 1 and all(isinstance(s[f"ms/{k}"], int) for k in ("news", "site", "pages", "contact", "save"))
    (row,) = store.run_history()
    assert row["finishedAt"] >= row["startedAt"] and row["error"] is None and row["stats"]["pages/home/ok"] == 2


def test_a_guessed_site_and_a_failed_source_are_measured(tmp_path, monkeypatch):
    monkeypatch.setitem(SEARCH, "Payrail", [])
    base = handler([])

    def h(req):
        if req.url.host == "inc42.com":
            return httpx.Response(503)
        return httpx.Response(429) if req.url.host == "api.apollo.io" else base(req)

    store = Store(tmp_path / "t.db")
    s = run(settings(tmp_path), store, store.start_run(), client=httpx.Client(transport=httpx.MockTransport(h)), sleep=lambda s: None)
    assert s["site/search"] == 1 and s["site/guess"] == 1
    assert s["contact/Apollo/failed"] == 1 and s["contact/Apollo/found"] == 0
    assert s["news/Inc42/failed"] == 1


def test_why_a_page_could_not_be_read():
    from leaddesk.scraper.scraper import outcome

    def page(status, error):
        return {"status": status, "error": error, "markdown": "" if error else "text"}

    assert outcome(page(200, "")) == "ok"
    assert outcome(page(404, "answered 404")) == "notFound"
    assert outcome(page(403, "answered 403")) == outcome(page(502, "robots.txt doesn't allow it")) == "blocked"
    assert outcome(page(502, "didn't answer (ReadTimeout)")) == "noAnswer"
    assert outcome(page(200, "no readable text (the page may need JavaScript)")) == "noText"
    assert outcome(page(500, "answered 500")) == "other"


def test_a_security_page_that_needs_javascript_is_not_reported_as_missing(tmp_path):
    """A trust centre that is blank without JavaScript may name certificates, so the lead must not say there are none."""
    def cert_gap(answer):
        def h(req):
            url = str(req.url).rstrip("/")
            if url == "https://payrail.io":
                return httpx.Response(200, html=as_html(PAGES[url] | {"links": ["https://trust.payrail.io/"]}))
            return answer if url == "https://trust.payrail.io" else handler([])(req)

        st = settings(tmp_path / str(answer.status_code))
        st.db_path.parent.mkdir()
        store = Store(st.db_path)
        run(st, store, store.start_run(), client=httpx.Client(transport=httpx.MockTransport(h)), sleep=lambda s: None)
        return next(x for x in store.leads() if x["id"] == "payrail")["signals"]["certGap"]

    blank = cert_gap(httpx.Response(200, html="<title>Trust Center</title><div id=root></div><script src=app.js></script>"))
    assert blank == {"verdict": "partial", "evidence": evidence.UNREAD_SECURITY, "source": "https://trust.payrail.io/"}
    gone = cert_gap(httpx.Response(404))
    assert gone["evidence"] == "No security page found; assumed not certified."
