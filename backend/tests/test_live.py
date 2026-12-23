"""Replies answered within seconds while a dashboard is open, through a pretend Gmail."""
import json
import time

import anyio
import pytest
from fastapi.testclient import TestClient

from leaddesk.api import create_app
from leaddesk.live import Watcher, stream
from leaddesk.llm import LLMError
from leaddesk.mail.gmail import Gmail
from leaddesk.mail.mail import MailError

from fake_gmail import ME, PASSWORD, FakeGmail
from fakes import ScriptedModel
from test_outreach import LEAD, MEERA, World

ANSWER = ("send_answer", {"message": "Shall we talk?"})


@pytest.fixture
def w():
    w = World(desk_key="key")
    w.gmail = FakeGmail()
    w.deps.mail = Gmail(ME, PASSWORD, "Harshit", w.gmail.smtp, w.gmail.imap)
    return w.started()


def until(true, seconds=5):
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "took too long"
        time.sleep(0.01)


@pytest.fixture
def watching(w):
    made = []

    def start(**more):
        x = Watcher(w.desk, **{"seconds": 20, "look_every": 0.02, "retry": 0.05, **more})
        made.append(x)
        x.thread.start()
        until(lambda: w.gmail.logins > start.logins)
        return x

    start.logins = w.gmail.logins
    yield start
    for x in made:
        x.stop.set()
        x.thread.join(5)
        assert not x.thread.is_alive()


def answers(w):
    return [m for m in w.rec["messages"] if m["from"] == "us"][1:]


def test_listening_names_only_what_is_new(w):
    with w.deps.mail.listen() as new:
        assert new() == set()
        w.gmail.reply("harshit+x@gmail.example", "Hi")
        assert new() == {"harshit+x@gmail.example"} and new() == set()


def test_a_reply_is_answered_right_away(w, watching):
    w.deps.model = ScriptedModel(ANSWER)
    watching()
    w.gmail.reply(w.rec["replyTo"], "Tell me more")
    until(lambda: len(answers(w)) == 1)
    assert w.rec["status"] == "waiting"


def test_a_reply_that_came_before_anyone_looked_is_found(w, watching):
    w.gmail.reply(w.rec["replyTo"], "Tell me more")
    w.deps.model = ScriptedModel(ANSWER)
    watching()
    until(lambda: len(answers(w)) == 1)


def test_a_reply_during_a_lock_is_answered_after_it(w, watching):
    w.deps.model = ScriptedModel(ANSWER)
    x = watching()
    time.sleep(0.2)  # the first full check is over
    rec = w.store.claim_outreach("payrail", 60)
    w.gmail.reply(rec["replyTo"], "Tell me more")
    time.sleep(0.3)
    assert not answers(w) and x.problem == ""
    w.store.save_outreach("payrail", rec, release=True)
    until(lambda: len(answers(w)) == 1)


def test_two_dashboards_answer_once(w, watching):
    w.deps.model = ScriptedModel(ANSWER)
    watching()
    watching()
    w.gmail.reply(w.rec["replyTo"], "Tell me more")
    until(lambda: len(answers(w)) == 1)
    time.sleep(0.3)
    assert len(answers(w)) == 1 and len(w.gmail.sent()) == 2


def test_a_dropped_connection_is_opened_again(w, watching):
    w.deps.model = ScriptedModel(ANSWER)
    w.gmail.drop = 1
    watching()
    until(lambda: w.gmail.drop == 0)
    w.gmail.reply(w.rec["replyTo"], "Tell me more")
    until(lambda: len(answers(w)) == 1)


def test_a_model_that_was_busy_is_asked_again(w, watching):
    w.deps.model = ScriptedModel(LLMError("rate limit"), ANSWER)
    x = watching()
    w.gmail.reply(w.rec["replyTo"], "Tell me more")
    until(lambda: len(answers(w)) == 1 and x.problem == "")


def test_a_wrong_password_is_said_once_and_not_tried_again(w, watching, monkeypatch):
    tried = []

    def listen():
        tried.append(1)
        raise MailError("Gmail refused the sign-in", setup=True)

    monkeypatch.setattr(w.deps.mail, "listen", listen)
    w.gmail.logins += 1  # nothing will sign in
    x = watching()
    until(lambda: x.problem)
    time.sleep(0.2)
    assert len(tried) == 1


def test_the_stream_sends_each_change(w):
    w.deps.model = ScriptedModel(ANSWER)

    async def read():
        got = []
        x = Watcher(w.desk, seconds=1.5, look_every=0.02)
        async for part in stream(x, lambda: {"items": w.store.outreach()}, push_every=0.02):
            kind, data = part.split("\n")[:2]
            assert kind == "event: outreach" and part.endswith("\n\n")
            got.append(json.loads(data.removeprefix("data: "))["items"][0]["messages"][-1])
            if len(got) == 1:
                w.gmail.reply(w.rec["replyTo"], "Tell me more")
        return got

    got = anyio.run(read)
    assert got[0]["from"] == "us" and got[-1]["from"] == "us" and "Shall we talk?" in got[-1]["text"]


def test_an_answer_being_written_survives_the_page_closing(w):
    model = ScriptedModel(ANSWER)
    turn, began = model.turn, []

    def slow(*a):
        began.append(1)
        time.sleep(0.4)
        return turn(*a)

    model.turn = slow
    w.deps.model = model
    w.gmail.reply(w.rec["replyTo"], "Tell me more")

    async def leave():
        async with anyio.create_task_group() as g:
            async def read():
                async for _ in stream(Watcher(w.desk, look_every=0.02), lambda: {}, push_every=0.02):
                    pass
            g.start_soon(read)
            while not began:
                await anyio.sleep(0.01)
            g.cancel_scope.cancel()

    anyio.run(leave)
    assert len(answers(w)) == 1


def test_the_stream_needs_the_key(w, monkeypatch):
    with TestClient(create_app(w.settings, w.store, desk=w.desk)) as t:
        assert t.get("/outreach/stream").status_code == 401
        monkeypatch.setattr("leaddesk.api.Watcher", lambda desk: Watcher(desk, seconds=0.2, look_every=0.02))
        r = t.get("/outreach/stream", headers={"x-desk-key": "key"})
    assert r.headers["content-type"].startswith("text/event-stream")
    first = json.loads(r.text.split("data: ")[1].split("\n")[0])
    assert first["items"][0]["to"] == MEERA and "known" not in first["items"][0] and first["items"][0]["company"] == LEAD["company"]
