"""Our own scraper: HTML to readable text, and fetching politely and safely."""
import httpx
import pytest

from leaddesk.scraper.scraper import Scraper, parse_html

PUBLIC = "93.184.216.34"


def text_of(html: str) -> str:
    return parse_html(html, "https://acme.io/")["markdown"]


# --- reading a page ----------------------------------------------------------------------------------

def test_blocks_become_lines_and_inline_tags_do_not_split_sentences():
    assert text_of("<h1>Acme</h1><p>We are <b>SOC 2</b> <i>certified</i>.</p><ul><li>AWS</li><li>GCP</li></ul>") == "# Acme\nWe are SOC 2 certified.\n- AWS\n- GCP"


def test_line_breaks_and_table_cells_separate_words():
    assert text_of("<p>One<br>Two</p><table><tr><td>Starter</td><td>Enterprise</td></tr></table>") == "One\nTwo\nStarter\nEnterprise"


def test_code_styles_and_icons_are_left_out():
    assert text_of("<style>p{color:red}</style><script>var x='<p>no</p>'</script><svg><title>icon</title></svg><template><p>no</p></template><p>Yes</p>") == "Yes"


def test_entities_and_odd_spaces_are_cleaned():
    assert text_of("<p>Bed&nbsp;&amp;   breakfast\n for  teams</p>") == "Bed & breakfast for teams"


def test_unclosed_tags_still_give_text():
    assert text_of("<div><p>First<p>Second<div>Third") == "First\nSecond\nThird"


def test_title_and_description():
    page = parse_html("<title> Acme | Payroll </title><meta name=description content='Payroll for teams.'><p>x</p>", "https://acme.io/")
    assert (page["title"], page["description"]) == ("Acme | Payroll", "Payroll for teams.")
    page = parse_html("<meta property='og:description' content='From Open Graph'>", "https://acme.io/")
    assert page["description"] == "From Open Graph"


def test_links_are_absolute_unique_and_web_only():
    page = parse_html("<a href='/security'>S</a><a href='careers#open'>C</a><a href='/security'>S</a><a href='mailto:a@acme.io'>M</a><a href='javascript:x()'>J</a><a>none</a>", "https://acme.io/about/")
    assert page["links"] == ["https://acme.io/security", "https://acme.io/about/careers#open"]


def test_a_broken_link_does_not_lose_the_page():
    page = parse_html("<a href='http://[bad'>x</a><p>Fine</p>", "https://acme.io/")
    assert page["links"] == [] and "Fine" in page["markdown"]


# --- fetching ----------------------------------------------------------------------------------------

class Web:
    """A small pretend internet. `pages[url]` is a Response, or a list of answers used in turn."""

    def __init__(self, **hosts):
        self.pages, self.asked, self.waits, self.hosts, self.agents = {}, [], [], hosts, set()

    def handle(self, req):
        url = str(req.url)
        self.asked.append(url)
        self.agents.add(req.headers["user-agent"])
        answer = self.pages.get(url, httpx.Response(404))
        if isinstance(answer, list):
            answer = answer.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def scraper(self):
        return Scraper(httpx.Client(transport=httpx.MockTransport(self.handle)), "LeadDesk/1.0", sleep=self.waits.append,
                       resolve=lambda host: [self.hosts.get(host.replace(".", "_"), PUBLIC)])


def html(body, status=200, **headers):
    return httpx.Response(status, html=body, headers=headers)


def test_reads_a_page_and_says_who_is_asking():
    w = Web()
    w.pages["https://acme.io/"] = html("<title>Acme</title><p>Hello</p>")
    page = w.scraper().scrape("https://acme.io/")
    assert (page["url"], page["status"], page["title"], page["markdown"], page["error"]) == ("https://acme.io/", 200, "Acme", "Hello", "")
    assert w.agents == {"LeadDesk/1.0"}


def test_follows_redirects_and_reports_where_it_ended():
    w = Web()
    w.pages["https://acme.ai/"] = httpx.Response(301, headers={"location": "https://www.acme.com/home"})
    w.pages["https://www.acme.com/home"] = html("<p>Hi</p><a href='/x'>x</a>")
    page = w.scraper().scrape("https://acme.ai/")
    assert page["url"] == "https://www.acme.com/home" and page["links"] == ["https://www.acme.com/x"]


def test_endless_redirects_stop():
    w = Web()
    w.pages["https://acme.io/"] = httpx.Response(302, headers={"location": "https://acme.io/"})
    assert w.scraper().scrape("https://acme.io/")["error"] == "too many redirects"


def test_robots_txt_is_obeyed():
    w = Web()
    w.pages["https://acme.io/robots.txt"] = httpx.Response(200, text="User-agent: *\nDisallow: /careers")
    w.pages["https://acme.io/"] = html("<p>Home</p>")
    w.pages["https://acme.io/careers"] = html("<p>Jobs</p>")
    s = w.scraper()
    assert s.scrape("https://acme.io/")["markdown"] == "Home"
    page = s.scrape("https://acme.io/careers")
    assert page["error"] == "robots.txt doesn't allow it" and page["markdown"] == "" and "https://acme.io/careers" not in w.asked
    assert w.asked.count("https://acme.io/robots.txt") == 1  # read once per site


def test_a_site_whose_robots_txt_is_down_is_left_alone():
    w = Web()
    w.pages["https://acme.io/robots.txt"] = httpx.Response(500)
    w.pages["https://acme.io/"] = html("<p>Home</p>")
    assert w.scraper().scrape("https://acme.io/")["markdown"] == ""


def test_crawl_delay_is_kept_between_pages_of_a_site():
    w = Web()
    w.pages["https://acme.io/robots.txt"] = httpx.Response(200, text="User-agent: *\nCrawl-delay: 3")
    w.pages["https://acme.io/a"] = w.pages["https://acme.io/b"] = html("<p>x</p>")
    s = w.scraper()
    s.scrape("https://acme.io/a")
    assert w.waits == []
    s.scrape("https://acme.io/b")
    assert w.waits == [3]


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://intranet.local/", "file:///etc/passwd", "ftp://acme.io/", "https://"])
def test_private_and_non_web_addresses_are_refused(url):
    w = Web(intranet_local="10.0.0.5")
    s = Scraper(httpx.Client(transport=httpx.MockTransport(w.handle)), "x", resolve=lambda h: ["127.0.0.1" if h == "127.0.0.1" else "10.0.0.5"])
    page = s.scrape(url)
    assert page["error"] == "not a public web address" and w.asked == []


def test_a_redirect_to_a_private_address_is_refused():
    w = Web(inside_acme_io="169.254.169.254")
    w.pages["https://acme.io/"] = httpx.Response(302, headers={"location": "http://inside.acme.io/keys"})
    page = w.scraper().scrape("https://acme.io/")
    assert page["error"] == "not a public web address" and not any("inside" in u for u in w.asked)


def test_missing_page_keeps_its_status_and_gives_no_text():
    w = Web()
    w.pages["https://acme.io/x"] = html("<p>Not found, sorry</p>", status=404)
    page = w.scraper().scrape("https://acme.io/x")
    assert (page["status"], page["markdown"], page["error"]) == (404, "", "answered 404")


def test_files_that_are_not_pages_are_skipped():
    w = Web()
    w.pages["https://acme.io/a.pdf"] = httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"})
    assert w.scraper().scrape("https://acme.io/a.pdf")["error"] == "not a web page (application/pdf)"


def test_a_timeout_is_tried_once_more():
    w = Web()
    w.pages["https://acme.io/"] = [httpx.ReadTimeout("slow"), html("<p>Back</p>")]
    assert w.scraper().scrape("https://acme.io/")["markdown"] == "Back"
    w.pages["https://acme.io/b"] = [httpx.ReadTimeout("slow"), httpx.ReadTimeout("slow")]
    page = w.scraper().scrape("https://acme.io/b")
    assert page["error"] == "didn't answer (ReadTimeout)" and page["status"] == 502


def test_a_busy_site_is_tried_once_more_after_the_wait_it_asks_for():
    w = Web()
    w.pages["https://acme.io/"] = [httpx.Response(429, headers={"retry-after": "4"}), html("<p>Ok</p>")]
    assert w.scraper().scrape("https://acme.io/")["markdown"] == "Ok" and w.waits == [4]


def test_very_large_pages_are_cut_off():
    w = Web()
    w.pages["https://acme.io/"] = html("<p>Start</p>" + "<p>filler words here</p>" * 200_000)
    page = w.scraper().scrape("https://acme.io/")
    assert page["markdown"].startswith("Start") and len(page["markdown"]) < 3_000_000


def test_pages_built_by_javascript_say_so():
    w = Web()
    w.pages["https://acme.io/"] = html("<title>Acme</title><div id=root></div><script src=app.js></script>")
    assert w.scraper().scrape("https://acme.io/")["error"] == "no readable text (the page may need JavaScript)"


def test_other_text_encodings():
    w = Web()
    w.pages["https://acme.io/"] = httpx.Response(200, content="<p>Café für Teams</p>".encode("latin-1"), headers={"content-type": "text/html; charset=iso-8859-1"})
    assert w.scraper().scrape("https://acme.io/")["markdown"] == "Café für Teams"


def test_a_site_that_never_connects_is_given_up_on_at_once():
    w = Web()
    w.pages["https://acme.io/robots.txt"] = [httpx.ConnectTimeout("no answer")]
    page = w.scraper().scrape("https://acme.io/")
    assert page["error"] == "didn't answer (ConnectTimeout)" and w.asked == ["https://acme.io/robots.txt"]


def test_connecting_is_given_less_time_than_reading():
    seen = []
    client = httpx.Client(transport=httpx.MockTransport(lambda req: seen.append(req.extensions["timeout"]) or httpx.Response(404)))
    Scraper(client, "x", resolve=lambda h: [PUBLIC]).scrape("https://acme.io/")
    assert seen[0]["connect"] == 5 and seen[0]["read"] == 12
