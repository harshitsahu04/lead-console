"""Session 3's Capture step: what a person changed in a draft, in words the next draft can learn from."""
import pytest

from leaddesk.llm import LLMError
from leaddesk.drafts.reviews import LABELS, label, lessons, review

from test_draft import Model
from test_outreach import World
from test_reviews import AT, LEAD

DRAFT = "Hi Meera,\n\nCongrats on the round.\n\nSprinto collects the evidence for you.\n\nWould a 15-minute call be useful?\n\nBest,\nHarshit"


def edited(after, why=""):
    return review({**LEAD, "draft": {**LEAD["draft"], "body": DRAFT}}, after, why, AT)


def names(changes):
    return [c["label"] for c in changes]


def test_the_model_names_what_changed():
    m = Model({"changes": [{"label": "hook", "note": "Opened with their audit"}, {"label": "hook", "note": "again"}, {"label": "nonsense", "note": "x"}]})
    assert label(edited(DRAFT.replace("Congrats on the round.", "Your SOC 2 audit is under way.")), m) == [{"label": "hook", "note": "Opened with their audit"}]


def test_nothing_to_label_when_the_draft_was_approved():
    m = Model({"changes": []})
    assert label(edited(DRAFT), m) == [] and m.asked == []


@pytest.mark.parametrize("model", [None, Model(LLMError("down")), Model({}), Model({"changes": []})])
def test_rules_take_over_when_the_model_has_no_answer(model):
    opener = DRAFT.replace("Congrats on the round.", "Your SOC 2 audit is under way.")
    ask = DRAFT.replace("Would a 15-minute call be useful?", "Can I send a two-page summary?")
    short = "Hi Meera,\n\nCongrats on the round.\n\nWould a 15-minute call be useful?\n\nBest,\nHarshit"
    assert names(label(edited(opener), model)) == ["hook"]
    assert names(label(edited(ask), model)) == ["cta"]
    assert names(label(edited(short), model)) == ["length"]


def test_a_rejection_is_only_labelled_by_the_model():
    r = edited(None, "Promised a date")
    assert label(r, None) == [] and names(label(r, Model({"changes": [{"label": "accuracy", "note": "Promised a date"}]}))) == ["accuracy"]
    assert "accuracy" in LABELS


def test_the_next_draft_sees_the_labels():
    r = {**edited("x", "Clearer"), "changes": [{"label": "cta", "note": "Softer ask"}]}
    assert lessons([r], LEAD)[0]["changed"] == ["cta: Softer ask"]


def test_an_edited_email_is_labelled_after_it_is_sent():
    w = World()
    w.deps.model = Model({"changes": [{"label": "tone", "note": "Warmer"}]})
    w.desk.send("payrail", "S", "Something else entirely", "Warmer")
    assert w.store.reviews()[0]["changes"] == [{"label": "tone", "note": "Warmer"}]


def test_labelling_trouble_never_hides_that_the_email_went_out():
    class Broken:
        def json(self, *_, **__):
            raise RuntimeError("anything")

    w = World()
    w.deps.model = Broken()
    assert w.desk.send("payrail", "S", "Something else entirely")["status"] == "waiting" and w.store.reviews()[0]["action"] == "edited"


def test_a_rejection_through_the_api_is_labelled():
    from fastapi.testclient import TestClient

    from leaddesk.api import create_app

    w = World(desk_key="key")
    w.deps.model = Model({"changes": [{"label": "angle", "note": "Wrong reason to write"}]})
    with TestClient(create_app(w.settings, w.store, desk=w.desk)) as t:
        r = t.post("/leads/payrail/reject", json={"why": "Wrong angle"}, headers={"x-desk-key": "key"}).json()
    assert names(r["changes"]) == ["angle"] and w.store.reviews()[0]["changes"] == r["changes"]
