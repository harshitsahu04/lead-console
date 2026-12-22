"""What the desk does with nobody clicking: sending a run's best drafts, and answering questions."""
import httpx
import pytest
from fastapi.testclient import TestClient

from leaddesk.agent.agent import MAX_ANSWERS
from leaddesk.api import create_app
from leaddesk.llm import LLMError
from leaddesk.mail.mail import MailError
from leaddesk.rubrics import WEIGHTS

from fakes import ScriptedModel
from test_outreach import BOOK, CHECK, INBOX, LEAD, MEERA, World, offer


def signals(**weaker):
    return {k: {"verdict": weaker.get(k, "strong"), "evidence": "x"} for k in WEIGHTS}


def lead(name, run=7, **more):
    return {**LEAD, "id": name.lower(), "company": name, "runId": run, "signals": signals(), **more}


def desk(*leads, **settings):
    w = World(**{"test_mode": True, "test_inbox": INBOX, "desk_key": "key", **settings})
    w.store._exec("DELETE FROM leads")
    for x in leads:
        w.store.save_lead(x["runId"], x["id"], x)
    return w


def says(text):
    return ("send_answer", {"message": text})


# --- sending by itself -------------------------------------------------------------------------------

def test_the_best_three_go_out_and_each_names_its_company():
    w = desk(lead("Old", run=6), lead("Weak", signals=signals(sensitive="none", cloud="none")), lead("Aye"), lead("Bee"), lead("Cee"))
    assert w.desk.dispatch(7) == {"target": 3, "sent": 3, "errors": []}
    assert {r["leadId"] for r in w.store.outreach()} == {"aye", "bee", "cee"} and {m["to"] for m in w.g.sent()} == {INBOX}
    assert all(r["company"] in r["messages"][0]["text"] for r in w.store.outreach()) and sorted(m["text"].split(" for ")[1].split(".")[0] for m in w.g.sent()) == ["Aye", "Bee", "Cee"]
    assert w.store.reviews() == []  # nobody reviewed them


def test_asking_twice_sends_no_more():
    w = desk(*[lead(n) for n in ("Aye", "Bee", "Cee", "Dee")])
    w.desk.dispatch(7)
    assert w.desk.dispatch(7)["sent"] == 3 and len(w.g.sent()) == 3


def test_earlier_drafts_fill_up_a_run_that_found_too_few():
    w = desk(lead("Old", run=6), lead("Aye"))
    assert w.desk.dispatch(7)["sent"] == 2 and w.g.sent()[0]["text"].count("Aye") == 1


def test_what_may_not_be_sent_is_passed_over():
    w = desk(lead("Noaddress", contact={**LEAD["contact"], "email": ""}), lead("Low", signals=signals(enterprise="none", compliance="none")),
             lead("Rejected"), lead("Nodraft", draft=None), lead("Fine"))
    w.store.save_review("rejected", {"id": "rejected", "action": "rejected", "at": "2026-12-21T00:00:00Z"})
    assert w.desk.dispatch(7) == {"target": 3, "sent": 1, "errors": []} and w.store.outreach()[0]["leadId"] == "fine"


def test_a_certified_company_is_left_out_unless_the_switch_is_on():
    assert desk(lead("Cert", certified=True)).desk.dispatch(7)["sent"] == 0
    w = desk(lead("Cert", certified=True), accept_certified=True)
    assert w.desk.dispatch(7)["sent"] == 1


def test_a_draft_that_fails_makes_way_for_the_next():
    w = desk(*[lead(n) for n in ("Aye", "Bee", "Cee", "Dee")])
    w.g.faults["send"] = [httpx.Response(422, json={"message": "nope"})]
    out = w.desk.dispatch(7)
    assert out["sent"] == 3 and len(out["errors"]) == 1 and len(w.g.sent()) == 3


def test_a_broken_account_stops_at_once(monkeypatch):
    w = desk(lead("Aye"), lead("Bee"))
    monkeypatch.setattr(w.desk.d.mail, "send", lambda *a, **k: (_ for _ in ()).throw(MailError("wrong password", setup=True)))
    with pytest.raises(MailError):
        w.desk.dispatch(7)
    assert len(w.store.outreach()) == 1


@pytest.mark.parametrize("how", [{"test_mode": False}, {"auto_send": 0}])
def test_real_prospects_still_need_a_person(how):
    w = desk(lead("Aye"), **how)
    assert w.desk.dispatch(7)["target"] == 0 and w.g.sent() == []


def test_only_the_latest_finished_run_can_send():
    w = desk(lead("Aye", run=2))
    with TestClient(create_app(w.settings, w.store, desk=w.desk)) as t:
        first, last = w.store.start_run(), w.store.start_run()
        assert t.post(f"/runs/{last}/dispatch").status_code == 401
        t.headers["x-desk-key"] = "key"
        assert t.post(f"/runs/{last}/dispatch").status_code == 409  # still going
        w.store.finish_run(last, "done", {})
        assert t.post(f"/runs/{first}/dispatch").status_code == 409
        assert t.post(f"/runs/{last}/dispatch").json()["sent"] == 1
        got = t.get("/outreach").json()
        assert got["autoSend"] == 3 and got["items"][0]["run"] == last


def test_your_own_words_go_out_as_typed():
    w = desk(lead("Aye"))
    w.desk.send("aye", "Hello", "Just this.")
    assert w.g.sent()[0]["text"] == "Just this." and w.store.reviews()[0]["action"] == "edited"


# --- answering ---------------------------------------------------------------------------------------

@pytest.fixture
def w():
    return World().started()


def test_a_question_is_answered_without_a_person(w):
    r = w.says("What does it cost?", says("I don't have a price to hand, as it depends on your team. A 15-minute call is the quickest way to a quote."))
    assert r["status"] == "waiting" and r["needs"] == ""
    mail = w.g.sent()[-1]
    assert mail["to"] == MEERA and mail["text"].startswith("Hi Meera,") and "Payrail" in mail["text"] and mail["subject"].startswith("Re: ")
    assert w.says("Fine, Thursday 3?", BOOK)["status"] == "booked"


@pytest.mark.parametrize("bad", ["It's $5,000 a year.", "About 5000 a year.", "Roughly 4 lakh.", "See https://sprinto.com", "We have 9,999 customers.", " "])
def test_it_cannot_invent_prices_numbers_or_links(w, bad):
    r = w.says("Cost?", says(bad), says("I don't have that to hand. Shall we talk?"))
    assert r["status"] == "waiting" and len(w.g.sent()) == 2 and "to hand" in w.g.sent()[-1]["text"]


def test_it_may_use_the_facts_and_their_own_numbers(w):
    w.says("We are 90 people. Do you cover ISO 27001?", says("Yes, ISO 27001 and more than 200 others, also for 90 people."))
    assert len(w.g.sent()) == 2


def test_offered_times_cannot_carry_a_price(w):
    r = w.says("Cost? And when?", CHECK, lambda h: ("propose_times", {"message": "It's ₹4 lakh.", "times": [h["open_times"][0]["start"]]}),
               lambda h: ("ask_human", {"reason": h["error"]}))
    assert "money" in r["needs"] and len(w.g.sent()) == 1


def test_two_machines_do_not_write_for_ever(w):
    for i in range(MAX_ANSWERS):
        assert w.says(f"And {i}?", says("Good question. Shall we talk?"))["status"] == "waiting"
    assert w.says("And?", says("Again."))["status"] == "needs_you" and len(w.g.sent()) == 1 + MAX_ANSWERS


def test_a_question_after_booking_is_answered_and_stays_booked(w):
    w.says("Thursday 3", BOOK)
    r = w.says("Who will join?", says("I will, and you can bring your team."))
    assert r["status"] == "booked" and "bring your team" in w.g.sent()[-1]["text"]
    assert w.says("Thanks!", ("keep_waiting", {"reason": "Just thanks."}))["status"] == "booked"


def test_the_model_failing_after_booking_keeps_the_reply_for_later(w):
    w.says("Thursday 3", BOOK)
    r = w.says("Who joins?", LLMError("down"))
    assert r["status"] == "booked" and r["messages"][-1]["from"] != "them"
    for _ in range(2):
        w.deps.model = ScriptedModel(LLMError("down"))
        w.desk.check()
    assert w.rec["status"] == "needs_you"


def test_the_reply_shows_while_the_agent_works(w):
    shown = []
    model = ScriptedModel(says("Shall we talk?"))
    turn = model.turn
    model.turn = lambda *a: shown.append(w.rec["messages"][-1]["text"]) or turn(*a)
    w.g.reply("Cost?", MEERA)
    w.deps.model = model
    w.desk.check()
    assert shown == ["Cost?"]


def test_colleagues_at_the_test_inbox_may_answer():
    w = World(test_mode=True, test_inbox="info@dayone.example").started()
    r = w.says("Sure", CHECK, offer(0), sender="asha@dayone.example")
    assert r["status"] == "waiting" and w.g.sent()[-1]["to"] == "info@dayone.example"
    assert w.says("Hi", sender="asha@elsewhere.example")["status"] == "needs_you"


def test_sharing_a_public_mail_provider_is_not_being_colleagues():
    w = World(test_mode=True, test_inbox="me@gmail.com").started()
    assert w.says("Hi", sender="stranger@gmail.com")["status"] == "needs_you"


@pytest.mark.parametrize("bad", ["We can arrange introductions to fintech clients who use Sprinto.", "I'll connect you with a customer.", "We guarantee you'll pass.",
                                 "Companies of Payrail\u2019s size have successfully used Sprinto.", "We could provide two references."])
def test_it_cannot_promise_what_nobody_agreed_to(w, bad):
    r = w.says("Who uses it?", says(bad), ("ask_human", {"reason": "stuck"}))
    assert r["needs"] == "stuck" and len(w.g.sent()) == 1


@pytest.mark.parametrize("fine", ["We can\u2019t guarantee a date: independent auditors decide.", "I don't have customer names to share here, but you can ask for references on a call.",
                                  "Startups on their first certification and larger teams both use it."])
def test_saying_no_to_a_promise_is_fine(w, fine):
    assert w.says("Sure?", says(fine))["status"] == "waiting" and len(w.g.sent()) == 2
