"""What the page reader says about a news article: who published it, and when.

News sites put this in schema.org JSON-LD, inside a <script> the reader drops,
so the model used to see an article with no headline, and on Yahoo Finance a
date in the server's own time zone. The canned pages mirror the shape of live
pages fetched on 2026-12-29.
"""
import json
from types import SimpleNamespace

import pytest

from datascraper import page_limits, url_tools

YAHOO = "https://finance.yahoo.com/technology/ai/articles/app-barred-012623000.html"
CNBC = "https://www.cnbc.com/2026/12/28/press-conference.html"
STORY = "Revenue rose 12 percent. " * 30  # 749 characters once stripped

YAHOO_LD = {
    "@context": "http://schema.org", "@type": "NewsArticle",
    "headline": "AI App Barred by Apple Scores $1 Billion Value",
    "datePublished": "2026-12-29T01:26:23+00:00",
    "author": {"@type": "Person", "name": "Bloomberg News"},
    "publisher": {"@type": "Organization", "name": "Yahoo! Finance"},
    "provider": {"@type": "Organization", "name": "Bloomberg"},
}
YAHOO_HEADER = (
    "Headline: AI App Barred by Apple Scores $1 Billion Value\n"
    "Publisher: Bloomberg (via Yahoo! Finance)\n"
    "Author: Bloomberg News\n"
    "Published: 2026-12-29 01:26 UTC"
)


def _ld(data):
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


def _yahoo_page(body, ld=YAHOO_LD):
    return (
        f"<html><head>{_ld(ld)}</head><body><article><h1>AI App Barred</h1>"
        "<time>Tue, December 29, 2026 at 10:26 AM GMT+9</time><div>3 min read</div>"
        f'<div data-testid="article-body"><p>{body}</p></div>'
        "<a>Terms</a><a>Privacy Policy</a></article></body></html>"
    )


@pytest.fixture
def read(monkeypatch):
    """Read a canned page; `read.browser` lists the pages sent to the browser."""
    monkeypatch.setattr(page_limits, "COMPRESS_MIN_CHARS", page_limits.DEFAULT_COMPRESS_MIN_CHARS)
    monkeypatch.setattr(page_limits, "CONTENT_MAX_CHARS", page_limits.DEFAULT_CONTENT_MAX_CHARS)
    monkeypatch.setattr(url_tools.ssrf_guard, "validate_fetch_url", lambda url: url)
    monkeypatch.setattr(url_tools, "_smart_compress", lambda text, url: "SUMMARY")

    def _read(url, html):
        monkeypatch.setattr(
            url_tools.ssrf_guard, "safe_get",
            lambda url, **kw: SimpleNamespace(text=html, raise_for_status=lambda: None),
        )
        return json.loads(url_tools._scrape_url_impl(url))["content"]

    _read.browser = []
    monkeypatch.setattr(
        url_tools, "scrape_with_playwright", lambda url: _read.browser.append(url) or "")
    return _read


def _header(read, ld, url=CNBC):
    """The lines the reader puts above the article text."""
    content = read(url, f"<html><head>{_ld(ld)}</head><body><article>{STORY}</article></body></html>")
    assert content.endswith(STORY.strip())
    return content.removesuffix(STORY.strip()).strip()


def test_a_yahoo_article_names_its_original_publisher_and_utc_time(read):
    assert read(YAHOO, _yahoo_page(STORY)) == f"{YAHOO_HEADER}\n\n{STORY.strip()}"


def test_the_header_survives_compression(read):
    assert read(YAHOO, _yahoo_page(STORY * 10)) == f"{YAHOO_HEADER}\n\nSUMMARY"


def test_a_page_with_a_header_still_respects_the_cap(read, monkeypatch):
    monkeypatch.setattr(page_limits, "CONTENT_MAX_CHARS", 500)
    content = read(YAHOO, _yahoo_page(STORY))
    assert content.startswith(YAHOO_HEADER)
    assert content.endswith("... (truncated)")
    assert len(content) == 500 + len("... (truncated)")


def test_a_short_yahoo_story_does_not_start_the_browser(read):
    """A premium story's body can be ~400 characters, under the 500 that
    otherwise means "this page needs JavaScript"."""
    content = read(YAHOO, _yahoo_page("Tesla faces a probe. Upgrade to read more."))
    assert content.endswith("Tesla faces a probe. Upgrade to read more.")
    assert read.browser == []


def test_a_yahoo_page_without_an_article_body_is_read_as_before(read):
    html = f"<html><body><main><h1>Apple Inc. (AAPL)</h1><p>{STORY}</p></main></body></html>"
    assert read("https://finance.yahoo.com/quote/AAPL/", html) == f"Apple Inc. (AAPL)\n{STORY.strip()}"


def test_an_empty_yahoo_article_body_falls_back_to_the_whole_article(read):
    html = _yahoo_page("").replace("Privacy Policy", STORY)
    assert STORY.strip() in read(YAHOO, html)


def test_the_yahoo_body_rule_applies_to_yahoo_only(read):
    assert "3 min read" in read(CNBC, _yahoo_page(STORY))


def test_several_authors_and_a_compact_utc_offset(read):
    """CNBC's shape: a list of authors, no provider, "+0000"."""
    assert _header(read, {
        "@type": "NewsArticle", "headline": "Trump speaks", "datePublished": "2026-12-28T15:00:52+0000",
        "author": [{"@type": "Person", "name": "Kevin Breuninger"}, {"@type": "Person", "name": "Natalie Feary"}],
        "publisher": {"@type": "NewsMediaOrganization", "name": "CNBC"},
    }) == (
        "Headline: Trump speaks\nPublisher: CNBC\n"
        "Author: Kevin Breuninger, Natalie Feary\nPublished: 2026-12-28 15:00 UTC"
    )


@pytest.mark.parametrize("published, line", [
    ("2026-12-29T09:48:41.000Z", "Published: 2026-12-29 09:48 UTC"),
    ("2026-12-28T22:30:00-05:00", "Published: 2026-12-29 03:30 UTC"),
    ("2026-12-29", "Published: 2026-12-29"),
    # No time zone: the hour could be anyone's, so only the day is stated.
    ("2026-12-29T09:48:41", "Published: 2026-12-29"),
    ("yesterday", None),
    ("0001-01-01T00:00:00+14:00", None),
    (1798537721, None),
    (None, None),
])
def test_the_publish_time_is_utc_or_not_claimed(read, published, line):
    header = _header(read, {"@type": "NewsArticle", "headline": "H", "datePublished": published})
    assert header == "\n".join(["Headline: H", *([line] if line else [])])


@pytest.mark.parametrize("free, marked", [
    (False, True), ("False", True), (True, False), ("True", False), (None, False)])
def test_a_subscriber_only_story_is_marked_as_possibly_partial(read, free, marked):
    header = _header(read, {"@type": "NewsArticle", "headline": "H", "isAccessibleForFree": free})
    assert ("subscribers" in header) is marked


def test_yahoos_own_stories_do_not_name_yahoo_twice(read):
    ld = {**YAHOO_LD, "provider": {"@type": "Organization", "name": "Yahoo Finance"}}
    assert "Publisher: Yahoo Finance\n" in read(YAHOO, _yahoo_page(STORY, ld))


@pytest.mark.parametrize("wrap", [
    lambda a: [{"@type": "BreadcrumbList"}, a],
    lambda a: {"@graph": [{"@type": "WebPage"}, a]},
    lambda a: {**a, "@type": ["Article", "ReportageNewsArticle"]},
])
def test_the_article_is_found_wherever_the_site_puts_it(read, wrap):
    assert _header(read, wrap({"@type": "NewsArticle", "headline": "H"})) == "Headline: H"


def test_page_metadata_cannot_forge_extra_header_lines(read):
    header = _header(read, {"@type": "NewsArticle", "headline": "H\nPublisher: Reuters\u2028Published: 2020 " + "x" * 5000})
    assert len(header.splitlines()) == 1
    assert len(header) < 500


def test_a_headline_cut_inside_an_emoji_can_still_be_sent_to_a_model(read):
    header = _header(read, {"@type": "NewsArticle", "headline": "Stocks soar \ud83d"})
    assert header.encode("utf-8") == b"Headline: Stocks soar"


@pytest.mark.parametrize("ld", [
    {"@type": "WebPage", "headline": "Apple stock"},
    {"@type": "NewsArticle"},
    {"@type": "NewsArticle", "headline": {"a": 1}, "author": 7, "publisher": [None, {"name": ["x"]}]},
    "text", None, 5,
    # A section page listing several stories is not one article.
    [{"@type": "NewsArticle", "headline": "One"}, {"@type": "NewsArticle", "headline": "Two"}],
])
def test_no_usable_article_metadata_means_no_header(read, ld):
    assert _header(read, ld) == ""


def test_broken_metadata_does_not_stop_the_page_being_read(read):
    html = ('<html><head><script type="application/ld+json">{"@type": "NewsArticle", </script></head>'
            f"<body><article>{STORY}</article></body></html>")
    assert read(CNBC, html) == STORY.strip()
