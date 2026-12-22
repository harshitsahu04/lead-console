"""Who to email: Apollo and Hunter take turns, and stand in for each other."""
import httpx
import pytest

from leaddesk.pipeline.clients import Apollo, Hunter
from leaddesk.pipeline.contact import ApolloSource, HunterSource, find_contact
from leaddesk.pipeline.pipeline import run
from leaddesk.storage.store import Store

from test_pipeline import handler, settings

RAVI = {"value": "ravi@payrail.io", "type": "personal", "provenance": "found", "confidence": 94, "first_name": "Ravi", "last_name": "Kumar", "position": "CTO", "verification": {"status": "valid"}}
MEERA = {**RAVI, "value": "meera@payrail.io", "first_name": "Meera", "last_name": "Shah", "position": "Head of Security"}
SALES = {**RAVI, "value": "ana@payrail.io", "first_name": "Ana", "position": "Sales Director"}


class World:
    def __init__(self, apollo=None, hunter=(RAVI,), reveal=None):
        self.calls, self.lines, self.stats = [], [], {"apolloReveals": 0, "hunterSearches": 0}
        self.apollo = apollo if apollo is not None else [{"id": "p1", "first_name": "Meera", "last_name_obfuscated": "S***h", "title": "Head of Security"}]
        self.hunter = hunter
        self.reveal = reveal if reveal is not None else {"name": "Meera Shah", "email": "meera@payrail.io", "organization": {"estimated_num_employees": 180}}
        client = httpx.Client(transport=httpx.MockTransport(self.handle))
        self.sources = [ApolloSource(Apollo("a", client), True, self.stats), HunterSource(Hunter("h", client), self.stats)]

    def handle(self, req):
        if req.url.host == "api.hunter.io":
            self.calls.append("hunter")
            assert req.headers["x-api-key"] == "h" and "h" not in req.url.params.values()
            self.asked = dict(req.url.params)
            return self.answer(self.hunter, lambda x: {"data": {"emails": list(x)}})
        kind = "reveal" if req.url.path.endswith("/match") else "apollo"
        self.calls.append(kind)
        return self.answer(self.reveal, lambda x: {"person": x}) if kind == "reveal" else self.answer(self.apollo, lambda x: {"people": x})

    @staticmethod
    def answer(what, shape):
        if isinstance(what, Exception):
            raise what
        return httpx.Response(what, json={}) if isinstance(what, int) else httpx.Response(200, json=shape(what))

    def find(self, turn, band="qualify"):
        return find_contact(self.sources, turn, "payrail.io", band, "Payrail", self.lines.append)


def test_they_take_turns():
    w = World()
    assert [w.find(t)[0]["foundBy"] for t in range(4)] == ["Apollo", "Hunter", "Apollo", "Hunter"]
    assert w.calls == ["apollo", "reveal", "hunter"] * 2 and w.stats == {"apolloReveals": 2, "hunterSearches": 2}


def test_hunter_gives_the_highest_rung_with_the_email():
    w = World(hunter=(SALES, RAVI, MEERA))
    assert w.find(1) == ({"name": "Meera Shah", "title": "Head of Security", "email": "meera@payrail.io", "rung": 1, "foundBy": "Hunter"}, None, None)
    # From 12 Jan 2027 these filters cost a credit per email instead of one per ten.
    assert not {"seniority", "job_titles", "location", "verification_status"} & set(w.asked) and w.asked["domain"] == "payrail.io"


def test_a_guessed_address_says_so_and_a_dead_one_is_never_used():
    guess = {**MEERA, "provenance": "inferred", "confidence": 71, "verification": {"status": "unknown"}}
    assert "71%" in World(hunter=(guess,)).find(1)[0]["note"]
    dead = {**MEERA, "verification": {"status": "invalid"}}
    assert World(hunter=(dead, RAVI)).find(1)[0]["email"] == "ravi@payrail.io"
    assert World(hunter=({**MEERA, "verification": None, "last_name": None}, RAVI)).find(1)[0]["email"] == "ravi@payrail.io"  # no full name


@pytest.mark.parametrize("trouble", [[], 401, 422, 429, 500, httpx.ConnectError("down")])
def test_the_other_one_steps_in(trouble):
    w = World(apollo=trouble)
    assert w.find(0)[0]["foundBy"] == "Hunter"
    w = World(hunter=trouble)
    assert w.find(1)[0]["foundBy"] == "Apollo"


def test_a_name_without_an_email_is_kept_only_if_nobody_has_the_email():
    assert World(reveal={"name": "Meera Shah"}).find(0)[0]["email"] == "ravi@payrail.io"
    kept = World(reveal={"name": "Meera Shah"}, hunter=()).find(0)[0]
    assert (kept["name"], kept["email"], kept["foundBy"], kept["note"]) == ("Meera Shah", "", "Apollo", "Email not revealed yet.")


def test_nobody_found_and_trouble_are_told_apart():
    assert World(apollo=[], hunter=()).find(0) == (None, None, "No one on the ladder in Apollo or Hunter: human triage.")
    contact, _, note = World(apollo=429, hunter=()).find(0)
    assert contact is None and "Apollo" in note and "429" in note
    w = World(hunter=429)
    w.find(1)
    assert "Hunter" in w.lines[0] and "credits" in w.lines[0]


def test_review_leads_spend_no_apollo_credit():
    w = World()
    assert w.find(0, "review")[0]["email"] == "" and w.calls == ["apollo"]


def test_with_one_key_only_that_one_is_used():
    w = World()
    w.sources = w.sources[1:]
    assert [w.find(t)[0]["foundBy"] for t in range(2)] == ["Hunter", "Hunter"]


def test_whoever_goes_first_changes_every_run(tmp_path):
    base = handler([])

    def h(req):
        return httpx.Response(200, json={"data": {"emails": [RAVI]}}) if req.url.host == "api.hunter.io" else base(req)

    used = []
    for _ in range(2):
        st = settings(tmp_path)
        st.hunter_key, st.db_path = "h", tmp_path / f"{len(used)}.db"
        store = Store(st.db_path)
        for _ in used:
            store.start_run()
        run(st, store, store.start_run(), client=httpx.Client(transport=httpx.MockTransport(h)), sleep=lambda s: None)
        used.append(store.lead("payrail")["contact"]["foundBy"])
    assert sorted(used) == ["Apollo", "Hunter"]


def test_the_key_is_read_and_reported(monkeypatch):
    from fastapi.testclient import TestClient

    from leaddesk.api import create_app
    from leaddesk.config import Settings

    monkeypatch.setenv("HUNTER_API_KEY", " k ")
    assert Settings.from_env().hunter_key == "k"
    assert TestClient(create_app(Settings(hunter_key="k"), Store(":memory:"))).get("/health").json()["hunter"] is True
