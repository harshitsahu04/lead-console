"""Drafts: what the model is told, what comes back, and the fallback."""
import json

from leaddesk.agent.agent import TOOLS
from leaddesk.drafts.draft import facts, write
from leaddesk.llm import LLMError

LEAD = {
    "company": "Payrail", "oneLiner": "Payroll APIs.", "sector": "Payroll software", "stage": "Series B", "stageEstimated": True,
    "fundedOn": "2026-12-10", "headcount": 180, "contact": {"name": "Meera Shah", "title": "Head of Security", "email": "meera@payrail.io", "rung": 1},
    "signals": {k: {"verdict": "none"} for k in ["enterprise", "growth", "certGap", "sensitive", "cloud"]} | {"compliance": {"verdict": "strong", "evidence": "Our SOC 2 audit is in progress."}},
}


class Model:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def json(self, system, text, schema, tries=None):
        self.asked.append(text)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_the_model_writes_from_the_evidence_only():
    m = Model({"subject": "Your SOC 2\naudit", "body": "You wrote that the audit is in progress.", "hook": "SOC 2 audit under way"})
    assert write(LEAD, "Harshit", m, print) == {"subject": "Your SOC 2 audit", "body": "Hi Meera,\n\nThis is about Sprinto for Payrail.\n\nYou wrote that the audit is in progress.\n\nBest,\nHarshit", "hook": "SOC 2 audit under way"}
    given = json.loads(m.asked[0])
    assert given["evidence"] == [{"signal": "compliance", "strength": "strong", "quote": "Our SOC 2 audit is in progress."}] and "pastReviews" not in given
    assert "meera@payrail.io" not in m.asked[0]  # the address isn't needed to write the email


def test_template_when_the_model_is_missing_or_fails():
    lines = []
    assert write(LEAD, "Harshit", None, lines.append)["hook"] == "Compliance work under way"
    assert write(LEAD, "Harshit", Model(LLMError("the Groq key was refused")), lines.append)["hook"] == "Compliance work under way" and "key was refused" in lines[0]
    assert write(LEAD, "Harshit", Model({"subject": " ", "body": "x", "hook": "y"}), lines.append)["body"].startswith("Hi Meera,")


def test_every_draft_names_the_company():
    from leaddesk.drafts.draft import HOOK_ORDER, draft, name_company

    for hook in HOOK_ORDER:
        body = draft(LEAD | {"signals": {k: {"verdict": "strong" if k == hook else "none", "evidence": "x"} for k in HOOK_ORDER}}, "Harshit")["body"]
        assert body.count("Payrail") >= 1 and body.startswith("Hi Meera,")
    assert name_company("Hi A,\n\nI saw payrail's site.", "Payrail") == "Hi A,\n\nI saw payrail's site."
    assert "about Sprinto for Rail." in name_company("Hi A,\n\nPayrail is hiring.", "Rail")  # inside another word doesn't count
    assert name_company("No greeting here", "C++ Labs") == "This is about Sprinto for C++ Labs.\n\nNo greeting here"


def test_a_certified_company_is_never_told_it_lacks_a_certificate():
    named = "We are SOC 2 Type II certified."
    lead = LEAD | {"certified": True, "signals": LEAD["signals"] | {"certGap": {"verdict": "strong", "evidence": named}}}
    made = write(lead, "Harshit", None, print)
    assert named in made["body"] and "current" in made["subject"] and "couldn't see" not in made["body"]
    assert facts(lead)["alreadyCertified"] is True and facts(LEAD)["alreadyCertified"] is False


def test_a_security_page_nobody_could_read_is_not_called_a_missing_certificate():
    from leaddesk.scraper.evidence import judge

    signals = judge({"home": {"url": "https://payrail.io", "markdown": "Payroll."}}, {}, {"security": "https://trust.payrail.io/"})[0]
    lead = LEAD | {"signals": signals}
    made = write(lead, "Harshit", None, print)
    assert "couldn't see" not in made["body"] and made["hook"] != "No SOC 2 or ISO 27001 yet"
    m = Model({"subject": "Hello", "body": "Payrail", "hook": "h"})
    write(lead, "Harshit", m, print)
    assert json.loads(m.asked[0])["certificationUnknown"] is True and facts(LEAD)["certificationUnknown"] is False


def test_stage_guess_is_passed_on():
    assert facts(LEAD)["stageEstimated"] is True


def test_tool_descriptions_follow_session_4():
    for t in TOOLS:
        assert t["input_schema"]["additionalProperties"] is False and set(t["input_schema"]["required"]) == set(t["input_schema"]["properties"])
        assert all(part in t["description"] for part in ("Use ", "Do not use", "Returns"))  # the four rules


def rewriting(answer, **more):
    from fastapi.testclient import TestClient

    from leaddesk.api import create_app
    from test_outreach import World

    w = World(desk_key="key")
    w.store.save_lead(1, "payrail", {**LEAD, "id": "payrail", "certified": False, "draft": {"subject": "Old", "body": "Old", "hook": "Old"}, **more})
    w.deps.model = Model(answer)
    t = TestClient(create_app(w.settings, w.store, desk=w.desk))
    t.headers["x-desk-key"] = "key"
    return w, t


def test_a_waiting_draft_can_be_rewritten():
    w, t = rewriting({"subject": "New", "body": "Better.", "hook": "SOC 2 audit"})
    r = t.post("/leads/payrail/draft")
    assert r.status_code == 200 and r.json()["body"] == "Hi Meera,\n\nThis is about Sprinto for Payrail.\n\nBetter.\n\nBest,\nHarshit" and w.store.lead("payrail")["draft"] == r.json()


def test_a_rewrite_that_fails_keeps_the_old_draft_and_says_why():
    w, t = rewriting(LLMError("Groq's free daily limit is used up"))
    r = t.post("/leads/payrail/draft")
    assert r.status_code == 502 and "daily limit" in r.json()["detail"] and w.store.lead("payrail")["draft"]["body"] == "Old"


def test_only_a_draft_still_waiting_can_be_rewritten():
    w, t = rewriting({"subject": "S", "body": "B", "hook": "H"}, draft=None)
    assert t.post("/leads/payrail/draft").status_code == 409 and t.post("/leads/nobody/draft").status_code == 409
    w, t = rewriting({"subject": "S", "body": "B", "hook": "H"})
    w.desk.send("payrail", "S", "B")
    assert t.post("/leads/payrail/draft").status_code == 409
