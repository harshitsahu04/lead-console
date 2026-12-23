"""Session 3's loop: what a person changed is kept, scored, and shown to the model before it writes the next draft."""
import json

from leaddesk.drafts.reviews import lessons, review, share_changed

LEAD = {"id": "payrail", "company": "Payrail", "sector": "Payroll software", "stage": "Series B", "contact": {"name": "Meera Shah", "title": "Head of Security", "rung": 1},
        "draft": {"subject": "S", "body": "a b c d", "hook": "SOC 2 audit"}}
AT = "2026-12-22T05:00:00Z"


def test_the_share_changed_matches_the_dashboard():
    assert [share_changed("a b c d", x) for x in ("a b c d", "a b x d", "")] == [0, 25, 100]
    assert share_changed("Hi Meera, it's fine.", "hi meera it's FINE") == 0 and share_changed("", "") == 0


def test_approving_editing_and_rejecting():
    assert (review(LEAD, "a b c d", "", AT)["action"], review(LEAD, "a b c d", "", AT)["share"]) == ("approved", 0)
    r = review(LEAD, "a b x d", "Clearer", AT)
    assert r == {"id": "payrail", "company": "Payrail", "contact": "Head of Security", "rung": 1, "stage": "Series B", "sector": "Payroll software", "trigger": "SOC 2 audit",
                 "action": "edited", "before": "a b c d", "after": "a b x d", "why": "Clearer", "share": 25, "at": AT}
    r = review(LEAD, None, "Too generic", AT)
    assert (r["action"], r["after"], r["share"]) == ("rejected", "", 100)


def test_lessons_come_from_similar_people_first_and_skip_untouched_drafts():
    made = [review({**LEAD, "id": i, "stage": stage, "contact": {**LEAD["contact"], "rung": rung}}, body, i, AT)
            for i, rung, stage, body in [("other", 4, "Series A", "x"), ("untouched", 1, "Series B", "a b c d"), ("stage", 4, "Series B", "x"), ("role", 1, "Series A", "x"), ("both", 1, "Series B", None)]]
    assert [x["why"] for x in lessons(made, LEAD)] == ["both", "role", "stage", "other"]
    assert lessons(made, LEAD)[0] == {"draft": "a b c d", "sent": None, "why": "both"} and len(lessons(made * 3, LEAD)) == 5


def test_the_model_sees_them_before_writing():
    from leaddesk.drafts.draft import write

    asked = []

    class Model:
        def json(self, system, text, schema):
            asked.append((system, json.loads(text)))
            return {"subject": "S", "body": "B", "hook": "H"}

    signals = {k: {"verdict": "none"} for k in ["enterprise", "compliance", "growth", "certGap", "sensitive", "cloud"]}
    lead = {**LEAD, "oneLiner": "x", "fundedOn": "2026-12-01", "headcount": None, "signals": signals}
    write(lead, "Harshit", Model(), print, [review(LEAD, None, "Never promise a date", AT)])
    system, facts = asked[0]
    assert facts["pastReviews"] == [{"draft": "a b c d", "sent": None, "why": "Never promise a date"}] and "pastReviews" in system


def test_reviews_are_stored_and_can_be_undone():
    from leaddesk.storage.store import Store

    s = Store(":memory:")
    s.save_review("a", {"id": "a", "at": "1"})
    s.save_review("b", {"id": "b", "at": "2"})
    s.save_review("a", {"id": "a", "at": "3"})
    assert s.reviews() == [{"id": "a", "at": "3"}, {"id": "b", "at": "2"}]
    s.delete_review("a")
    assert s.reviews() == [{"id": "b", "at": "2"}]


def test_run_numbers_for_the_rubrics_page():
    from leaddesk.storage.store import Store

    s = Store(":memory:")
    s.finish_run(s.start_run(), "done", {"stories": 5})
    s.finish_run(s.start_run(), "failed", {}, "x")
    assert [(r["status"], r["stats"]) for r in s.run_history()] == [("failed", {}), ("done", {"stories": 5})]


def test_supabase_requests():
    import httpx

    from leaddesk.storage.supa import SupabaseStore

    seen = []

    def h(req):
        seen.append((req.method, req.url.path.rsplit("/", 1)[1], dict(req.url.params), json.loads(req.content) if req.content else None))
        return httpx.Response(200, json=[{"data": {"id": "a"}, "id": 1, "status": "done", "started_at": "t", "stats": {}}])

    s = SupabaseStore("https://x.supabase.co", "sb_secret_t", client=httpx.Client(transport=httpx.MockTransport(h)))
    s.save_review("a", {"id": "a", "at": "2026-12-22T05:00:00Z"})
    s.delete_review("a")
    assert s.reviews() == [{"id": "a"}] and s.run_history() == [{"id": 1, "status": "done", "startedAt": "t", "finishedAt": None, "error": None, "stats": {}}]
    assert seen[0] == ("POST", "reviews", {"on_conflict": "lead_id"}, {"lead_id": "a", "at": "2026-12-22T05:00:00Z", "data": {"id": "a", "at": "2026-12-22T05:00:00Z"}})
    assert seen[1][:3] == ("DELETE", "reviews", {"lead_id": "eq.a"})


def test_the_api_rejects_lists_and_undoes():
    from fastapi.testclient import TestClient

    from leaddesk.api import create_app
    from test_outreach import World

    w = World(desk_key="key")
    with TestClient(create_app(w.settings, w.store, desk=w.desk)) as t:
        assert t.get("/reviews").status_code == 401 and t.get("/runs").status_code == 401
        t.headers["x-desk-key"] = "key"
        assert t.post("/leads/payrail/reject", json={"why": " "}).status_code == 409
        assert t.post("/leads/payrail/reject", json={"why": "Too generic"}).json()["action"] == "rejected"
        assert [r["why"] for r in t.get("/reviews").json()] == ["Too generic"] and t.get("/runs").json() == []
        assert t.post("/leads/payrail/send", json={"subject": "S", "body": "B"}).status_code == 409  # rejected drafts don't go out
        assert t.delete("/leads/payrail/review").status_code == 200 and t.get("/reviews").json() == []
        assert t.post("/leads/payrail/send", json={"subject": "S", "body": "New words", "why": "Better"}).status_code == 200
        (r,) = t.get("/reviews").json()
        assert (r["action"], r["why"], r["after"]) == ("edited", "Better", "New words")
        assert t.delete("/leads/payrail/review").status_code == 409 and t.post("/leads/payrail/reject", json={"why": "x"}).status_code == 409  # it's sent


def test_punctuation_only_edits_count_as_edited_but_change_no_words():
    r = review(LEAD, "a b, c d!", "", AT)
    assert (r["action"], r["share"]) == ("edited", 0)
    assert review(LEAD, " a b c d\n", "", AT)["action"] == "approved"  # sending trims the ends


def test_a_key_with_an_accent_is_a_wrong_key_and_not_a_crash():
    from fastapi.testclient import TestClient

    from leaddesk.api import create_app
    from test_outreach import World

    w = World(desk_key="key")
    with TestClient(create_app(w.settings, w.store, desk=w.desk)) as t:
        assert t.get("/leads", headers={"x-desk-key": "kéy".encode("latin-1")}).status_code == 401


def desk_client(w, **kw):
    from fastapi.testclient import TestClient

    from leaddesk.api import create_app

    return TestClient(create_app(w.settings, w.store, desk=w.desk), headers={"x-desk-key": "key"}, **kw)


class WhileLabelling:
    """The model names what changed, which takes seconds. `then` is what someone does meanwhile."""

    def __init__(self, then):
        self.then = then

    def json(self, *_, **__):
        self.then()
        return {"changes": [{"label": "tone", "note": "Too salesy"}]}


def test_a_draft_cannot_be_sent_while_its_rejection_is_being_labelled():
    from test_outreach import World

    w, answers = World(desk_key="key"), []
    with desk_client(w) as t:
        w.deps.model = WhileLabelling(lambda: answers.append(t.post("/leads/payrail/send", json={"subject": "S", "body": "a b c d"}).status_code))
        assert t.post("/leads/payrail/reject", json={"why": "Too generic"}).status_code == 200
        assert answers == [409] and w.g.sent() == []
        (r,) = t.get("/reviews").json()
        assert r["action"] == "rejected" and r["changes"] == [{"label": "tone", "note": "Too salesy"}]


def test_undoing_a_rejection_while_it_is_being_labelled_stays_undone():
    from test_outreach import World

    w = World(desk_key="key")
    with desk_client(w) as t:
        w.deps.model = WhileLabelling(lambda: t.delete("/leads/payrail/review"))
        t.post("/leads/payrail/reject", json={"why": "Too generic"})
        assert t.get("/reviews").json() == []


def test_a_rejection_that_lands_just_before_the_email_goes_out_stops_it():
    from test_outreach import World

    w = World(desk_key="key")
    create = w.store.create_outreach

    def create_then_rejected(lead_id, *rest):
        w.store.create_outreach = create  # only the first time
        made = create(lead_id, *rest)
        w.store.save_review(lead_id, review(w.store.lead(lead_id), None, "Too generic", AT))
        return made

    w.store.create_outreach = create_then_rejected
    with desk_client(w) as t:
        assert t.post("/leads/payrail/send", json={"subject": "S", "body": "B"}).status_code == 409
        assert w.g.sent() == [] and w.rec["status"] == "failed"
        # Nothing is stuck: undo the rejection and it can go out.
        assert t.delete("/leads/payrail/review").status_code == 200
        assert t.post("/leads/payrail/send", json={"subject": "S", "body": "B"}).status_code == 200


def test_a_rejection_that_loses_to_a_send_is_withdrawn():
    from test_outreach import World

    w = World(desk_key="key")
    save = w.store.save_review

    def sent_first(lead_id, data):
        w.store.save_review = save
        w.store.create_outreach(lead_id, {"leadId": lead_id, "status": "sending"}, 60)
        save(lead_id, data)

    w.store.save_review = sent_first
    with desk_client(w) as t:
        assert t.post("/leads/payrail/reject", json={"why": "Too generic"}).status_code == 409
        assert t.get("/reviews").json() == []
