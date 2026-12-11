"""Deep Research Pipeline execution module for Astera.

Implements conversational fast-path, context-aware 1-call follow-ups,
in-memory TTL caching, parallel multi-query search, authority ranking,
parallel web scraping, and bounded evidence synthesis.
"""

import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, Generator, List, Optional, Tuple
from urllib.parse import urlparse
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.output_parsers import StrOutputParser
from config import (
    CACHE_MAX_ENTRIES,
    CACHE_TTL_SEC,
    FOLLOWUP_CONTEXT_MAX_CHARS,
    MAX_RESEARCH_CONTEXT_CHARS,
    TAVILY_MAX_RESULTS,
)
from models.llm import get_custom_llm, get_llm
from tools.tavily_tool import execute_raw_search
from tools.scraper_tool import scrape_url
from prompts.writer_prompt import writer_prompt
from state import ResearchState

logger = logging.getLogger(__name__)

# High authority domain signatures
HIGH_AUTHORITY_DOMAINS = [
    "gov", "edu", "org",
    "apple.com", "bloomberg.com", "reuters.com", "wsj.com", "nytimes.com",
    "macrumors.com", "theverge.com", "techcrunch.com", "espn.com", "bbc.com",
    "finance.yahoo.com", "bseindia.com", "nseindia.com", "nature.com",
    "arxiv.org", "wikipedia.org", "cnbc.com", "ft.com", "forbes.com"
]

LOW_QUALITY_KEYWORDS = ["clickbait", "content-farm", "spam", "buzz", "viral"]

_GREETING_PATTERN = re.compile(
    r"^(hi+|hii+|hey+|hello+|helo+|hlo+|yo+|sup+|hola|namaste)"
    r"(\s+(there|astera|ai|bot))?[!?. ]*$"
)
_CONVERSATIONAL_PHRASES = {
    "good morning",
    "good afternoon",
    "good evening",
    "how are you",
    "how are u",
    "who are you",
    "what can you do",
    "help",
    "thanks",
    "thank you",
    "ok",
    "okay",
}

# Thread-safe in-memory TTL cache for research results
_CACHE_LOCK = threading.Lock()
_RESEARCH_CACHE: Dict[str, Tuple[float, ResearchState]] = {}


def _cache_key(topic: str) -> str:
    return re.sub(r"\s+", " ", topic.strip().lower())


def _get_cached_result(topic: str) -> Optional[ResearchState]:
    key = _cache_key(topic)
    now = time.time()
    with _CACHE_LOCK:
        entry = _RESEARCH_CACHE.get(key)
        if not entry:
            return None
        expires_at, state = entry
        if now >= expires_at:
            _RESEARCH_CACHE.pop(key, None)
            return None
        return dict(state)  # type: ignore[return-value]


def _store_cached_result(topic: str, state: ResearchState) -> None:
    if not state.get("report"):
        return
    key = _cache_key(topic)
    now = time.time()
    with _CACHE_LOCK:
        # Evict expired entries first, then oldest if still full
        expired = [k for k, (exp, _) in _RESEARCH_CACHE.items() if now >= exp]
        for k in expired:
            _RESEARCH_CACHE.pop(k, None)
        if len(_RESEARCH_CACHE) >= CACHE_MAX_ENTRIES and key not in _RESEARCH_CACHE:
            oldest_key = min(_RESEARCH_CACHE.items(), key=lambda item: item[1][0])[0]
            _RESEARCH_CACHE.pop(oldest_key, None)
        _RESEARCH_CACHE[key] = (now + CACHE_TTL_SEC, dict(state))  # type: ignore[arg-type]


def is_conversational_prompt(topic: str) -> bool:
    """Return True if the prompt is a casual greeting or meta-question that needs no web search."""
    cleaned = re.sub(r"\s+", " ", topic.strip().lower()).strip("!?. ")
    if not cleaned:
        return False
    if _GREETING_PATTERN.match(topic.strip().lower()):
        return True
    return cleaned in _CONVERSATIONAL_PHRASES


def _clean_model_text(text: Any) -> str:
    """Strip stray <think> reasoning tags and surrounding whitespace."""
    return re.sub(r"<think>.*?</think>", "", str(text or ""), flags=re.DOTALL).strip()


def run_conversational_reply(topic: str, llm: Optional[Any] = None) -> str:
    """Generate a fast direct reply for conversational greetings without web scraping."""
    active_llm = llm or get_llm()
    resp = active_llm.invoke([
        SystemMessage(
            content=(
                "You are Astera, an autonomous deep research assistant. "
                "Respond warmly and concisely in 2-4 sentences, and invite the user "
                "to share a topic or question they'd like researched."
            )
        ),
        HumanMessage(content=topic),
    ])
    return _clean_model_text(resp.content)


def run_followup_or_route(
    topic: str,
    previous_topic: str,
    previous_report: str,
    llm: Optional[Any] = None,
) -> Tuple[bool, str]:
    """Answer follow-up from previous report in 1 LLM call, or request lightweight search.

    Returns:
        Tuple of (needs_search, content_or_query). If needs_search is True, the second
        element is the focused search query; otherwise it is the direct reply.
    """
    trimmed_report = previous_report[:FOLLOWUP_CONTEXT_MAX_CHARS]
    active_llm = llm or get_llm()
    resp = active_llm.invoke([
        SystemMessage(
            content=(
                "You are Astera, a research assistant handling a follow-up question.\n"
                "Rules:\n"
                "1. If the follow-up can be answered using the Previous Research Report below "
                "(e.g. summarizing, clarifying, extracting points, simplifying, or reformatting), "
                "answer it directly, clearly, and concisely in markdown.\n"
                "2. ONLY if the follow-up explicitly asks for NEW external facts, recent updates, "
                "or a different subject NOT covered in the Previous Research Report, respond with "
                "EXACTLY one line: NEED_SEARCH: <focused web search query>\n"
                "Do not invent facts beyond the Previous Research Report."
            )
        ),
        HumanMessage(
            content=(
                f"Previous Topic: {previous_topic}\n\n"
                f"Previous Research Report:\n{trimmed_report}\n\n"
                f"Follow-Up Question: {topic}"
            )
        ),
    ])
    text = _clean_model_text(resp.content)
    if text.upper().startswith("NEED_SEARCH:"):
        query = text.split(":", 1)[1].strip() or f"{previous_topic} {topic}"
        return True, query
    return False, text


def generate_search_queries(topic: str, llm: Optional[Any] = None) -> List[str]:
    """Generate 2 to 3 focused, diverse search queries for fast comprehensive coverage."""
    prompt = (
        f"Generate 2 distinct, focused search queries to research the following topic.\n"
        f"Topic: {topic}\n\n"
        f"Return ONLY the 2 search queries, one per line. Do not add numbers, quotes, or markdown."
    )

    try:
        active_llm = llm or get_llm()
        resp = active_llm.invoke([
            SystemMessage(content="You are a research planning assistant. Output exact search query strings."),
            HumanMessage(content=prompt),
        ])

        raw_text = str(resp.content).strip()
        lines = [re.sub(r"^\d+[\.\)]\s*", "", line).strip(' "\'') for line in raw_text.split("\n")]
        queries = [line for line in lines if line]

        all_queries = [topic] + [q for q in queries if q.lower() != topic.lower()]
        return all_queries[:3]
    except Exception as exc:
        logger.warning(f"[Planning] Query generation fallback due to: {exc}")
        return [topic, f"{topic} latest overview"]


def score_source_authority(item: Dict[str, str]) -> int:
    """Score source based on domain authority, URL structure, and content quality."""
    url = item.get("url", "").lower()
    parsed = urlparse(url)
    domain = parsed.hostname or ""

    score = 10

    if any(auth_domain in domain for auth_domain in HIGH_AUTHORITY_DOMAINS):
        score += 30

    if domain.endswith((".gov", ".edu", ".org")):
        score += 25

    if any(bad in domain for bad in LOW_QUALITY_KEYWORDS):
        score -= 20

    snippet = item.get("snippet", "")
    if len(snippet) > 500:
        score += 10

    return score


def _build_bounded_research_context(
    search_payload: str,
    scraped_blocks: List[str],
    total_sources: int,
) -> str:
    """Combine search snippets and scraped content within MAX_RESEARCH_CONTEXT_CHARS."""
    search_header = f"=== SEARCH RESULTS ({total_sources} SOURCES FOUND) ===\n"
    scraped_header = f"\n\n=== SCRAPED CONTENT ({len(scraped_blocks)} PAGES SCRAPED) ===\n"

    if scraped_blocks:
        max_search_chars = int(MAX_RESEARCH_CONTEXT_CHARS * 0.45)
        trimmed_search = search_payload[:max_search_chars]
        remaining = MAX_RESEARCH_CONTEXT_CHARS - len(search_header) - len(trimmed_search) - len(scraped_header)
        scraped_joined = "\n\n====================\n\n".join(scraped_blocks)
        trimmed_scraped = scraped_joined[: max(0, remaining)]
        return f"{search_header}{trimmed_search}{scraped_header}{trimmed_scraped}"

    return f"{search_header}{search_payload[:MAX_RESEARCH_CONTEXT_CHARS - len(search_header)]}"


def _execute_search_and_write(
    topic: str,
    queries: List[str],
    max_scrape: int,
    llm: Optional[Any] = None,
    tavily_api_key: Optional[str] = None,
) -> Generator[Dict[str, Any], None, ResearchState]:
    """Run parallel search, parallel scrape, and writer synthesis."""
    state: ResearchState = {
        "topic": topic,
        "search_results": "",
        "scraped_content": "",
        "report": "",
        "feedback": "",
    }

    # Parallel Search & URL Deduplication
    all_results: List[Dict[str, str]] = []
    seen_urls = set()

    with ThreadPoolExecutor(max_workers=max(1, len(queries))) as executor:
        futures = {
            executor.submit(execute_raw_search, query, TAVILY_MAX_RESULTS, tavily_api_key): query
            for query in queries
        }
        for future in as_completed(futures):
            items = future.result()
            for item in items:
                url = item["url"]
                if url not in seen_urls:
                    seen_urls.add(url)
                    all_results.append(item)

    logger.info(f"[Pipeline] Search complete. Total unique sources found: {len(all_results)}")
    yield {
        "event": "search_completed",
        "data": {
            "stage": "searching",
            "found_sources": len(all_results),
            "queries_executed": len(queries),
        },
    }

    # Source Ranking
    ranked_results = sorted(all_results, key=score_source_authority, reverse=True)
    num_to_scrape = min(len(ranked_results), max_scrape)
    selected_sources = ranked_results[:num_to_scrape]

    search_payload_lines = [
        f"SOURCE [{idx}]:\nTitle: {s['title']}\nURL: {s['url']}\nSnippet: {s['snippet']}"
        for idx, s in enumerate(all_results, 1)
    ]
    state["search_results"] = "\n----\n".join(search_payload_lines)

    # Parallel Web Scraping
    yield {"event": "reader_started", "data": {"stage": "reading", "total_pages": len(selected_sources)}}

    scraped_blocks: List[str] = []
    if selected_sources:
        with ThreadPoolExecutor(max_workers=len(selected_sources)) as executor:
            scrape_futures = {
                executor.submit(scrape_url.invoke, source["url"]): (idx, source["url"])
                for idx, source in enumerate(selected_sources, 1)
            }
            ordered_scraped: List[Tuple[int, str]] = []
            for future in as_completed(scrape_futures):
                idx, url = scrape_futures[future]
                try:
                    content = future.result()
                    if content and not content.startswith("Failed to scrape"):
                        ordered_scraped.append(
                            (idx, f"FULL SCRAPED CONTENT FROM SOURCE [{idx}] ({url}):\n{content}")
                        )
                except Exception as exc:
                    logger.warning(f"[Pipeline] Scraper future failed for {url}: {exc}")

            ordered_scraped.sort(key=lambda pair: pair[0])
            scraped_blocks = [block for _, block in ordered_scraped]

    state["scraped_content"] = "\n\n====================\n\n".join(scraped_blocks)
    logger.info(
        f"[Pipeline] Scraping complete. Pages: {len(scraped_blocks)}, Chars: {len(state['scraped_content'])}"
    )
    yield {"event": "reader_completed", "data": {"stage": "reading", "scraped_pages": len(scraped_blocks)}}

    # Writer Chain Synthesis
    yield {"event": "writer_started", "data": {"stage": "writing", "status": "Synthesizing evidence into report"}}

    research_combined = _build_bounded_research_context(
        search_payload=state["search_results"],
        scraped_blocks=scraped_blocks,
        total_sources=len(all_results),
    )
    logger.info(f"[Pipeline] Bounded context sent to Writer: {len(research_combined)} chars")

    active_writer_chain = writer_prompt | (llm or get_llm()) | StrOutputParser()
    writer_result = _clean_model_text(
        active_writer_chain.invoke({
            "topic": topic,
            "research": research_combined,
        })
    )
    if not writer_result:
        raise RuntimeError("The AI model returned an empty report. Please retry.")

    state["report"] = writer_result
    logger.info(f"[Pipeline] Writer Chain completed. Final report length: {len(writer_result)} chars")
    yield {"event": "writer_completed", "data": {"stage": "writing"}}

    return state


def stream_research_pipeline(
    topic: str,
    previous_topic: Optional[str] = None,
    previous_report: Optional[str] = None,
    api_keys: Optional[Dict[str, str]] = None,
) -> Generator[Dict[str, Any], None, None]:
    """Yields real progress events and results across research execution stages."""
    custom_llm = get_custom_llm(api_keys)
    active_llm = custom_llm or get_llm()
    tavily_key = (api_keys or {}).get("tavily") or None
    has_custom_keys = bool(custom_llm or (tavily_key and tavily_key.strip()))

    # 1. Fast-path for greetings / casual prompts
    if is_conversational_prompt(topic):
        logger.info(f"[Pipeline] Fast-path conversational reply for '{topic}'")
        yield {"event": "writer_started", "data": {"stage": "writing", "status": "Preparing reply"}}
        reply = run_conversational_reply(topic, llm=active_llm)
        yield {"event": "writer_completed", "data": {"stage": "writing"}}
        yield {
            "event": "finished",
            "data": {
                "topic": topic,
                "search_results": "",
                "scraped_content": "",
                "report": reply,
                "feedback": "",
            },
        }
        return

    # 2. Context-aware 1-call follow-up (0 Tavily credits unless new search needed)
    if previous_report and previous_report.strip():
        prev_topic = (previous_topic or "").strip() or "Previous research"
        logger.info(f"[Pipeline] Handling follow-up for '{topic}' using previous context ('{prev_topic}')")
        yield {"event": "writer_started", "data": {"stage": "writing", "status": "Answering follow-up"}}
        needs_search, content_or_query = run_followup_or_route(
            topic, prev_topic, previous_report, llm=active_llm
        )

        if not needs_search:
            yield {"event": "writer_completed", "data": {"stage": "writing"}}
            yield {
                "event": "finished",
                "data": {
                    "topic": topic,
                    "search_results": "",
                    "scraped_content": "",
                    "report": content_or_query,
                    "feedback": "",
                },
            }
            return

        # Lightweight single-query search for follow-ups needing fresh external facts
        logger.info(f"[Pipeline] Follow-up requires fresh search: '{content_or_query}'")
        yield {
            "event": "search_started",
            "data": {"stage": "searching", "status": "Searching for additional facts"},
        }
        state = yield from _execute_search_and_write(
            topic=topic,
            queries=[content_or_query],
            max_scrape=2,
            llm=active_llm,
            tavily_api_key=tavily_key,
        )
        yield {"event": "finished", "data": state}
        return

    # 3. Check in-memory TTL cache for server-default initial research queries
    if not has_custom_keys:
        cached = _get_cached_result(topic)
        if cached is not None:
            logger.info(f"[Pipeline] Returning cached research result for '{topic}'")
            yield {"event": "search_completed", "data": {"stage": "searching", "cached": True}}
            yield {"event": "reader_completed", "data": {"stage": "reading", "cached": True}}
            yield {"event": "writer_completed", "data": {"stage": "writing", "cached": True}}
            yield {"event": "finished", "data": cached}
            return

    # 4. Full deep research pipeline (without critic_chain to save free-tier LLM quota)
    logger.info(f"[Pipeline] Step 1: Planning deep research for topic '{topic}'")
    yield {"event": "search_started", "data": {"stage": "searching", "status": "Planning research strategy"}}

    queries = generate_search_queries(topic, llm=active_llm)
    logger.info(f"[Pipeline] Generated search queries: {queries}")

    state = yield from _execute_search_and_write(
        topic=topic,
        queries=queries,
        max_scrape=4,
        llm=active_llm,
        tavily_api_key=tavily_key,
    )
    if not has_custom_keys:
        _store_cached_result(topic, state)
    logger.info("[Pipeline] Deep research pipeline execution completed successfully.")
    yield {"event": "finished", "data": state}


def run_research_pipeline(
    topic: str,
    previous_topic: Optional[str] = None,
    previous_report: Optional[str] = None,
    api_keys: Optional[Dict[str, str]] = None,
) -> ResearchState:
    """Executes the multi-agent research pipeline synchronously and returns final state."""
    final_state = None
    for event in stream_research_pipeline(
        topic,
        previous_topic=previous_topic,
        previous_report=previous_report,
        api_keys=api_keys,
    ):
        if event["event"] == "finished":
            final_state = event["data"]
    if final_state is None:
        raise RuntimeError("Pipeline failed to produce a final result state.")
    return final_state


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    topic_input = input("What do you want to research about? ")
    run_research_pipeline(topic_input)
