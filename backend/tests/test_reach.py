"""A saved lead that never got a contact: looking again, and adding one by hand."""
import httpx
import pytest
from fastapi.testclient import TestClient

from leaddesk.api import create_app
from leaddesk.config import Settings
from leaddesk.storage.store import Store

STRONG = {"verdict": "strong", "evidence": "We are hiring a compliance manager.", "source": "https://payrail.io/careers"}
LEAD = {"id": "payrail", "company": "Payrail", "domain": "payrail.io", "sector": "Payroll software", "stage": "Series B", "fundedOn": "2026-12-01", "headcount": None, "oneLiner": "Payroll.", "certified": False,
        "signals": {k: STRONG for k in ("enterprise", "compliance", "growth", "certGap", "sensitive", "cloud")}, "contact": None, "contactNote": "Apollo answered 403. Contact not looked up.", "fetches": []}
RAVI = {"value": "ravi@payrail.io", "first_name": "Ravi", "last_name": "Menon", "position": "CTO", "verification": {"status": "valid"}}
MEERA = {"name": " Meera  Shah ", "title": "Head of Security", "email": "meera@payrail.io"}


@pytest.fixture
def desk():
    def make(people=(RAVI,), **keys):
        def answer(req: httpx.Request) -> httpx.Response:
            if req.url.host == "api.apollo.io":
                return httpx.Response(403, json={"error_code": "API_INACCESSIBLE"})
            assert req.url.host == "api.hunter.io"
            return httpx.Response(200, json={"data": {"emails": list(people)}})

        store = Store(":memory:")
        store.save_lead(1, "payrail", LEAD)
        settings = Settings(**{"apollo_key": "a", "hunter_key": "h", "sender_name": "Nitin", **keys})
        return TestClient(create_app(settings, store, httpx.Client(transport=httpx.MockTransport(answer)))), store
    return make


def test_the_other_provider_finds_them_and_the_draft_is_written(desk):
    t, store = desk()
    made = t.post("/leads/payrail/contact").json()
    assert made["contact"]["email"] == "ravi@payrail.io" and made["contact"]["foundBy"] == "Hunter" and made["contactNote"] is None
    assert made["draft"]["body"].startswith("Hi Ravi,") and store.lead("payrail") == made
    assert t.post("/leads/payrail/contact").status_code == 409  # done already, so no credit is spent twice


def test_a_refused_key_says_what_it_needs_and_changes_nothing_else(desk):
    t, store = desk(hunter_key="")
    made = t.post("/leads/payrail/contact").json()
    assert made["contact"] is None and "draft" not in made and "master key" in made["contactNote"]
    assert store.lead("payrail")["company"] == "Payrail"


def test_nobody_found(desk):
    t, _ = desk(people=(), apollo_key="")
    assert t.post("/leads/payrail/contact").json()["contactNote"] == "No one on the ladder in Hunter: human triage."


def test_a_contact_added_by_hand_needs_no_provider(desk):
    t, _ = desk(apollo_key="", hunter_key="")
    assert t.post("/leads/payrail/contact").status_code == 409
    for wrong in ({"name": " "}, {"title": ""}, {"email": "meera"}):
        assert t.post("/leads/payrail/contact", json=MEERA | wrong).status_code == 409
    made = t.post("/leads/payrail/contact", json=MEERA).json()
    assert made["contact"] == {"name": "Meera Shah", "title": "Head of Security", "email": "meera@payrail.io", "rung": 1, "foundBy": "You"}
    assert made["draft"]["body"].startswith("Hi Meera,")


def test_an_unknown_lead(desk):
    assert desk()[0].post("/leads/nope/contact").status_code == 404
