"""Each reply is labelled by two models, for the Live results page. Nothing the agent does may depend on it."""
import json
from datetime import timedelta

import pytest

from leaddesk.agent.outreach import READ_AGAIN
from leaddesk.agent.reading import LABELS, disagreement, said
from leaddesk.llm import LLMError

from test_outreach import MEERA, World

ANSWER = ("send_answer", {"message": "Yes, it does."})


class Reader:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def json(self, system, text, schema, tries=1):
        self.asked.append(json.loads(text))
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return dict(zip(("label", "reason", "words"), a, strict=True))


def answered(world, text, first, second, step=ANSWER):
    """She writes, the agent answers, and both models read it."""
    world.deps.second = second
    world.time += timedelta(minutes=10)
    world.g.reply(text, MEERA)
    from fakes import ScriptedModel
    world.deps.model = ScriptedModel(step)
    world.deps.model.json = first.json
    world.desk.check()
    return next(m for m in world.rec["messages"] if m["from"] == "them")


def test_two_models_read_a_reply_and_the_score_is_how_far_apart_they_are():
    w = World().started()
    a, b = Reader(("needs_more_info", " Asks about\nscope. ", "does it cover ISO")), Reader(("not_interested", "No.", "something she never wrote"))
    r = answered(w, "Hi,\nDoes it\ncover ISO 27001?", a, b)["reading"]
    assert (r["label"], r["reason"], r["words"]) == ("needs_more_info", "Asks about scope.", "Does it cover ISO")
    assert r["second"] == {"label": "not_interested", "reason": "No.", "words": ""} and r["score"] == 0.67
    assert a.asked == b.asked and len(a.asked[0]["earlier"]) == 1  # the same question: neither hears what the other said, nor what we answered
    assert w.rec["status"] == "waiting" and len(w.g.sent()) == 2
    w.desk.check()
    assert len(a.asked) == 1  # once is enough


def test_the_score_follows_the_order_of_the_labels():
    assert list(LABELS) == ["interested", "needs_more_info", "hesitant", "not_interested"]
    assert [disagreement("interested", x) for x in LABELS] == [0, 0.33, 0.67, 1] and disagreement("not_interested", "interested") == 1


def test_a_quote_must_be_in_the_reply():
    assert said('"We\u2019ve looked at a few tools."', "Thanks. We've looked\nat a few tools.") == "We've looked at a few tools."
    assert said("we love it", "No thanks") == "" and said("", "No") == ""


def test_when_the_second_model_fails_there_is_a_reading_and_no_score():
    w, first, second = World().started(), Reader(("needs_more_info", "Asks.", "cover ISO")), Reader(LLMError("limit"), ("interested", "Yes.", ""))
    r = answered(w, "Does it cover ISO?", first, second)["reading"]
    assert r["label"] == "needs_more_info" and "score" not in r and "second" not in r
    w.time += timedelta(minutes=2)
    w.desk.check()
    r = next(m for m in w.rec["messages"] if m["from"] == "them")["reading"]
    assert r["score"] == 0.33 and len(first.asked) == 1  # only the second one is asked again


@pytest.mark.parametrize("bad", [LLMError("limit"), ("maybe", "?", "?")])
def test_a_failed_reading_changes_nothing_and_is_tried_again_later(bad):
    w = World().started()
    first = Reader(*[bad] * 20)
    m = answered(w, "Does it cover ISO?", first, None)
    assert "label" not in m["reading"] and w.rec["status"] == "waiting" and len(w.g.sent()) == 2
    w.desk.check()
    assert len(first.asked) == 1  # not at once: checks run every few minutes, and the limit is per day
    for _ in range(10):
        w.time += timedelta(minutes=61)
        w.desk.check()
    assert len(first.asked) == 1 + len(READ_AGAIN)


def test_a_no_is_read_although_it_closes_the_conversation():
    w = World().started()
    r = answered(w, "Not interested, thanks.", Reader(("not_interested", "Says no.", "Not interested")), Reader(("not_interested", "No.", "Not interested")), ("update_crm", {"note": "Said no"}))
    assert w.rec["status"] == "closed" and r["reading"]["score"] == 0


def test_an_automatic_reply_is_not_read():
    w = World().started()
    w.deps.second = w.deps.model = Reader()
    w.g.reply("I am away.", MEERA, **{"Auto-Submitted": "auto-replied"})
    w.desk.check()
    assert any(m["text"].startswith("Automatic reply") for m in w.rec["messages"]) and not any("reading" in m for m in w.rec["messages"])


def test_someone_else_may_be_reading_it():
    w = World().started()
    answered(w, "Does it cover ISO?", Reader(LLMError("x")), None)
    mid = next(m["id"] for m in w.rec["messages"] if m["from"] == "them")
    assert not w.desk._keep_reading("payrail", mid, 0, {"tries": 1, "at": "x"}) and w.desk._keep_reading("payrail", mid, 1, {"tries": 2, "at": "x"})
    assert w.store.claim_outreach("payrail", 1)  # and it's left unlocked
