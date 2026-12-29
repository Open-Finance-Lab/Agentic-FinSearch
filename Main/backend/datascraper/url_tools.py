"""
URL Tools - Simple web scraping via requests + BeautifulSoup
With smart compression using the OpenAI utility model (models_config.UTILITY_MODEL)
"""

import json
import logging
import requests
import html
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, Optional
from urllib.parse import urlparse
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from openai import OpenAI
from agents import function_tool

from datascraper import page_limits, ssrf_guard
from datascraper.models_config import UTILITY_MODEL

logger = logging.getLogger(__name__)

backend_dir = Path(__file__).resolve().parent.parent
load_dotenv(backend_dir / '.env')

SITE_MAP_PATH = Path(__file__).resolve().parent.parent / "data" / "site_map.json"
_site_map_cache: Optional[Dict] = None

client = None
if os.getenv("OPENAI_API_KEY"):
    try:
        client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    except Exception as e:
        logger.warning(f"Failed to initialize OpenAI client: {e}")

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'en-US,en;q=0.5',
}


def _load_site_map() -> Dict:
    """Load site map configuration."""
    global _site_map_cache
    if _site_map_cache is None:
        try:
            with open(SITE_MAP_PATH, 'r', encoding='utf-8') as f:
                _site_map_cache = json.load(f)
        except Exception as e:
            logger.error(f"Failed to load site map: {e}")
            _site_map_cache = {"routes": {}}
    return _site_map_cache


@function_tool
def resolve_url(route_id: str, params: str) -> str:
    """
    Build a URL from route_id and parameters.

    Args:
        route_id: Route name (e.g., 'yahoo_quote', 'yahoo_news', 'generic_url')
        params: JSON string with parameters (e.g., '{"ticker": "AAPL"}')

    Returns:
        JSON with the constructed URL
    """
    try:
        if isinstance(params, str):
            try:
                params_dict = json.loads(params)
            except json.JSONDecodeError:
                params_dict = {"ticker": params.strip()}
        else:
            params_dict = params

        site_map = _load_site_map()
        routes = site_map.get("routes", {})

        if route_id not in routes:
            return json.dumps({"error": f"Route '{route_id}' not found", "available": list(routes.keys())[:10]})

        route = routes[route_id]
        url_pattern = route["url_pattern"]
        defaults = route.get("param_defaults", {})

        for k, v in defaults.items():
            if k not in params_dict:
                params_dict[k] = v

        url = url_pattern.format(**params_dict)
        return json.dumps({"url": url})

    except Exception as e:
        return json.dumps({"error": str(e)})


def _clean_text(text: str) -> str:
    """Basic cleanup of raw text."""
    text = re.sub(r'\n{3,}', '\n\n', text)
    text = re.sub(r' {2,}', ' ', text)
    return text.strip()


def _smart_compress(text: str, url: str) -> str:
    """Compress content using the OpenAI utility model (UTILITY_MODEL)."""
    if not client:
        return text[:15000] + "\n[Truncated: No OpenAI Key]"

    try:
        input_text = text[:60000] 
        
        # gpt-6-luna (a reasoning model) rejects max_tokens and any non-default
        # temperature; reasoning effort stays at the model default (probe P2).
        # Do not lower it: on a dense 60,000-char 10-K (Apple FY2023) the
        # default used ~250 of the 6000 tokens on reasoning and finished "stop",
        # while reasoning_effort "none" kept 11-31 of the page's numbers against
        # 81-144 at the default (2026-11-30). The empty/length guard below
        # covers the rare page that does exhaust the cap.
        response = client.chat.completions.create(
            model=UTILITY_MODEL,
            messages=[
                {
                    "role": "system", 
                    "content": (
                        "You are a web content compressor. "
                        "Your task is to convert the provided raw web page text into a clear, concise Markdown summary. "
                        "RULES:\n"
                        "1. Preserve ALL specific facts, numbers, dates, tickers, and technical details.\n"
                        "2. Remove navigation menus, footers, ads, legal disclaimers, and 'read more' links.\n"
                        "3. Structure the output with Markdown headers.\n"
                        "4. If the content is an article, summarize the key points but keep the narrative flow.\n"
                        "5. Output MUST be significantly shorter than the input while retaining value."
                    )
                },
                {"role": "user", "content": f"URL: {url}\n\nRAW CONTENT:\n{input_text}"}
            ],
            max_completion_tokens=6000,
        )
        choice = response.choices[0]
        finish = getattr(choice, "finish_reason", None)
        compressed_text = choice.message.content or ""
        if not compressed_text.strip():
            # Reasoning can use the whole cap: "" with finish_reason=length and
            # no exception. Keep the existing marker so smoke/log searches see it.
            logger.warning(f"[SMART COMPRESSION] Empty reply for {url} (finish_reason={finish}); falling back to truncation")
            return text[:15000] + f"\n[Compression failed: empty reply (finish_reason={finish})]"
        if finish == "length":
            # A cut-off summary still holds more facts per character than a raw
            # 15,000-char cut, so keep it, but mark it.
            logger.warning(f"[SMART COMPRESSION] Reply cut at token cap for {url} ({len(compressed_text)} chars kept)")
            return compressed_text + "\n[Compression cut at token cap]"
        logger.info(f"[SMART COMPRESSION] Success for {url}. Reduced {len(text)} chars -> {len(compressed_text)} chars ({(len(compressed_text)/len(text))*100:.1f}%)")
        return compressed_text
    except Exception as e:
        logger.error(f"[SMART COMPRESSION] Failed for {url}: {e}")
        return text[:15000] + f"\n[Compression failed: {str(e)}]"



def _dismiss_cookie_consent(page) -> None:
    """Try to dismiss cookie consent overlays by clicking common accept buttons."""
    _CONSENT_SELECTORS = [
        'button:has-text("Accept all")',
        'button:has-text("Accept All")',
        'button:has-text("Reject all")',
        'button:has-text("Reject All")',
        'button:has-text("I agree")',
        'button:has-text("Agree")',
        '[name="agree"]',
        '.consent-overlay button.accept',
        '#consent-page .accept-all',
    ]
    for selector in _CONSENT_SELECTORS:
        try:
            btn = page.locator(selector).first
            if btn.is_visible(timeout=500):
                btn.click(timeout=2000)
                logger.info(f"[CONSENT] Dismissed cookie overlay via: {selector}")
                # Consent click often triggers navigation/reload — wait for page to stabilize
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=5000)
                except Exception:
                    pass
                page.wait_for_timeout(2000)
                return
        except Exception:
            continue


def _extract_article_text(page) -> str:
    """Try smart content selectors before falling back to full body."""
    _CONTENT_SELECTORS = ['article', 'main', '[role="main"]', '.article-body', '#main-content', '.caas-body']
    for selector in _CONTENT_SELECTORS:
        try:
            loc = page.locator(selector).first
            if loc.is_visible(timeout=500):
                text = loc.inner_text(timeout=3000)
                if len(text) > 200:
                    logger.info(f"[SCRAPE] Used selector '{selector}' ({len(text)} chars)")
                    return text
        except Exception:
            continue
    return page.evaluate("document.body ? document.body.innerText : ''")


# How a 404 page names itself in its title or main heading.
_NOT_FOUND_RE = re.compile(
    r"\b404\b|\berror\b"
    r"|(?:not|n['\u2019]t)(?: \w+){0,2} (?:found|find|exist|available)"
    r"|no longer (?:exists?|available)"
    r"|不存在|找不到|未找到",
    re.IGNORECASE,
)


def _is_not_found_page(page, text: str) -> bool:
    """Whether a page served with a 404 really is an error page. Static hosts serve
    a single-page app's deep links through 404.html, and the app then renders the
    real content. Length alone cannot tell: large sites fill their 404 page with
    navigation and trending stories."""
    if len(text) <= 200:
        return True
    headings = [page.title(), *page.locator("h1").all_inner_texts()]
    return any(_NOT_FOUND_RE.search(h) for h in headings)


def scrape_with_playwright(url: str) -> str:
    """Fallback scraping using Playwright for SPAs."""
    try:
        ssrf_guard.validate_fetch_url(url)
    except ssrf_guard.UnsafeURLError as exc:
        logger.warning(f"[SSRF] Refused playwright fallback scrape {url}: {exc}")
        return ""

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        logger.warning("Playwright not installed, skipping fallback")
        return ""

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=['--no-sandbox', '--disable-setuid-sandbox', *ssrf_guard.CHROMIUM_HARDENING_ARGS])
            try:
                context = browser.new_context(
                    user_agent=HEADERS['User-Agent'],
                    viewport={'width': 1280, 'height': 800}
                )

                page = context.new_page()
                # Pin EVERY in-browser request (navigation + subresources) to a
                # validated IP via safe_get, closing the DNS-rebinding hole the
                # seed-only validate_fetch_url checks leave open. Must precede
                # the first navigation.
                ssrf_guard.install_route_guard_sync(page)
                # WebRTC hardening (see ssrf_guard.DISABLE_WEBRTC_JS): remove
                # RTCPeerConnection in every frame so a scraped page cannot open WebRTC
                # on Chromium's own socket. Must precede the first navigation.
                page.add_init_script(ssrf_guard.DISABLE_WEBRTC_JS)

                logger.info(f"Playwright scraping: {url}")
                response = page.goto(url, timeout=30000, wait_until="domcontentloaded")

                try:
                    ssrf_guard.validate_fetch_url(page.url)
                except ssrf_guard.UnsafeURLError as exc:
                    logger.warning(f"[SSRF] Playwright fallback landed on unsafe URL {page.url}: {exc}")
                    return ""

                # goto resolves normally on 4xx/5xx; without this the error page's
                # text ("403 Forbidden") is returned as the page's content. A 404 is
                # judged once rendered: see _is_not_found_page.
                status = response.status if response is not None else 200
                if status >= 400 and status != 404:
                    logger.warning(f"Playwright scraping got HTTP {status} for {url}")
                    return ""

                try:
                    page.wait_for_load_state("networkidle", timeout=5000)
                except Exception:
                    pass

                _dismiss_cookie_consent(page)
                text = _clean_text(_extract_article_text(page))
                if status == 404 and _is_not_found_page(page, text):
                    logger.warning(f"Playwright scraping got HTTP 404 for {url}")
                    return ""
                return text
            finally:
                browser.close()

    except Exception as e:
        logger.error(f"Playwright scraping failed for {url}: {e}")
        return ""


def _is_yahoo_finance(url: str) -> bool:
    try:
        host = urlparse(url).netloc.lower()
    except ValueError:
        return False
    return host == "finance.yahoo.com" or host.endswith(".finance.yahoo.com")


def _ld_nodes(value):
    """Yield every node of a parsed JSON-LD value, wherever the site puts them."""
    if isinstance(value, list):
        for item in value:
            yield from _ld_nodes(item)
    elif isinstance(value, dict):
        yield value
        yield from _ld_nodes(value.get("@graph"))


def _is_news_article(node) -> bool:
    types = node.get("@type")
    types = types if isinstance(types, list) else [types]
    return any(isinstance(t, str) and t.endswith("NewsArticle") for t in types)


def _one_line(value) -> str:
    """Page-supplied metadata as one short line, so it cannot add lines of its own."""
    if not isinstance(value, str):
        return ""
    # WordPress sites HTML-escape it. JSON can carry half an emoji, which no model API can encode.
    return " ".join(html.unescape(value).encode("utf-8", "ignore").decode().split())[:300]


def _names(value, named) -> str:
    """The name(s) in a schema.org Person/Organization, a list of them, or a string.
    Many sites give only an "@id" here; `named` maps those to the nodes with the names."""
    names = []
    for item in value if isinstance(value, list) else [value]:
        if isinstance(item, dict):
            ref = item.get("@id")
            item = item.get("name") or (named.get(ref) if isinstance(ref, str) else None)
        names.append(_one_line(item))
    return _one_line(", ".join(n for n in names if n))


def _utc(value) -> str:
    """An ISO timestamp as UTC. One without a time zone keeps only its date."""
    try:
        when = datetime.fromisoformat(value)
        if when.tzinfo is None:
            return when.strftime("%Y-%m-%d")
        return when.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except (TypeError, ValueError, OverflowError):
        return ""


def _article_fields(soup, url: str) -> dict:
    """What a news article's JSON-LD says about it: headline, publisher, author, UTC
    times; {} for any other page. Read it before <script> tags are dropped. `url` is
    the page that answered, after redirects."""
    nodes = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            nodes += list(_ld_nodes(json.loads(tag.get_text(), strict=False)))
        except (ValueError, RecursionError):
            continue
    articles = {}
    for node in nodes:
        headline = _one_line(node.get("headline")) if _is_news_article(node) else ""
        if headline:
            articles.setdefault(headline, node)
    if len(articles) != 1:  # none, or a section page listing several stories
        return {}
    (headline, article), = articles.items()
    named = {n["@id"]: n["name"] for n in nodes if isinstance(n.get("@id"), str) and n.get("name")}

    # On a syndicated story Yahoo is the publisher and the newsroom is the provider.
    publisher, source = _names(article.get("publisher"), named), _names(article.get("provider"), named)
    if source:
        same = re.sub(r"\W", "", source).lower() == re.sub(r"\W", "", publisher).lower()
        publisher = source if same or not publisher else f"{source} (via {publisher})"
    # Any site can write "Reuters" in metadata its visitors never see, so say who claims it.
    if publisher and not _is_yahoo_finance(url):
        publisher += f" (as stated by {(urlparse(url).hostname or '').removeprefix('www.')})"

    published, updated = _utc(article.get("datePublished")), _utc(article.get("dateModified"))
    fields = {
        "Headline": headline,
        "Publisher": publisher,
        "Author": _names(article.get("author"), named),
        "Published": published,
        # A live blog can be days newer than its publish time. Both are ISO, so they sort as text.
        "Updated": updated if updated > published else "",
        "Access": "for subscribers only; the text below may be partial"
                  if str(article.get("isAccessibleForFree")).lower() == "false" else "",
    }
    return {label: value for label, value in fields.items() if value}


def _scrape_url_impl(url: str) -> str:
    """
    Core scraping logic - callable directly.
    Fetch a URL and return the visible text content as JSON.
    """
    if not url.startswith(('http://', 'https://')):
        return json.dumps({"error": "Invalid URL"})

    try:
        ssrf_guard.validate_fetch_url(url)
    except ssrf_guard.UnsafeURLError as exc:
        logger.warning(f"[SSRF] Refused scrape target {url}: {exc}")
        return json.dumps({"error": "URL refused by security policy", "url": url})

    text = ""
    fields = {}
    used_method = "requests"

    try:
        response = ssrf_guard.safe_get(url, headers=HEADERS, timeout=15)
        response.raise_for_status()

        soup = BeautifulSoup(response.text, 'html.parser')
        fields = _article_fields(soup, response.url)

        for tag in soup(['script', 'style', 'noscript', 'iframe', 'svg', 'header', 'footer', 'nav', 'aside']):
            tag.decompose()

        # Remove cookie/consent overlays (common class/id patterns)
        _consent_re = re.compile(r'consent|cookie-banner|gdpr|privacy-policy|ccpa|cmp-container', re.IGNORECASE)
        for el in soup.find_all(id=_consent_re):
            el.decompose()
        for el in soup.find_all(class_=_consent_re):
            el.decompose()

        # Yahoo wraps an article in a local-time date, tickers and footer links; its
        # own body element holds the story alone. Take that only when the header already
        # gives the date, and only when it holds a story, not a "Loading..." placeholder.
        # A subscriber story can be shorter than any limit and still be all there is.
        article_text = ""
        short_story = False
        if _is_yahoo_finance(url) and "Published" in fields:
            tag = soup.select_one('[data-testid="article-body"]')
            candidate = tag.get_text(separator='\n', strip=True) if tag else ""
            short_story = bool(candidate) and "Access" in fields
            if short_story or len(candidate) > 200:
                article_text = candidate

        # Prefer article/main content over full body
        for sel in ['article', 'main', '[role="main"]', '.caas-body', '.article-body']:
            if article_text:
                break
            tag = soup.select_one(sel)
            if tag:
                candidate = tag.get_text(separator='\n', strip=True)
                if len(candidate) > 200:
                    article_text = candidate
                    logger.info(f"[BS4] Used selector '{sel}' ({len(candidate)} chars)")

        text = _clean_text(article_text if article_text else soup.get_text(separator='\n', strip=True))

        is_suspicious = (len(text) < 500 and not short_story) or "javascript" in text.lower() or "enable js" in text.lower()

        if is_suspicious:
            logger.info(f"Content suspicious (len={len(text)}), attempting Playwright fallback for {url}")
            pw_text = scrape_with_playwright(url)
            if len(pw_text) > len(text):
                text = pw_text
                used_method = "playwright"
                logger.info(f"Playwright fallback successful (len={len(text)})")

    except ssrf_guard.UnsafeURLError as exc:
        logger.warning(f"[SSRF] Aborted unsafe fetch of {url}: {exc}")
        return json.dumps({"error": "URL refused by security policy", "url": url})
    except Exception as e:
        logger.warning(f"Requests scraping failed for {url}: {e}. Attempting Playwright fallback.")
        text = scrape_with_playwright(url)
        if text:
            used_method = "playwright"
        else:
            return json.dumps({"error": f"Failed to scrape {url}: {str(e)}", "url": url})

    if len(text) > page_limits.COMPRESS_MIN_CHARS:
        logger.info(f"Compressing content for {url} (Length: {len(text)})")
        text = _smart_compress(text, url)

    # After compression, so the model cannot reword it; before the cap, so it is counted.
    if fields:
        header = "\n".join(f"{label}: {value}" for label, value in fields.items())
        text = f"{header}\n\n{text}"

    # With a raised compression threshold, an uncompressed page can exceed the
    # context cap; the tool result goes straight to the agent, so cut it here.
    if len(text) > page_limits.CONTENT_MAX_CHARS:
        text = text[:page_limits.CONTENT_MAX_CHARS] + "... (truncated)"

    return json.dumps({
        "url": url,
        "content": text,
        "method": used_method,
        "length": len(text)
    })


@function_tool
def scrape_url(url: str) -> str:
    """
    Fetch a URL and return the visible text content.
    Uses requests first, falls back to Playwright for SPAs.
    Uses smart compression for long pages.

    NOTE: For Yahoo Finance URLs (finance.yahoo.com), you should use the 
    dedicated 'yahoo-finance' MCP tools (get_stock_info, get_stock_history,
    get_stock_financials, get_stock_analysis, get_stock_news) instead of 
    this tool. Only use scraping as a fallback when MCP tools cannot 
    provide the needed data. The exception is the full text of one news story,
    such as a link from get_stock_news: open it with this tool.

    Args:
        url: The URL to scrape

    Returns:
        JSON with page content or error
    """
    if _is_yahoo_finance(url):
        logger.warning(f"Yahoo Finance scraping fallback triggered: {url}. MCP tools should be preferred.")
        result_json = _scrape_url_impl(url)
        try:
            result = json.loads(result_json)
            # Yahoo's stories end in .html, its data pages don't. No API has a story's
            # full text, so reading one here is not a failed API call.
            if "content" in result and not urlparse(url).path.endswith(".html"):
                hint = (
                    "\n\n[FALLBACK MODE]: This data was obtained by scraping the Yahoo Finance webpage. "
                    "When presenting this data to the user, you MUST disclose that you could not "
                    "retrieve this data directly via API and had to scrape this URL instead. "
                    "Scraped data may be less accurate than MCP tool data."
                )
                result["content"] = result["content"] + hint
                result["fallback_scrape"] = True
                result["source_url"] = url
                return json.dumps(result)
        except Exception:
            pass
        return result_json
        
    return _scrape_url_impl(url)


def get_url_tools():
    """Return URL tools for agent."""
    return [resolve_url, scrape_url]
