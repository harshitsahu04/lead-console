"""Research on the person we write to: only what a source really says about them, and never a reason to stop a run."""
import json

import httpx

from leaddesk.pipeline.clients import Tavily
from leaddesk.drafts.draft import facts
from leaddesk.llm import LLMError
from leaddesk.pipeline.person import career, research

from test_draft import LEAD, Model

TALK = {"title": "Meera Shah on audits", "url": "https://conf.example/meera", "published_date": "Tue, 01 Dec 2026 08:00:00 GMT",
        "content": "Meera Shah, Head of Security at Payrail, said her team wants every vendor review finished within a week."}
SAID = {"kind": "priority", "note": "Wants vendor reviews done within a week", "quote": "her team wants every vendor review finished within a week", "source": 0}


def tavily(news=(), web=(), status=200):
    asked = []

    def h(req):
        body = json.loads(req.content)
        asked.append(body)
        return httpx.Response(status, json={"results": list(news if body["topic"] == "news" else web)})

    return Tavily("k", httpx.Client(transport=httpx.MockTransport(h))), asked


def found(findings, news=(TALK,), web=(), pages=None):
    t, asked = tavily(news, web)
    m = Model({"findings": findings})
    return research(LEAD, t, m, print, pages), m, asked


def test_a_finding_keeps_its_quote_source_and_date():
    out, m, asked = found([SAID])
    assert out == [{"kind": "priority", "note": SAID["note"], "quote": SAID["quote"], "url": "https://conf.example/meera", "date": "2026-12-01"}]
    assert all('"Meera Shah"' in a["query"] and "Payrail" in a["query"] for a in asked) and {a["topic"] for a in asked} == {"news", "general"}
    assert "meera@payrail.io" not in m.asked[0]


def test_invented_quotes_and_sources_are_dropped():
    out, _, _ = found([{**SAID, "quote": "she is worried about the audit deadline"}, {**SAID, "source": 9}, {**SAID, "quote": "vendor"}, SAID, SAID])
    assert len(out) == 1  # the made-up quote, the missing source, one too short to mean anything, and the repeat


def test_pages_about_someone_else_never_reach_the_model():
    namesake = {**TALK, "content": "Meera Shah won the school chess final this weekend in Pune."}
    colleague = {**TALK, "title": "Payrail hires", "content": "Payrail hired a new head of sales this week, the company said."}
    social = {**TALK, "url": "https://www.instagram.com/meera"}
    out, m, _ = found([SAID], news=(namesake, colleague), web=(social,))
    assert out == [] and m.asked == []


def test_the_companys_own_pages_count_too():
    pages = {"about": {"url": "https://payrail.io/about", "markdown": "We build payroll.\nMeera Shah leads security and is building our trust programme from scratch.\nWe are hiring."}}
    out, _, _ = found([{**SAID, "quote": "is building our trust programme from scratch"}], news=(), pages=pages)
    assert [f["url"] for f in out] == ["https://payrail.io/about"] and "date" not in out[0]


def test_trouble_is_logged_and_can_be_tried_again():
    lines = []
    assert research(LEAD, tavily(status=432)[0], Model({"findings": []}), lines.append) is None and "credits" in lines[0]
    assert research(LEAD, tavily((TALK,))[0], Model(LLMError("daily limit")), lines.append) is None and "daily limit" in lines[1]
    assert research(LEAD, None, Model({}), lines.append) is None and research(LEAD, tavily()[0], None, lines.append) is None


def test_career_facts_come_from_apollo():
    jobs = [{"title": "Head of Security", "organization_name": "Payrail", "start_date": "2025-03-01", "current": True},
            {"title": "Security Lead", "organization_name": "Zeta", "start_date": "2021-01-01", "end_date": "2025-02-01", "current": False},
            {"title": "Analyst", "organization_name": "Old Co", "start_date": "2018-01-01", "end_date": "2020-12-01", "current": False}]
    assert career({"title": "Head of Security", "headline": "Building trust at Payrail", "employment_history": jobs}) == {
        "headline": "Building trust at Payrail", "roleSince": "2025-03", "previously": "Security Lead at Zeta"}
    assert career({"title": "CTO", "headline": "CTO", "employment_history": None}) == {} and career({}) == {}


def test_the_draft_is_told_what_we_found():
    person = {**LEAD["contact"], "career": {"roleSince": "2025-03"}, "research": [{"kind": "priority", "note": "n", "quote": "q", "url": "https://x", "date": "2026-12-01"}]}
    r = facts({**LEAD, "contact": person})["recipient"]
    assert r["career"] == {"roleSince": "2025-03"} and r["research"] == [{"kind": "priority", "note": "n", "quote": "q", "date": "2026-12-01"}]
    assert set(facts(LEAD)["recipient"]) == {"firstName", "title"}


def test_rewriting_an_older_draft_researches_the_person_once(monkeypatch):
    from leaddesk import api
    from test_draft import rewriting

    calls = []
    monkeypatch.setattr(api, "research", lambda *a: calls.append(a) or [{"kind": "update", "note": "n", "quote": "q", "url": "https://x"}])
    w, t = rewriting({"subject": "New", "body": "Better.", "hook": "h"})
    assert t.post("/leads/payrail/draft").status_code == 200 and t.post("/leads/payrail/draft").status_code == 200
    assert len(calls) == 1 and w.store.lead("payrail")["contact"]["research"][0]["note"] == "n" and w.store.lead("payrail")["contact"]["email"]


def test_a_failed_search_does_not_stop_a_rewrite(monkeypatch):
    from leaddesk import api
    from test_draft import rewriting

    monkeypatch.setattr(api, "research", lambda *a: None)
    w, t = rewriting({"subject": "New", "body": "Better.", "hook": "h"})
    assert t.post("/leads/payrail/draft").status_code == 200 and "research" not in w.store.lead("payrail")["contact"]


def test_a_run_researches_only_the_person_it_drafts_to(tmp_path):
    from leaddesk.pipeline.pipeline import run
    from leaddesk.storage.store import Store
    from test_pipeline import handler, settings

    class Writer:
        asked = []

        def json(self, system, text, schema, tries=None):
            given = json.loads(text)
            self.asked.append(given)
            if "sources" in given:
                return {"findings": [SAID]}
            return {"subject": "S", "body": "B", "hook": "H"}

    searches = []
    plain = handler([])

    def h(req):
        if req.url.host == "api.tavily.com" and '"Meera Shah"' in (q := json.loads(req.content))["query"]:
            searches.append(q["topic"])
            return httpx.Response(200, json={"results": [TALK]})
        return plain(req)

    st = settings(tmp_path)
    store = Store(st.db_path)
    run(st, store, store.start_run(), client=httpx.Client(transport=httpx.MockTransport(h)), sleep=lambda s: None, model=Writer())
    assert store.lead("payrail")["contact"]["research"][0]["note"] == SAID["note"] and sorted(searches) == ["general", "news"]
    assert Writer.asked[-1]["recipient"]["research"][0]["quote"] == SAID["quote"]


def test_a_quote_cut_off_by_the_search_ends_on_a_whole_word():
    cut = {**TALK, "content": "Meera Shah of Payrail said reviews must finish without holding up the systems it sup"}
    out, _, _ = found([{**SAID, "quote": "reviews must finish without holding up the systems it sup"}], news=(cut,))
    assert out[0]["quote"] == "reviews must finish without holding up the systems it…"
    out, _, _ = found([{**SAID, "quote": "reviews must finish without holding up the sys"}], news=(cut,))
    assert out[0]["quote"] == "reviews must finish without holding up the…"


def test_a_translated_copy_of_a_story_is_left_out():
    chinese = {**TALK, "url": "https://zh.example/a", "content": "Payrail 的安全主管 Meera Shah 表示,我们的工程挑战是构建能在毫秒内、在极大规模下评估这些动作的基础设施。"}
    out, m, _ = found([SAID], news=(chinese,))
    assert out == [] and m.asked == []
