"""A run that finds too few companies that fit looks further, and never lowers the bar."""
import httpx
import pytest

from leaddesk.config import Settings
from leaddesk.pipeline import pipeline
from leaddesk.storage.store import Store


def story(name):
    return {"title": f"{name} raises $20M Series B", "summary": "B2B SaaS platform", "link": f"https://news.example/{name}", "published": "2026-12-20", "source": "Inc42", "via": "Inc42"}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """`news[days]` is what the feeds hold that far back. Companies whose name starts with Fit qualify."""
    class W:
        news = {30: [], 60: [], 90: []}
        looked, handled = [], []
        broken: set = set()

        def run(self, **more):
            store = Store(tmp_path / "t.db")
            rid = store.start_run()
            st = Settings(**{"max_new_companies": 2, "apollo_key": "x", **more})
            stats = pipeline.run(st, store, rid, client=httpx.Client(), sleep=lambda _: None)
            return stats, store.run(rid)

    w = W()
    w.looked, w.handled = [], []

    def collect(client, days, log, tavily=None, stats=None):
        w.looked.append(days)
        stats.update(f"news/{i['via']}/stories" for i in w.news[days])
        return list(w.news[days])

    def handle(news, settings, store, run_id, client, web, tavily, model, turns, stats, log, sleep):
        w.handled.append(news["name"])
        if news["name"] in w.broken:
            raise RuntimeError("no")
        store.mark_seen(news["key"], "qualify")
        stats["saved"] += 1
        stats["fit"] += news["name"].startswith("Fit")

    monkeypatch.setattr(pipeline.feeds, "collect", collect)
    monkeypatch.setattr(pipeline, "handle", handle)
    return w


def test_enough_in_one_pass_stops_there(world):
    world.news[30] = [story(n) for n in ("Fita", "Fitb", "Fitc", "Fitd")]
    stats, _ = world.run(max_new_companies=3)
    assert (stats["fit"], stats["passes"], world.looked) == (3, 1, [30])


def test_too_few_goes_on_to_the_next_companies_without_new_searches(world):
    world.news[30] = [story(n) for n in ("Fita", "Nob", "Fitc", "Fitd")]
    stats, _ = world.run()
    assert (stats["fit"], stats["passes"], stats["shortlisted"], world.looked) == (3, 2, 4, [30])


def test_when_the_news_runs_out_it_looks_further_back(world):
    world.news[30] = [story("Fita")]
    world.news[60] = [story("Fita"), story("Fitb"), story("Fitc")]
    stats, run = world.run()
    assert world.looked == [30, 60] and sorted(world.handled) == ["Fita", "Fitb", "Fitc"]
    assert stats["stories"] == 3 and stats["news/Inc42/stories"] == 3  # the story both looks found counts once
    assert any("1 of 3 fit so far" in line for line in run["log"])


def test_three_passes_then_it_says_it_fell_short(world):
    world.news[30] = world.news[60] = world.news[90] = [story("Fita"), story("Nob")]
    stats, run = world.run()
    assert (stats["fit"], stats["passes"]) == (1, 3) and run["status"] == "done"
    assert any("1 of 3 companies fit" in line for line in run["log"])


def test_a_company_that_failed_is_not_tried_again_in_the_same_run(world):
    world.news[30] = [story("Fita"), story("Bad")]
    world.broken = {"Bad"}
    world.run()
    assert world.handled.count("Bad") == 1


def test_the_time_limit_covers_every_pass(world):
    world.news[30] = [story(n) for n in ("Nob", "Noc", "Fitd")]
    stats, _ = world.run(time_budget=-1)
    assert stats["passes"] == 1 and stats["leftForNextRun"] == 2


def test_companies_without_an_email_do_not_count(tmp_path):
    from test_pipeline import handler

    store = Store(tmp_path / "t.db")
    st = Settings(tavily_key="tvly-test", apollo_key="ap-test", apollo_reveal_emails=False, request_delay=0)
    stats = pipeline.run(st, store, store.start_run(), client=httpx.Client(transport=httpx.MockTransport(handler([]))), sleep=lambda _: None)
    assert sum(n for k, n in stats.items() if k.endswith("/qualified")) == 1 and stats["fit"] == 0 and stats["passes"] == 3
