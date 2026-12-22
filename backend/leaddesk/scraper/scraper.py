"""Our own web scraper: fetches a page politely and turns its HTML into readable text and links.

Polite: it says who it is, obeys robots.txt and Crawl-delay, and tries a slow or busy site only once more.
Safe: addresses come from the open web, so it only talks to public ones, at every redirect.
It doesn't run JavaScript; a page that is empty without it says so.
"""
import ipaddress
import re
import socket
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

MAX_BYTES = 3_000_000
MAX_REDIRECTS = 5
TIMEOUT = httpx.Timeout(12, connect=5)  # dead addresses are common when guessing, so give up on them fast
MAX_WAIT = 20  # seconds, however long a site asks for

SKIP = {"script", "style", "svg", "template", "noscript", "iframe"}
INLINE = {"a", "abbr", "b", "bdi", "bdo", "cite", "code", "em", "font", "i", "img", "ins", "del", "kbd", "mark", "q", "s", "small", "span",
          "strong", "sub", "sup", "time", "u", "var", "wbr"}


def web_link(base: str, href: str) -> str:
    """The absolute address of a link, or '' when it isn't a web page."""
    try:
        url = urljoin(base, href.strip())
        return url if urlsplit(url).scheme in ("http", "https") else ""
    except ValueError:
        return ""


class _Reader(HTMLParser):
    def __init__(self, url: str):
        super().__init__(convert_charrefs=True)
        self.url, self.lines, self.links = url, [], []
        self.title, self.meta = "", {}
        self.line, self.prefix = "", ""
        self.skipping, self.depth, self.in_title = "", 0, False

    def end_line(self):
        text = re.sub(r"\s+", " ", self.line).strip()
        if text:
            self.lines.append(self.prefix + text)
            self.prefix = ""
        self.line = ""

    def handle_starttag(self, tag, attrs):
        if self.skipping:
            self.depth += tag == self.skipping
            return
        if tag in SKIP:
            self.skipping, self.depth = tag, 1
            return
        a = dict(attrs)
        if tag == "title":
            self.in_title = True
        elif tag == "meta":
            self.meta.setdefault((a.get("name") or a.get("property") or "").lower(), a.get("content") or "")
        elif tag == "a" and (link := web_link(self.url, a["href"]) if a.get("href") else ""):
            self.links.append(link)
        if tag not in INLINE:
            self.end_line()
            self.prefix = "- " if tag == "li" else "#" * int(tag[1]) + " " if re.fullmatch(r"h[1-6]", tag) else self.prefix if self.prefix == "- " else ""

    def handle_endtag(self, tag):
        if self.skipping:
            self.depth -= tag == self.skipping
            if not self.depth:
                self.skipping = ""
            return
        if tag == "title":
            self.in_title = False
        if tag not in INLINE:
            self.end_line()
            self.prefix = ""

    def handle_startendtag(self, tag, attrs):
        if tag not in SKIP:  # <svg/> opens nothing
            self.handle_starttag(tag, attrs)

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif not self.skipping:
            self.line += data


def parse_html(html: str, url: str) -> dict:
    """The page as text (one block a line, # for headings, - for list items), with its title, description and links."""
    r = _Reader(url)
    r.feed(html)
    r.close()
    r.end_line()
    tidy = lambda s: re.sub(r"\s+", " ", s).strip()  # noqa: E731
    return {"title": tidy(r.title), "description": tidy(r.meta.get("description") or r.meta.get("og:description") or ""),
            "markdown": "\n".join(r.lines), "links": list(dict.fromkeys(r.links))}


class Unreadable(Exception):
    def __init__(self, why: str, status: int = 502):
        super().__init__(why)
        self.status = status


def outcome(page: dict) -> str:
    """What came of reading a page, for the run's stats."""
    why = page["error"]
    if not why:
        return "ok"
    if page["status"] in (404, 410):
        return "notFound"
    if page["status"] in (401, 403, 429) or "robots.txt" in why:
        return "blocked"
    return "noAnswer" if why.startswith("didn't answer") else "noText" if why.startswith("no readable text") else "other"


def resolve_host(host: str) -> list[str]:
    try:
        return [str(info[4][0]) for info in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)]
    except (OSError, UnicodeError):
        return []


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    return (getattr(ip, "ipv4_mapped", None) or ip).is_global


class Scraper:
    def __init__(self, client: httpx.Client, user_agent: str, sleep=time.sleep, resolve=None):
        self.client, self.agent, self.sleep = client, user_agent, sleep
        self.resolve = resolve or (lambda host: resolve_host(host))
        self.robots: dict[str, RobotFileParser] = {}
        self.visited: set[str] = set()
        self.reads = 0

    def scrape(self, url: str) -> dict:
        """One page. When it can't be read, the text is empty and `error` says why."""
        self.reads += 1
        try:
            final, r, body = self._open(url, obey=True)
            kind = r.headers.get("content-type", "text/html").split(";")[0].strip().lower()
            if r.status_code >= 400:
                raise Unreadable(f"answered {r.status_code}", r.status_code)
            if kind not in ("text/html", "application/xhtml+xml"):
                raise Unreadable(f"not a web page ({kind})")
            page = parse_html(decode(r, body), final)
            return {"url": final, "status": r.status_code, **page, "error": "" if page["markdown"] else "no readable text (the page may need JavaScript)"}
        except Unreadable as e:
            return {"url": url, "status": e.status, "title": "", "description": "", "markdown": "", "links": [], "error": str(e)}

    def _open(self, url: str, obey: bool) -> tuple[str, httpx.Response, bytes]:
        for _ in range(MAX_REDIRECTS + 1):
            self._check_address(url)
            if obey:
                self._check_robots(url)
            r, body = self._get(url)
            if not r.is_redirect:
                return url, r, body
            url = web_link(url, r.headers["location"])
        raise Unreadable("too many redirects")

    def _get(self, url: str) -> tuple[httpx.Response, bytes]:
        for last in (False, True):
            try:
                with self.client.stream("GET", url, headers={"User-Agent": self.agent, "Accept": "text/html,*/*;q=0.5"}, follow_redirects=False, timeout=TIMEOUT) as r:
                    if r.status_code in (429, 503) and not last:
                        wait = r.headers.get("retry-after", "")
                        self.sleep(min(int(wait) if wait.isdigit() else 2, MAX_WAIT))
                        continue
                    body = b""
                    for chunk in r.iter_bytes():
                        body += chunk
                        if len(body) >= MAX_BYTES:
                            break
                    return r, body[:MAX_BYTES]
            except httpx.TimeoutException as e:
                if last or isinstance(e, httpx.ConnectTimeout):
                    raise Unreadable(f"didn't answer ({type(e).__name__})") from e
            except (httpx.HTTPError, httpx.InvalidURL) as e:
                raise Unreadable(f"didn't answer ({type(e).__name__})") from e
        raise AssertionError("unreachable")

    def _check_address(self, url: str) -> None:
        try:
            parts = urlsplit(url)
            addresses = self.resolve(parts.hostname) if parts.scheme in ("http", "https") and parts.hostname else []
            if addresses and all(is_public(a) for a in addresses):
                return
        except ValueError:
            pass
        raise Unreadable("not a public web address")

    def _check_robots(self, url: str) -> None:
        parts = urlsplit(url)
        site = f"{parts.scheme}://{parts.netloc}"
        if site not in self.robots:
            self.robots[site] = self._read_robots(site)
        rules = self.robots[site]
        if not rules.can_fetch(self.agent, url):
            raise Unreadable("robots.txt doesn't allow it")
        delay = rules.crawl_delay(self.agent)
        if delay and site in self.visited:
            self.sleep(min(float(delay), MAX_WAIT))
        self.visited.add(site)

    def _read_robots(self, site: str) -> RobotFileParser:
        """No file means anything goes; a file that can't be read means stay away (RFC 9309)."""
        rules = RobotFileParser()
        _, r, body = self._open(f"{site}/robots.txt", obey=False)
        if r.status_code >= 500:
            rules.disallow_all = True
        else:
            rules.parse(body.decode("utf-8", "replace").splitlines() if r.status_code < 400 else [])
        return rules


def decode(r: httpx.Response, body: bytes) -> str:
    named = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", body[:2048], re.I)
    try:
        return body.decode(r.charset_encoding or (named.group(1).decode() if named else "utf-8"), "replace")
    except LookupError:
        return body.decode("utf-8", "replace")
