"""Where the news comes from: Tavily, Google News RSS, TechCrunch and Inc42 together."""
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx

from leaddesk.pipeline import feeds
from leaddesk.pipeline.clients import Tavily


def rss(*stories, days_ago=2):
    when = format_datetime(datetime.now(timezone.utc) - timedelta(days=days_ago))
    return "<rss><channel>" + "".join(f"<item><title>{t}</title><link>{link}</link><pubDate>{when}</pubDate></item>" for t, link in stories) + "</channel></rss>"


def collect(google, tavily=None, days=30):
    """Runs collect() with these answers; returns (stories, log lines, Google requests)."""
    asked, lines = [], []

    def h(req):
        if req.url.host == "news.google.com":
            asked.append(req.url)
            return google
        if req.url.host == "api.tavily.com":
            return httpx.Response(200, json={"results": tavily})
        return httpx.Response(200, text=rss())

    client = httpx.Client(transport=httpx.MockTransport(h))
    items = feeds.collect(client, days, lines.append, Tavily("k", client) if tavily is not None else None)
    return items, lines, asked


def test_google_news_is_read_without_the_publisher_in_the_title():
    items, _, _ = collect(httpx.Response(200, text=rss(("Payrail raises $30M Series B - The Economic Times", "https://news.google.com/a"))))
    assert [(i["title"], i["source"]) for i in items] == [("Payrail raises $30M Series B", "Google News RSS")]


def test_google_news_is_asked_for_recent_indian_edition_stories():
    _, _, asked = collect(httpx.Response(200, text=rss()), days=14)
    assert asked and all(u.path == "/rss/search" and u.params["q"].endswith("when:14d") and u.params["gl"] == "IN" for u in asked)


def test_google_news_is_used_alongside_tavily():
    items, _, _ = collect(httpx.Response(200, text=rss(("Payrail raises $30M", "https://g/1"))),
                          tavily=[{"title": "Certly secures $20M", "url": "https://t/1", "published_date": datetime.now(timezone.utc).isoformat()}])
    assert {i["source"] for i in items} == {"Tavily", "Google News RSS"}


def test_google_news_failing_does_not_stop_the_others():
    items, lines, _ = collect(httpx.Response(503), tavily=[{"title": "Certly secures $20M", "url": "https://t/1"}])
    assert [i["title"] for i in items] == ["Certly secures $20M"]
    assert any("Google News RSS: skipped" in line for line in lines)


def test_the_same_story_from_two_google_searches_counts_once():
    items, _, asked = collect(httpx.Response(200, text=rss(("Payrail raises $30M", "https://g/1"))))
    assert len(asked) > 1 and len(items) == 1
