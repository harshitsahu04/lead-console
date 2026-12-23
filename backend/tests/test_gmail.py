"""Gmail with an app password: the same interface as Resend, over SMTP and IMAP."""
import smtplib

import pytest

from leaddesk.mail.gmail import Gmail
from leaddesk.mail.mail import MailError

from fake_gmail import ME, PASSWORD, FakeGmail

HER = "meera@payrail.io"


@pytest.fixture
def g():
    fake = FakeGmail()
    return fake, Gmail(ME, PASSWORD, "Harshit", smtp=fake.smtp, imap=fake.imap)


def send(mail, **more):
    return mail.send(**{"to": HER, "subject": "S", "text": "Hi", "key": "k1", "reply_to": mail.address_for("payrail-ab12"), **more})


def test_each_conversation_gets_its_own_plus_address(g):
    assert g[1].address_for("payrail-ab12") == "harshit+payrail-ab12@gmail.example"


def test_sends_from_your_address(g):
    fake, mail = g
    send(mail, in_reply_to="<a@b>")
    (m,) = fake.sent()
    assert (m["From"], m["To"], m["Reply-To"], m["In-Reply-To"], m.get_content().strip()) == (f"Harshit <{ME}>", HER, "harshit+payrail-ab12@gmail.example", "<a@b>", "Hi")


def test_the_same_key_never_sends_twice(g):
    fake, mail = g
    fake.smtp_faults = ["late"]
    with pytest.raises(MailError) as e:
        send(mail)
    assert e.value.transient
    assert send(mail) == send(mail) and len(fake.sent()) == 1


def test_an_invite_is_shown_as_an_invite_and_attached(g):
    fake, mail = g
    send(mail, invite="BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n")
    parts = [p for p in fake.sent()[0].walk() if p.get_content_type() == "text/calendar"]
    assert [p.get_param("method") for p in parts] == ["REQUEST", "REQUEST"] and parts[1].get_filename() == "invite.ics"


def test_reads_only_new_replies_to_this_conversation(g):
    fake, mail = g
    here = mail.address_for("payrail-ab12")
    send(mail)
    old = fake.reply(here, "Old")
    fake.reply(mail.address_for("other-cd34"), "Not this one")
    fake.reply(ME, "Private mail")
    new = fake.reply(here, "Thursday?\n\nOn Mon, 21 Dec 2026 at 11:00, Harshit <n@x.y> wrote:\n> Hi")
    (m,) = mail.received(here, skip={str(old)})
    assert (m["id"], m["from"], m["text"], m["zone"], m["messageId"], m["at"]) == (str(new), HER, "Thursday?", "+05:30", "<r1@mail>", "2026-12-21T05:30:00Z")
    assert fake.fetched == [new]  # your other mail is never opened


def test_finds_a_reply_in_spam(g):
    fake, mail = g
    here = mail.address_for("payrail-ab12")
    late = fake.reply(here, "Second", folder="spam", Date="Tue, 22 Dec 2026 11:00:00 +0530")
    first = fake.reply(here, "First")
    fake.reply(ME, "Real spam", folder="spam")
    assert [m["id"] for m in mail.received(here, set(), HER)] == [str(first), str(late)]
    assert set(fake.fetched) == {first, late}
    assert mail.received(here, {str(first), str(late)}, HER) == []


@pytest.mark.parametrize("header", ["In_Reply_To", "References"])
@pytest.mark.parametrize("folder", ["all", "spam"])
def test_finds_a_reply_sent_to_the_plain_address(g, folder, header):
    fake, mail = g
    here = mail.address_for("payrail-ab12")
    send(mail)
    send(mail, key="k2", reply_to=mail.address_for("other-cd34"))  # the same test inbox gets every conversation
    mine, others = (m["Message-ID"] for m in fake.sent())
    got = fake.reply(ME, "Yes, Thursday", folder=folder, **{header: f"<x@y> {mine}"})
    fake.reply(ME, "About the other one", In_Reply_To=others)
    fake.reply(ME, "A new email, not an answer")
    fake.reply(ME, "Someone elsewhere", sender="x@stranger.io", In_Reply_To=mine)
    fake.fetched.clear()  # sending looks for an earlier copy
    assert [m["id"] for m in mail.received(here, set(), HER)] == [str(got)] and fake.fetched == [got]
    assert mail.received(here, {str(got)}, HER) == [] and mail.received(here, set()) == []


def test_our_own_emails_are_never_taken_for_replies(g):
    fake, mail = g
    here = mail.address_for("payrail-ab12")
    send(mail, to=ME)
    send(mail, to=ME, key="k2", in_reply_to=fake.sent()[0]["Message-ID"])
    assert mail.received(here, set(), ME) == []


def test_automatic_forged_and_calendar_answers(g):
    fake, mail = g
    here = mail.address_for("payrail-ab12")
    fake.reply(here, "Away", Auto_Submitted="auto-replied")
    fake.reply(here, "Hi", Authentication_Results="mx.google.com; dkim=fail; dmarc=fail (p=NONE) header.from=payrail.io")
    fake.reply(here, "Ok", Subject="Accepted: Intro call")
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Date"] = HER, here, "Declined: Intro call", "Mon, 21 Dec 2026 11:00:00 +0530"
    m.set_content("")
    m.add_alternative("BEGIN:VCALENDAR", subtype="calendar", params={"method": "REPLY"})
    fake.put(m)
    a, b, c, d = mail.received(here, skip=set())
    assert a["auto"] and b["forged"] and not a["forged"] and c["answer"] == "" and d["answer"] == "declined"


def test_a_bounce_is_noticed(g):
    fake, mail = g
    sent = send(mail)
    assert mail.status(sent) == ""
    fake.reply(ME, f"Address not found\n\nX-Lead-Desk-Key: {sent}", sender="mailer-daemon@googlemail.com")
    assert mail.status(sent) == "bounced" and mail.status("someone-elses") == ""


@pytest.mark.parametrize("fault,transient,says", [
    (smtplib.SMTPServerDisconnected("x"), True, "didn't answer"), (TimeoutError(), True, "didn't answer"), (smtplib.SMTPDataError(421, b"4.7.0 Try again later"), True, "421"),
    (smtplib.SMTPDataError(550, b"5.4.5 Daily user sending limit exceeded"), False, "sending limit"), (smtplib.SMTPRecipientsRefused({HER: (550, b"no such user")}), False, "address")])
def test_sending_faults(g, fault, transient, says):
    fake, mail = g
    fake.smtp_faults = [fault]
    with pytest.raises(MailError, match=says) as e:
        send(mail)
    assert e.value.transient is transient and not e.value.setup


def test_a_wrong_password_explains_app_passwords():
    fake = FakeGmail()
    mail = Gmail(ME, "my real password", "Harshit", smtp=fake.smtp, imap=fake.imap)
    for act in (lambda: send(mail), lambda: mail.received("x", set())):
        with pytest.raises(MailError, match="app password") as e:
            act()
        assert e.value.setup and "my real password" not in str(e.value)


def test_a_whole_conversation_over_gmail():
    """The agent doesn't know or care which service it's on."""
    from leaddesk.agent.outreach import Desk
    from fakes import ScriptedModel
    from test_outreach import BOOK, World

    w, fake = World(), FakeGmail()
    w.deps.mail = Gmail(ME, PASSWORD, "Harshit", smtp=fake.smtp, imap=fake.imap)
    w.desk = Desk(w.deps)
    w.started()
    fake.reply(w.rec["replyTo"], "Does Thursday at 3 work?")
    w.deps.model = ScriptedModel(BOOK)
    assert w.desk.check() == {"checked": 1, "changed": 1, "errors": []} and w.rec["status"] == "booked"
    assert [m["To"] for m in fake.sent()] == [HER, HER] and w.desk.check()["changed"] == 0


def test_the_agent_answers_a_reply_from_spam_to_the_plain_address():
    from leaddesk.agent.outreach import Desk
    from fakes import ScriptedModel
    from test_outreach import BOOK, World

    w, fake = World(), FakeGmail()
    w.deps.mail = Gmail(ME, PASSWORD, "Harshit", smtp=fake.smtp, imap=fake.imap)
    w.desk = Desk(w.deps)
    w.started()
    fake.reply(ME, "Does Thursday at 3 work?", folder="spam", In_Reply_To=fake.sent()[0]["Message-ID"])
    w.deps.model = ScriptedModel(BOOK)
    assert w.desk.check() == {"checked": 1, "changed": 1, "errors": []} and w.rec["status"] == "booked"
    assert w.desk.check()["changed"] == 0


def test_gmail_is_used_when_it_is_set_up(monkeypatch):
    from leaddesk.api import make_mail
    from leaddesk.config import Settings

    monkeypatch.setenv("GMAIL_ADDRESS", ME)
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcd efgh ijkl mnop")  # as Google shows it
    monkeypatch.setenv("GROQ_LLM_KEY", "k")
    monkeypatch.setenv("OUTREACH_TEST_INBOX", ME)
    s = Settings.from_env()
    assert s.gmail_password == PASSWORD and s.missing_for_sending() == [] and isinstance(make_mail(s), Gmail)
    monkeypatch.delenv("GMAIL_APP_PASSWORD")
    assert not isinstance(make_mail(Settings.from_env()), Gmail)
