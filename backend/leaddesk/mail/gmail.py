"""Your own Gmail, with an app password: sends over SMTP and reads replies over IMAP.

Same methods as mail.Resend, so nothing else changes. It needs no domain and no Google Cloud project, and can email
anyone. Each conversation gets a plus address (you+payrail-1a2b@gmail.com), which Gmail delivers to you. Only mail to
those addresses is opened, and nothing is marked as read.
"""
import email
import email.policy
import imaplib
import re
import smtplib
from collections.abc import Callable, Iterator, Set
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, getaddresses, make_msgid, parsedate_to_datetime

from .mail import MailError, from_html, new_text, utc

KEY = "X-Lead-Desk-Key"  # marks our emails, so one is never sent twice and a bounce can be matched to it
LOOK_BACK = timedelta(days=30)
WRONG_PASSWORD = ("Gmail refused the sign-in. GMAIL_APP_PASSWORD must be a 16-letter app password from myaccount.google.com/apppasswords, "
                  "not your normal password, and GMAIL_ADDRESS the account it belongs to")


class Gmail:
    def __init__(self, address: str, password: str, name: str, smtp: Callable | None = None, imap: Callable | None = None):
        self.address, self.password, self.name = address.lower(), password, name
        self.smtp = smtp or (lambda: smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20))
        self.imap = imap or (lambda: imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=20))

    def address_for(self, conversation: str) -> str:
        user, _, domain = self.address.partition("@")
        return f"{user}+{conversation}@{domain}"

    def watch(self, url: str) -> None:
        """Gmail can't call us; supabase/reply-check.sql looks every 5 minutes instead."""

    @contextmanager
    def listen(self) -> Iterator[Callable[[], set[str]]]:
        """Keeps the mailbox open. Each call gives the addresses mail was sent to since the one before."""
        with self._mailbox() as box:
            coming = (box.response("UIDNEXT")[1] or [None])[0]
            if not coming:
                raise MailError("Gmail didn't say where new mail starts", transient=True)
            after = int(coming)

            def new() -> set[str]:
                nonlocal after
                box.noop()  # without it, Gmail doesn't mention new mail
                uids = [int(u) for u in (box.uid("SEARCH", None, f"UID {after}:*")[1][0] or b"").split()]
                uids = [u for u in uids if u >= after]  # "n:*" always gives the newest one, even below n
                if not uids:
                    return set()
                parts = box.uid("FETCH", ",".join(map(str, uids)), "(BODY.PEEK[HEADER.FIELDS (TO CC)])")[1]
                after = max(uids) + 1
                heads = [email.message_from_bytes(p[1], policy=email.policy.default) for p in parts if isinstance(p, tuple)]
                return {a.lower() for h in heads for _, a in getaddresses([str(h["To"] or ""), str(h["Cc"] or "")]) if a}

            yield new

    # sending
    def send(self, to: str, subject: str, text: str, key: str, reply_to: str, in_reply_to: str = "", invite: str = "") -> str:
        if self._sent_before(to, key):
            return key
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"], msg["Reply-To"] = formataddr((self.name, self.address)), to, subject, reply_to
        msg["Message-ID"], msg[KEY] = make_msgid(domain=self.address.partition("@")[2]), key
        if in_reply_to:
            msg["In-Reply-To"] = msg["References"] = in_reply_to
        msg.set_content(text)
        if invite:
            msg.add_alternative(invite, subtype="calendar", params={"method": "REQUEST"})  # mail apps show Accept and Decline
            msg.add_attachment(invite, subtype="calendar", params={"method": "REQUEST"}, filename="invite.ics")
        try:
            with self.smtp() as s:
                s.login(self.address, self.password)
                s.send_message(msg)
        except smtplib.SMTPAuthenticationError as e:
            raise MailError(WRONG_PASSWORD, setup=True) from e
        except smtplib.SMTPRecipientsRefused as e:
            raise MailError("Gmail refused the recipient's address") from e
        except smtplib.SMTPResponseException as e:
            why = e.smtp_error.decode("utf-8", "replace") if isinstance(e.smtp_error, bytes) else str(e.smtp_error)
            raise MailError(f"Gmail answered {e.smtp_code}: {why}"[:300], transient=400 <= e.smtp_code < 500) from e
        except (smtplib.SMTPException, OSError) as e:
            raise MailError(f"Gmail didn't answer ({type(e).__name__})", transient=True) from e
        return key

    def _sent_before(self, to: str, key: str) -> bool:
        with self._mailbox() as box:
            return any(m[KEY] == key for _, m in self._messages(box, f'TO "{to}"', set()))

    # reading
    def received(self, address: str, skip: Set[str]) -> list[dict]:
        """Mail to one conversation's address that isn't in `skip`, oldest first."""
        with self._mailbox() as box:
            found = list(self._messages(box, f'TO "{address}"', skip))
        return [read(i, m) for i, m in found if address in {a.lower() for _, a in getaddresses([str(m["To"] or ""), str(m["Cc"] or "")])}]

    def status(self, key: str) -> str:
        """'bounced' when Gmail's bounce notice quotes the email we sent with this key."""
        with self._mailbox() as box:
            notices = self._messages(box, 'FROM "mailer-daemon@googlemail.com"', set())
            return "bounced" if key and any(key in m.as_string() for _, m in notices) else ""

    @contextmanager
    def _mailbox(self) -> Iterator[imaplib.IMAP4]:
        """All Mail, opened read-only. Its name depends on the account's language, so it's found by its flag."""
        box = None
        try:
            box = self.imap()
            try:
                box.login(self.address, self.password)
            except imaplib.IMAP4.abort:
                raise
            except imaplib.IMAP4.error as e:
                raise MailError(WRONG_PASSWORD, setup=True) from e
            folders = [f.decode("utf-8", "replace") for f in box.list()[1] if isinstance(f, bytes)]
            name = next((m.group(1) for f in folders if "\\All" in f and (m := re.search(r'("(?:[^"\\]|\\.)*"|\S+)$', f))), "INBOX")
            box.select(name, readonly=True)
            yield box
        except (imaplib.IMAP4.error, OSError) as e:
            raise MailError(f"Gmail didn't answer ({type(e).__name__})", transient=True) from e
        finally:
            if box:
                try:
                    box.logout()
                except (imaplib.IMAP4.error, OSError):
                    pass

    def _messages(self, box: imaplib.IMAP4, query: str, skip: Set[str]) -> Iterator[tuple[str, EmailMessage]]:
        since = (datetime.now(timezone.utc) - LOOK_BACK).strftime("%d-%b-%Y")
        uids = box.uid("SEARCH", None, f"(SINCE {since} {query})")[1][0].split()
        if not uids:
            return
        listed = box.uid("FETCH", b",".join(uids).decode(), "(X-GM-MSGID)")[1]
        ids = {m.group(2).decode(): m.group(1).decode() for line in listed if isinstance(line, bytes) and (m := re.search(rb"X-GM-MSGID (\d+) UID (\d+)", line))}
        for uid in (u.decode() for u in uids):
            if ids.get(uid, uid) not in skip:
                body = next((part[1] for part in box.uid("FETCH", uid, "(X-GM-MSGID BODY.PEEK[])")[1] if isinstance(part, tuple)), b"")
                yield ids.get(uid, uid), email.message_from_bytes(body, policy=email.policy.default)


def read(message_id: str, m: EmailMessage) -> dict:
    """The same shape mail.read_message gives."""
    try:
        sent = parsedate_to_datetime(str(m["Date"]))
    except (TypeError, ValueError):
        sent = datetime.now(timezone.utc)
    zone = sent.strftime("%z")
    name, address = next(iter(getaddresses([str(m["From"] or "")])), ("", ""))
    plain, page = m.get_body(("plain",)), m.get_body(("html",))
    text = plain.get_content() if plain else from_html(page.get_content()) if page else ""
    answer = re.match(r"(accepted|declined|tentative)", str(m["Subject"] or ""), re.I)
    return {
        "id": message_id, "from": address.lower(), "name": name, "at": utc(sent if sent.tzinfo else sent.replace(tzinfo=timezone.utc)),
        "zone": f"{zone[:3]}:{zone[3:5]}" if zone and zone not in ("+0000", "-0000") else "",
        "messageId": str(m["Message-ID"] or "").strip(),
        "auto": str(m["Auto-Submitted"] or "no").lower() != "no" or "X-Autoreply" in m,
        "forged": bool(re.search(r"\bdmarc=fail\b", str(m["Authentication-Results"] or ""))),
        "answer": answer.group(1).lower() if answer and any(p.get_content_type() == "text/calendar" for p in m.walk()) else "",
        "text": new_text(text)[:6000],
    }
