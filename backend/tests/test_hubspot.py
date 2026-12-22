"""HubSpot as the CRM: companies, contacts and deals, and what happens to them as a conversation moves."""
import httpx
import pytest
from fastapi.testclient import TestClient

from leaddesk.api import create_app, make_store
from leaddesk.config import Settings
from leaddesk.storage.hubspot import CrmStore, HubSpot, HubSpotError
from leaddesk.storage.store import Store

from fakes import FakeHubSpot
from test_outreach import BOOK, CHECK, INBOX, World, offer

SIGNALS = {k: {"verdict": "strong"} for k in ["enterprise", "compliance", "growth", "certGap", "sensitive", "cloud"]}
LEAD = {"id": "payrail", "company": "Payrail", "domain": "payrail.io", "oneLiner": "Payroll APIs.", "sector": "Payroll software", "stage": "Series B", "certified": False, "signals": SIGNALS,
        "contact": {"name": "Meera Shah", "title": "Head of Security", "email": "meera@payrail.io", "rung": 1}, "draft": {"subject": "S", "body": "B", "hook": "H"}}


@pytest.fixture
def hs():
    fake = FakeHubSpot()
    crm(fake).prepare()
    fake.calls.clear()
    return fake


def crm(hs, local=None) -> CrmStore:
    return CrmStore(local or Store(":memory:"), HubSpot("pat-test", hs.client))


def save(store, lead=LEAD, key=None):
    store.save_lead(1, key or lead["id"], lead)
    store.mark_seen(key or lead["id"], "qualify")


# --- leads -------------------------------------------------------------------------------------------

def test_a_lead_becomes_a_company_a_person_can_read(hs):
    save(crm(hs))
    (company,) = hs.all("companies")
    assert {k: company[k] for k in ("name", "domain", "description", "lead_desk_score", "lead_desk_band", "lead_desk_round")} == {
        "name": "Payrail", "domain": "payrail.io", "description": "Payroll APIs.", "lead_desk_score": "100", "lead_desk_band": "qualify", "lead_desk_round": "Series B"}


def test_the_decision_maker_becomes_a_contact_at_that_company(hs):
    save(crm(hs))
    (contact,) = hs.all("contacts")
    assert contact == {"email": "meera@payrail.io", "firstname": "Meera", "lastname": "Shah", "jobtitle": "Head of Security", "company": "Payrail"}
    assert hs.links == {("contacts", "contacts-1", "companies", "companies-1")}


def test_a_contact_without_an_email_is_not_created(hs):
    save(crm(hs), {**LEAD, "contact": {**LEAD["contact"], "email": ""}})
    save(crm(hs), {**LEAD, "id": "other", "contact": None})
    assert hs.all("contacts") == [] and len(hs.all("companies")) == 2


def test_the_dashboard_gets_the_same_lead_back(hs):
    store = crm(hs)
    save(store)
    assert store.lead("payrail") == LEAD and store.leads() == [LEAD] and store.lead("nobody") is None


def test_saving_twice_updates_the_same_records(hs):
    store = crm(hs)
    save(store)
    save(store, {**LEAD, "oneLiner": "New."})
    assert len(hs.all("companies")) == len(hs.all("contacts")) == 1 and store.lead("payrail")["oneLiner"] == "New."


def test_leads_are_listed_before_and_after_hubspots_search_catches_up(hs):
    store = crm(hs)
    save(store)
    hs.index()
    save(store, {**LEAD, "id": "certly", "company": "Certly"})  # not in HubSpot's search yet
    assert [lead["id"] for lead in store.leads()] == ["certly", "payrail"]  # newest first
    assert [lead["id"] for lead in crm(hs).leads()] == ["payrail"]  # a fresh bookkeeping database still finds them


def test_a_company_deleted_in_hubspot_is_gone_from_the_desk(hs):
    store = crm(hs)
    save(store)
    hs.records["companies"].clear()
    assert store.leads() == []


def test_your_own_hubspot_companies_are_left_out(hs):
    hs.records["companies"]["theirs"] = {"name": "Existing customer"}
    hs.index()
    assert crm(hs).leads() == []


# --- the conversation --------------------------------------------------------------------------------

def world(hs, **settings) -> World:
    w = World(**settings)
    w.store = w.deps.store = crm(hs, w.store)
    save(w.store)
    return w.started()


def test_sending_marks_the_contact_as_contacted(hs):
    world(hs)
    assert hs.all("contacts")[0]["hs_lead_status"] == "ATTEMPTED_TO_CONTACT" and hs.all("companies")[0]["lead_desk_outcome"] == "emailed"


def test_booking_opens_one_deal_linked_to_both(hs):
    w = world(hs)
    r = w.says("Thursday at 3?", BOOK)
    (deal,) = hs.all("deals")
    assert r["state"]["crm_logged"] and deal["dealname"] == "Payrail: intro call" and (deal["pipeline"], deal["dealstage"]) == ("default", "appointmentscheduled")
    assert "Thu 24 Dec, 3:00 pm IST" in deal["description"] and hs.all("contacts")[0]["hs_lead_status"] == "OPEN_DEAL"
    assert {("deals", "deals-1", "companies", "companies-1"), ("deals", "deals-1", "contacts", "contacts-1")} <= hs.links


def test_not_interested_marks_the_contact_unqualified(hs):
    world(hs).says("No thanks", ("update_crm", {"note": "Declined"}))
    assert hs.all("contacts")[0]["hs_lead_status"] == "UNQUALIFIED" and hs.all("deals") == [] and hs.all("companies")[0]["lead_desk_outcome"] == "not_interested"


def test_test_mode_never_says_the_real_person_was_contacted(hs):
    w = world(hs, test_mode=True, test_inbox=INBOX)
    w.says("Thursday at 3?", BOOK, sender=INBOX)
    assert "hs_lead_status" not in hs.all("contacts")[0] and hs.all("deals")[0]["dealname"] == "[Test] Payrail: intro call"
    assert not any(link[0] == "deals" and link[2] == "contacts" for link in hs.links)


def test_hubspot_being_down_does_not_undo_a_sent_email(hs):
    w = World()
    w.store = w.deps.store = crm(hs, w.store)
    save(w.store)
    # Resend works; HubSpot fails on everything after the lead is read
    real = hs.handle
    hs.client._transport = httpx.MockTransport(lambda req: real(req) if req.method == "GET" and w.g.sent() == [] else httpx.Response(503))
    w.started()
    assert len(w.g.sent()) == 1 and w.rec["status"] == "waiting"


def test_update_crm_follows_the_retry_table(hs):
    w = world(hs)
    hs.faults = [httpx.Response(429)]
    assert w.says("Thursday at 3?", BOOK)["state"]["crm_logged"] and len(hs.all("deals")) == 1
    w = world(hs := fresh())
    hs.faults = [httpx.Response(503)] * 2
    r = w.says("No", ("update_crm", {"note": "Declined"}))
    assert r["status"] == "needs_you" and "record the outcome" in r["needs"]


def fresh():
    fake = FakeHubSpot()
    crm(fake).prepare()
    return fake


def test_proposals_do_not_open_a_deal(hs):
    world(hs).says("Sure", CHECK, offer(0))
    assert hs.all("deals") == []


# --- errors ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("answer,transient,says", [
    (httpx.Response(429), True, "429"), (httpx.Response(502), True, "502"), (httpx.ConnectError("x"), True, "didn't answer"),
    (httpx.Response(401, json={"message": "expired"}), False, "HubSpot key was refused"),
    (httpx.Response(403, json={"message": "missing scopes", "errors": [{"context": {"requiredGranularScopes": ["crm.objects.deals.write"]}}]}), False, "crm.objects.deals.write"),
    (httpx.Response(207, json={"results": [], "errors": [{"message": "bad value"}]}), False, "bad value")])
def test_failures_say_what_happened_and_whether_to_try_again(hs, answer, transient, says):
    hs.faults = [answer]
    with pytest.raises(HubSpotError, match=says) as e:
        HubSpot("pat-test", hs.client).upsert("companies", "lead_desk_id", "a", {"name": "A"})
    assert e.value.transient is transient


def test_a_deleted_field_is_explained():
    with pytest.raises(HubSpotError, match="Restart the backend"):
        save(crm(FakeHubSpot()))


# --- setup and settings ------------------------------------------------------------------------------

def test_hubspot_is_used_when_its_key_is_set(tmp_path, monkeypatch):
    monkeypatch.setenv("HUBSPOT_SERVICE_KEY", " pat-1 ")
    assert Settings.from_env().hubspot_key == "pat-1"
    assert isinstance(make_store(Settings(hubspot_key="k", db_path=tmp_path / "a.db")), CrmStore)
    assert isinstance(make_store(Settings(db_path=tmp_path / "b.db")), Store)
    with TestClient(create_app(Settings(hubspot_key="k", db_path=tmp_path / "c.db"))) as t:
        assert t.get("/health").json()["crm"] == "hubspot"


def test_the_api_passes_on_hubspots_reason(hs, tmp_path):
    hs.faults = [httpx.Response(401, json={"message": "expired"})]
    with TestClient(create_app(Settings(db_path=tmp_path / "a.db"), crm(hs))) as t:
        r = t.get("/leads")
        assert r.status_code == 502 and "HubSpot key was refused" in r.json()["detail"]


def test_supabase_lists_scored_companies():
    from leaddesk.storage.supa import SupabaseStore

    seen = []
    client = httpx.Client(transport=httpx.MockTransport(lambda req: seen.append(dict(req.url.params)) or httpx.Response(200, json=[{"name_key": "payrail"}])))
    assert SupabaseStore("https://x.supabase.co", "sb_secret_t", client=client).scored() == ["payrail"]
    assert seen[0]["reason"] == "in.(qualify,review,drop,disqualified)"


# --- setting itself up -------------------------------------------------------------------------------

def test_the_backend_sets_hubspot_up_on_first_use(tmp_path, monkeypatch):
    """The key may exist only on the server, so nobody should have to run the setup by hand."""
    fake, db = FakeHubSpot(), tmp_path / "a.db"
    save(Store(db))  # a lead from before HubSpot
    monkeypatch.setattr("leaddesk.api.HubSpot", lambda key: HubSpot("pat-test", fake.client))
    with TestClient(create_app(Settings(hubspot_key="k", db_path=db))) as t:
        assert [{k: v for k, v in x.items() if k != "icp"} for x in t.get("/leads").json()] == [LEAD]
    assert fake.all("companies")[0]["name"] == "Payrail"


def test_setup_is_checked_with_one_call_once_done(hs):
    store = crm(hs)
    store.prepare()
    assert len(hs.calls) == 1


def test_setup_does_not_bring_back_companies_you_deleted(hs):
    local = Store(":memory:")
    save(local)
    crm(hs, local).prepare()  # the fields exist, so this isn't the first time
    assert hs.all("companies") == []


def test_setup_that_stopped_halfway_is_finished_next_time():
    fake, local = FakeHubSpot(), Store(":memory:")
    save(local)
    real, left = fake.handle, [9]  # it stops while copying leads

    def dies(req):
        left[0] -= 1
        return real(req) if left[0] > 0 else httpx.Response(503)

    with pytest.raises(HubSpotError):
        CrmStore(local, HubSpot("pat-test", httpx.Client(transport=httpx.MockTransport(dies)))).prepare()
    crm(fake, local).prepare()
    assert crm(fake, local).leads() == [LEAD]


def test_two_first_requests_at_once_set_up_only_once(tmp_path, monkeypatch):
    """The dashboard asks for leads and conversations together."""
    import threading
    import time

    runs = []

    class Slow(CrmStore):
        def prepare(self):
            runs.append(1)
            time.sleep(0.2)

    fake = fresh()
    monkeypatch.setattr("leaddesk.api.HubSpot", lambda key: HubSpot("pat-test", fake.client))
    monkeypatch.setattr("leaddesk.api.CrmStore", Slow)
    with TestClient(create_app(Settings(hubspot_key="k", db_path=tmp_path / "a.db"))) as t:
        both = [threading.Thread(target=t.get, args=(path,)) for path in ("/leads", "/outreach")]
        [x.start() for x in both]
        [x.join() for x in both]
    assert runs == [1]
