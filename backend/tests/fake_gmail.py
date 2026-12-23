"""A pretend Gmail account, reached the way smtplib and imaplib reach the real one."""
import email
import email.policy
import imaplib
import re
import smtplib
from email.message import EmailMessage

ME = "harshit@gmail.example"
PASSWORD = "abcdefghijklmnop"


class FakeGmail:
    def __init__(self):
        self.box: list[tuple[int, bytes, str]] = []  # (Gmail's message ID, raw message, folder)
        self.smtp_faults: list = []  # an exception, or "late": it went out, but the answer never came
        self.fetched: list[int] = []
        self.drop = 0  # how many times the connection breaks while listening
        self.logins = 0

    def put(self, msg: EmailMessage, folder="all") -> int:
        self.box.append((1000 + len(self.box), msg.as_bytes(), folder))
        return self.box[-1][0]

    def sent(self) -> list[EmailMessage]:
        every = [email.message_from_bytes(raw, policy=email.policy.default) for _, raw, _ in self.box]
        return [m for m in every if m["X-Lead-Desk-Key"]]

    def reply(self, to: str, text: str, sender="meera@payrail.io", folder="all", **headers) -> int:
        m = EmailMessage()
        m["From"], m["To"], m["Subject"], m["Message-ID"] = f"Meera <{sender}>", to, headers.pop("Subject", "Re: S"), "<r1@mail>"
        m["Date"] = headers.pop("Date", "Mon, 21 Dec 2026 11:00:00 +0530")
        for k, v in headers.items():
            m[k.replace("_", "-")] = v
        m.set_content(text)
        return self.put(m, folder)

    def smtp(self):
        return _Smtp(self)

    def imap(self):
        return _Imap(self)


class _Smtp:
    def __init__(self, g):
        self.g = g

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def login(self, user, password):
        if (user, password) != (ME, PASSWORD):
            raise smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted")

    def send_message(self, msg):
        fault = self.g.smtp_faults.pop(0) if self.g.smtp_faults else None
        if isinstance(fault, Exception):
            raise fault
        self.g.put(msg)
        if fault == "late":
            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")


class _Imap:
    """Only what the app uses: LIST, SELECT, UID SEARCH and UID FETCH, answering in Gmail's format."""

    def __init__(self, g):
        self.g, self.folder = g, ""

    def login(self, user, password):
        if (user, password) != (ME, PASSWORD):
            raise imaplib.IMAP4.error(b"[AUTHENTICATIONFAILED] Invalid credentials (Failure)")
        self.g.logins += 1

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\All \\HasNoChildren) "/" "[Gmail]/Alle Nachrichten"', b'(\\Sent \\HasNoChildren) "/" "[Gmail]/Gesendet"', b'(\\HasNoChildren \\Junk) "/" "[Gmail]/Spam"']

    def select(self, name, readonly=False):
        assert readonly, "the app must never mark your mail as read"
        self.folder = {'"[Gmail]/Alle Nachrichten"': "all", '"[Gmail]/Spam"': "spam"}[name]
        self.seen = len(self.g.box)
        return "OK", [b"1"]

    def response(self, code):
        assert code == "UIDNEXT"
        return code, [str(self.seen + 1).encode()]

    def noop(self):
        if self.g.drop:
            self.g.drop -= 1
            raise imaplib.IMAP4.abort("connection closed")
        self.seen = len(self.g.box)  # like Gmail, new mail only shows up after this
        return "OK", [b"done"]

    def uid(self, command, *args):
        assert self.folder
        if command == "SEARCH" and str(args[1]).startswith("UID "):
            start = int(args[1][4:-2])
            hits = list(range(start, self.seen + 1)) or [self.seen] * bool(self.seen)
            return "OK", [" ".join(map(str, hits)).encode()]
        if command == "FETCH" and "HEADER.FIELDS" in args[1]:
            out = []
            fields = re.search(r"FIELDS \((.+?)\)", args[1]).group(1)
            for n in args[0].split(","):
                m = email.message_from_bytes(self.g.box[int(n) - 1][1])
                lines = "".join(f"{f}: {m[f]}\r\n" for f in fields.split() if m[f])
                out += [(f"{n} (UID {n} BODY[HEADER.FIELDS ({fields})] {{9}}".encode(), f"{lines}\r\n".encode()), b")"]
            return "OK", out
        if command == "SEARCH":
            wanted = re.search(r'(TO|FROM) "([^"]+)"', " ".join(a for a in args if a)).groups()
            hits = [str(i + 1) for i, (_, raw, folder) in enumerate(self.g.box) if folder == self.folder and wanted[1] in str(email.message_from_bytes(raw)[wanted[0].title()] or "")]
            return "OK", [" ".join(hits).encode()]
        assert command == "FETCH"
        out = []
        for n in args[0].split(","):
            gid, raw, _ = self.g.box[int(n) - 1]
            if "BODY.PEEK[]" in args[1]:
                self.g.fetched.append(gid)
                out += [(f"{n} (X-GM-MSGID {gid} UID {n} BODY[] {{{len(raw)}}}".encode(), raw), b")"]
            else:
                out.append(f"{n} (X-GM-MSGID {gid} UID {n})".encode())
        return "OK", out

    def logout(self):
        pass
