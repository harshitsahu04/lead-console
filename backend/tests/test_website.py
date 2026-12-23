"""Finding a company's own website: from Tavily's results, or by trying the obvious addresses."""
import httpx
import pytest

from leaddesk.pipeline.clients import Tavily, TavilyError
from leaddesk.scraper.website import find_website

NEWS = {"name": "Goodfire", "key": "goodfire", "sector": "AI software", "title": "Goodfire raises $50M Series A to make neural networks interpretable", "summary": ""}


class Sites:
    """Stands in for the scraper: {address: (text, address it ends at)}."""

    def __init__(self, **pages):
        self.pages, self.asked = {k.replace("_", "."): v for k, v in pages.items()}, []

    def scrape(self, url):
        host = url.removeprefix("https://")
        self.asked.append(host)
        text, end = self.pages.get(host, ("", host))
        return {"url": f"https://{end}/", "status": 200 if text else 404, "title": "", "description": "", "markdown": text, "links": [], "error": "" if text else "answered 404"}


def test_tavilys_first_result_on_the_companys_own_site_wins():
    sites = Sites(goodfire_ai=("Goodfire", "goodfire.ai"))
    domain, home = find_website(NEWS, sites, lambda q: [{"url": "https://techcrunch.com/goodfire"}, {"url": "https://www.goodfire.ai/blog"}])
    assert domain == "goodfire.ai" and home["markdown"] == "Goodfire" and sites.asked == ["goodfire.ai"]


def test_without_search_it_tries_the_obvious_addresses():
    domain, _ = find_website(NEWS, Sites(goodfire_ai=("Goodfire studies neural networks", "goodfire.ai")), None)
    assert domain == "goodfire.ai"


def test_a_namesake_in_another_business_is_not_picked():
    sites = Sites(goodfire_com=("Goodfire pizza ovens for your garden", "goodfire.com"), goodfire_ai=("Goodfire: understand neural networks", "goodfire.ai"))
    assert find_website(NEWS, sites, None)[0] == "goodfire.ai"
    del sites.pages["goodfire.ai"]
    assert find_website(NEWS, sites, None) == (None, None)


NORTHWOOD = {"name": "Northwood", "key": "northwood", "sector": "B2B software", "title": "Northwood closes $375M Series C raise for space network ambitions",
             "summary": "The antenna maker, which also counts In-Q-Tel as an investor, plans to support its team and development over the next three years."}
TILLS = "Northwood Software. Stock control for retail. We also support your team, with years of development, which counts."
SPACE = "Northwood is building a ground network for space missions"


def test_a_search_result_that_only_starts_with_the_name_must_fit_the_story():
    sites = Sites(northwoodsoftware_com=(TILLS, "northwoodsoftware.com"), northwoodspace_io=(SPACE, "northwoodspace.io"))
    results = [{"url": "https://northwoodsoftware.com/products"}, {"url": "https://northwoodsoftware.com"}, {"url": "https://www.northwoodspace.io/"}]
    domain, home = find_website(NORTHWOOD, sites, lambda q: results)
    assert domain == "northwoodspace.io" and home["via"] == "search"
    assert sites.asked == ["northwoodsoftware.com", "northwoodspace.io"]  # each site is read once
    assert find_website(NORTHWOOD, sites, lambda q: results[:2]) == (None, None)


def test_everyday_words_in_the_storys_summary_do_not_confirm_a_guess():
    assert find_website(NORTHWOOD, Sites(northwood_com=(TILLS, "northwood.com")), None) == (None, None)


def test_a_story_whose_headline_says_little_is_matched_on_its_summary():
    news = {**NORTHWOOD, "title": "Northwood raises $375M Series C", "summary": "It builds antennas."}
    assert find_website(news, Sites(northwoodspace_io=("Northwood antennas", "northwoodspace.io")), lambda q: [{"url": "https://northwoodspace.io"}])[0] == "northwoodspace.io"


def test_a_page_that_never_names_the_company_is_not_picked():
    assert find_website(NEWS, Sites(goodfire_com=("This neural networks domain is for sale", "goodfire.com")), None) == (None, None)


def test_the_address_it_redirects_to_is_the_one_kept():
    news = {**NEWS, "name": "White Circle", "key": "whitecircle", "title": "White Circle raises $30M for AI safety models"}
    assert find_website(news, Sites(whitecircle_ai=("White Circle keeps AI models safe", "whitecircle.com")), None)[0] == "whitecircle.com"


def test_guesses_are_tried_when_search_finds_nothing_useful():
    domain, _ = find_website(NEWS, Sites(goodfire_ai=("Goodfire neural networks", "goodfire.ai")), lambda q: [{"url": "https://techcrunch.com/x"}])
    assert domain == "goodfire.ai"


def test_guesses_are_tried_when_the_search_result_cannot_be_read():
    news = {**NEWS, "title": "Goodfire raises $50M for neural networks"}
    sites = Sites(goodfire_com=("Goodfire neural networks", "goodfire.com"))
    assert find_website(news, sites, lambda q: [{"url": "https://goodfire.ai"}])[0] == "goodfire.com"


def test_names_that_are_already_an_address_are_tried_as_they_are():
    news = {**NEWS, "name": "Ripik.ai", "key": "ripikai", "title": "Ripik.ai raises Rs 250 Cr for industrial vision"}
    sites = Sites(ripik_ai=("Ripik.ai industrial vision", "ripik.ai"))
    assert find_website(news, sites, None)[0] == "ripik.ai" and sites.asked[0] == "ripik.ai"


def test_tavily_web_search():
    seen = []

    def h(req):
        import json
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"results": [{"url": "https://a.io", "title": "A"}]})

    t = Tavily("k", httpx.Client(transport=httpx.MockTransport(h)))
    assert t.search('"A" official website') == [{"url": "https://a.io", "title": "A"}]
    assert seen[0]["topic"] == "general" and seen[0]["max_results"] == 5
    t = Tavily("k", httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(432))))
    with pytest.raises(TavilyError):
        t.search("a")


def test_guesses_are_fetched_side_by_side():
    """Each guess waits here for the others, so one at a time would never finish."""
    import threading

    together = threading.Barrier(7, timeout=3)

    class Waiting(Sites):
        def scrape(self, url):
            together.wait()
            return super().scrape(url)

    assert find_website(NEWS, Waiting(goodfire_ai=("Goodfire neural networks", "goodfire.ai")), None)[0] == "goodfire.ai"
