"""Resend: sending once, reading replies, and what its errors mean."""
import httpx
import pytest

from leaddesk.mail.mail import MailError, Resend, new_text

from fakes import NOW, RESTRICTED, FakeResend

HER, HERE = "meera@payrail.io", "payrail-ab12@desk.resend.example"


@pytest.fixture
def r():
    fake = FakeResend(lambda: NOW)
    return fake, Resend("re_test", "Harshit <onboarding@resend.dev>", fake.client)


def send(mail, **more):
    return mail.send(**{"to": HER, "subject": "S", "text": "Hi", "key": "k1", "reply_to": HERE, **more})


def test_sends_with_the_conversations_reply_address(r):
    fake, mail = r
    assert send(mail, in_reply_to="<a@b>") == "out1"
    (m,) = fake.sent()
    assert (m["from"], m["to"], m["reply_to"], m["text"], m["headers"]) == ("Harshit <onboarding@resend.dev>", HER, HERE, "Hi", {"In-Reply-To": "<a@b>", "References": "<a@b>"})


def test_the_same_key_never_sends_twice(r):
    fake, mail = r
    fake.faults["send"] = ["late"]
    with pytest.raises(MailError) as e:
        send(mail)
    assert e.value.transient and send(mail) == "out1" and len(fake.sent()) == 1


def test_an_invite_is_attached_as_a_calendar_file(r):
    fake, mail = r
    send(mail, invite="BEGIN:VCALENDAR")
    (a,) = fake.sent()[0]["attachments"]
    assert a["filename"] == "invite.ics" and a["content_type"].startswith("text/calendar") and "method=REQUEST" in a["content_type"]
    assert fake.invites() == ["BEGIN:VCALENDAR"]


def test_reads_new_mail_for_one_conversation_only(r):
    fake, mail = r
    fake.reply("Old", HER, to=HERE)
    fake.reply("Someone else's", HER, to="other@desk.resend.example")
    fake.reply("Thursday?\n\nOn Mon, 21 Dec 2026 at 11:00, Harshit <n@x.y> wrote:\n> Hi", HER, to=HERE)
    (m,) = mail.received(HERE, skip={"in1"})
    assert (m["id"], m["from"], m["text"], m["zone"], m["messageId"], m["at"]) == ("in3", HER, "Thursday?", "+05:30", "<in3@mail>", "2026-12-21T05:30:00Z")
    assert fake.calls["read"] == 1  # what it has read before isn't fetched again


def test_messages_come_oldest_first(r):
    fake, mail = r
    fake.reply("1", HER, to=HERE)
    fake.reply("2", HER, to=HERE)
    assert [m["text"] for m in mail.received(HERE, skip=set())] == ["1", "2"]


def test_html_only_mail_is_read_without_the_quoted_thread(r):
    fake, mail = r
    fake.reply("", HER, to=HERE, html="<div>Works <b>for me</b></div><div class='gmail_quote'>On Mon wrote:<blockquote>Hi</blockquote></div>")
    assert mail.received(HERE, skip=set())[0]["text"] == "Works for me"


def test_automatic_forged_and_calendar_answers_are_recognised(r):
    fake, mail = r
    fake.reply("Away", HER, to=HERE, **{"Auto-Submitted": "auto-replied"})
    fake.reply("Hi", HER, to=HERE, dmarc="fail")
    fake.reply("", HER, to=HERE, attachments=[{"filename": "invite.ics", "content_type": "text/calendar"}], Subject="Declined: Intro call")
    a, b, c = mail.received(HERE, skip=set())
    assert a["auto"] and not b["auto"] and b["forged"] and not a["forged"] and c["answer"] == "declined" and not a["answer"]


def test_a_utc_stamp_says_nothing_about_where_they_are(r):
    fake, mail = r
    fake.reply("Hi", HER, to=HERE, zone=None)
    assert mail.received(HERE, skip=set())[0]["zone"] == ""


def test_delivery_status(r):
    fake, mail = r
    fake.events["out1"] = "bounced"
    assert mail.status("out1") == "bounced"


def test_the_webhook_is_added_once(r):
    fake, mail = r
    mail.watch("https://api.example/inbound/x")
    mail.watch("https://api.example/inbound/x")
    assert [(w["endpoint"], w["events"]) for w in fake.webhooks] == [("https://api.example/inbound/x", ["email.received"])]


@pytest.mark.parametrize("answer,transient,setup,says", [
    (RESTRICTED, False, True, "Full access"),
    (httpx.Response(400, json={"name": "validation_error", "message": "API key is invalid"}), False, True, "refused the key"),
    (httpx.Response(403, json={"name": "validation_error", "message": "You can only send testing emails to your own email address (x@y.z)."}), False, False, "verify a domain"),
    (httpx.Response(422, json={"message": "Invalid to"}), False, False, "Invalid to"),
    (httpx.Response(429, json={"message": "slow down"}), True, False, "429"), (httpx.Response(500), True, False, "500"),
    (httpx.Response(429, json={"name": "daily_quota_exceeded", "message": "quota"}), False, False, "quota"),
    (httpx.Response(409, json={"name": "concurrent_idempotent_requests", "message": "in progress"}), True, False, "in progress")])
def test_errors_say_what_to_do(r, answer, transient, setup, says):
    fake, mail = r
    fake.faults["send"] = [answer]
    with pytest.raises(MailError, match=says) as e:
        send(mail)
    assert (e.value.transient, e.value.setup) == (transient, setup) and "x@y.z" not in str(e.value)


def test_quoted_text_is_dropped():
    assert new_text("Works for me\r\n\r\nOn Mon, 21 Dec 2026 at 11:00, Harshit <n@x.y>\r\nwrote:\r\n> Hi Meera") == "Works for me"
    assert new_text("On Thursday I can do 3pm.\nMeera") == "On Thursday I can do 3pm.\nMeera"


def test_each_key_does_what_it_can():
    """A send-only key keeps sending even when the full-access key, used for reading, is wrong."""
    used = {}

    def h(req):
        used[req.method] = req.headers["authorization"]
        return httpx.Response(200, json={"id": "x", "data": []})

    mail = Resend("re_full", "a@b.c", httpx.Client(transport=httpx.MockTransport(h)), send_key="re_send")
    send(mail)
    mail.received(HERE, skip=set())
    assert used == {"POST": "Bearer re_send", "GET": "Bearer re_full"}


def test_settings_with_one_or_both_keys(monkeypatch):
    from leaddesk.config import Settings

    keys = lambda: (Settings.from_env().resend_key, Settings.from_env().resend_send_key)  # noqa: E731
    monkeypatch.setenv("RESEND_API_KEY", "re_send")
    assert keys() == ("re_send", "re_send")
    monkeypatch.setenv("RESEND_FULL_ACCESS_API", ' "re_full" ')  # pasted with quotes
    assert keys() == ("re_full", "re_send")
    monkeypatch.delenv("RESEND_API_KEY")
    assert keys() == ("re_full", "re_full")


@pytest.mark.parametrize("key,says", [("re_hSA5L6rw...", "14 characters"), ("sk_" + "a" * 33, "doesn't start with re_"), ("re_12345678_" + "a" * 24, "deleted")])
def test_a_refused_key_says_what_looks_wrong_without_showing_it(key, says):
    client = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(401, json={"message": "API key is invalid"})))
    with pytest.raises(MailError, match=says) as e:
        Resend(key, "a@b.c", client).received(HERE, skip=set())
    assert key not in str(e.value) and "RESEND_FULL_ACCESS_API" in str(e.value) and e.value.setup


@pytest.mark.parametrize("pasted", ["RESEND_FULL_ACCESS_API=re_12345678_abcdefghijklmnopqrstuvwx", 'const resend = new Resend("re_12345678_abcdefghijklmnopqrstuvwx");', "Bearer re_12345678_abcdefghijklmnopqrstuvwx"])
def test_a_key_pasted_with_text_around_it_still_works(monkeypatch, pasted):
    from leaddesk.config import Settings

    monkeypatch.setenv("RESEND_FULL_ACCESS_API", pasted)
    assert Settings.from_env().resend_key == "re_12345678_abcdefghijklmnopqrstuvwx"


def test_a_wrong_value_describes_its_shape_only():
    client = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(401, json={"message": "API key is invalid"})))
    with pytest.raises(MailError, match="36 characters") as e:
        Resend("8f14e45f-ceea-467f-a0e6-1b2c3d4e5f60", "a@b.c", client).received(HERE, skip=set())
    assert "looks like an ID" in str(e.value) and "8f14" not in str(e.value)
