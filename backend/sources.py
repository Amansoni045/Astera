"""Find unique sources, rank them, and read the best pages in parallel."""

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from tavily import TavilyClient

from . import config

logger = logging.getLogger(__name__)

HIGH_AUTHORITY_DOMAINS = [
    "gov",
    "edu",
    "org",
    "apple.com",
    "bloomberg.com",
    "reuters.com",
    "wsj.com",
    "nytimes.com",
    "macrumors.com",
    "theverge.com",
    "techcrunch.com",
    "espn.com",
    "bbc.com",
    "finance.yahoo.com",
    "bseindia.com",
    "nseindia.com",
    "nature.com",
    "arxiv.org",
    "wikipedia.org",
    "cnbc.com",
    "ft.com",
    "forbes.com",
]

LOW_QUALITY_KEYWORDS = ["clickbait", "content-farm", "spam", "buzz", "viral"]


def search(query: str, api_key: str) -> list[dict]:
    try:
        response = TavilyClient(api_key=api_key).search(
            query=query, max_results=config.TAVILY_MAX_RESULTS, search_depth="basic"
        )
    except Exception as error:
        message = str(error).lower()
        if any(word in message for word in ("429", "rate limit", "quota", "usage limit", "exceeded")):
            raise RuntimeError("Search API quota or rate limit reached. Please retry later.") from error
        logger.warning("Search failed: %s", type(error).__name__)
        return []

    return [
        {
            "url": item["url"].strip(),
            "title": (item.get("title") or "No Title").strip(),
            "snippet": (item.get("content") or "").strip()[: config.SEARCH_SNIPPET_MAX_LEN],
        }
        for item in response.get("results", [])
        if item.get("url", "").strip()
    ]


def source_score(source: dict) -> int:
    domain = urlparse(source["url"]).hostname or ""
    score = 10
    if any(domain == site or domain.endswith("." + site) for site in HIGH_AUTHORITY_DOMAINS):
        score += 30
    if domain.endswith((".gov", ".edu", ".org")):
        score += 25
    if any(word in domain for word in LOW_QUALITY_KEYWORDS):
        score -= 20
    if len(source["snippet"]) > 500:
        score += 10
    return score


def find_sources(queries: list[str], api_key: str | None) -> list[dict]:
    key = api_key or os.getenv("TAVILY_API_KEY")
    if not key:
        raise RuntimeError("TAVILY_API_KEY is not configured on the backend.")

    unique = {}
    with ThreadPoolExecutor(max_workers=len(queries)) as pool:
        for results in pool.map(lambda query: search(query, key), queries):
            for source in results:
                unique.setdefault(source["url"], source)

    if not unique:
        raise RuntimeError("No web sources found. Please check your search key or try another topic.")
    return sorted(unique.values(), key=source_score, reverse=True)


def scrape_url(url: str) -> str:
    if not url.startswith(("http://", "https://")):
        return ""
    try:
        response = requests.get(
            url, timeout=config.SCRAPER_TIMEOUT, headers={"User-Agent": config.SCRAPER_USER_AGENT}
        )
        response.raise_for_status()
        page = BeautifulSoup(response.text, "html.parser")
        for tag in page(["script", "style", "nav", "footer", "header", "noscript"]):
            tag.decompose()
        return page.get_text(" ", strip=True)[: config.SCRAPER_CONTENT_MAX_LEN]
    except (requests.RequestException, ValueError, LookupError) as error:
        # A failed page still has its search snippet.
        logger.warning("Skipping unreadable page: %s", type(error).__name__)
        return ""


def format_sources(sources: list[dict]) -> str:
    return "\n----\n".join(
        f"SOURCE [{i}]:\nTitle: {s['title']}\nURL: {s['url']}\nSnippet: {s['snippet']}"
        for i, s in enumerate(sources, 1)
    )


def read_pages(sources: list[dict]) -> list[str]:
    urls = [source["url"] for source in sources]
    with ThreadPoolExecutor(max_workers=len(urls)) as pool:
        # map preserves rank, so the page numbers match the search snippets.
        return [
            f"FULL SCRAPED CONTENT FROM SOURCE [{i}] ({url}):\n{text}"
            for i, (url, text) in enumerate(zip(urls, pool.map(scrape_url, urls)), 1)
            if text
        ]


def writer_context(snippets: str, pages: str, source_count: int, page_count: int) -> str:
    limit = config.MAX_RESEARCH_CONTEXT_CHARS
    if pages:
        snippets = snippets[: int(limit * 0.45)]
    context = f"=== SEARCH RESULTS ({source_count} SOURCES FOUND) ===\n{snippets}"
    if pages:
        context += f"\n\n=== SCRAPED CONTENT ({page_count} PAGES SCRAPED) ===\n{pages}"
    return context[:limit]
