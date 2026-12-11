"""Deep Research Pipeline execution module for Astera.

Implements conversational fast-path, parallel multi-query search, source authority
ranking, parallel web scraping, bounded evidence synthesis, and SSE progress streaming.
"""

import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, Generator, List
from urllib.parse import urlparse
from langchain_core.messages import HumanMessage, SystemMessage
from config import MAX_RESEARCH_CONTEXT_CHARS, TAVILY_MAX_RESULTS
from models.llm import get_llm
from tools.tavily_tool import execute_raw_search
from tools.scraper_tool import scrape_url
from chains.writer_chain import writer_chain
from chains.critic_chain import critic_chain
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


def is_conversational_prompt(topic: str) -> bool:
    """Return True if the prompt is a casual greeting or meta-question that needs no web search."""
    cleaned = re.sub(r"\s+", " ", topic.strip().lower()).strip("!?. ")
    if not cleaned:
        return False
    if _GREETING_PATTERN.match(topic.strip().lower()):
        return True
    return cleaned in _CONVERSATIONAL_PHRASES


def run_conversational_reply(topic: str) -> str:
    """Generate a fast direct reply for conversational greetings without web scraping."""
    llm = get_llm()
    resp = llm.invoke([
        SystemMessage(
            content=(
                "You are Astera, an autonomous deep research assistant. "
                "Respond warmly and concisely in 2-4 sentences, and invite the user "
                "to share a topic or question they'd like researched."
            )
        ),
        HumanMessage(content=topic),
    ])
    return str(resp.content).strip()


def generate_search_queries(topic: str) -> List[str]:
    """Generate 2 to 3 focused, diverse search queries for fast comprehensive coverage."""
    prompt = (
        f"Generate 2 distinct, focused search queries to research the following topic.\n"
        f"Topic: {topic}\n\n"
        f"Return ONLY the 2 search queries, one per line. Do not add numbers, quotes, or markdown."
    )

    try:
        llm = get_llm()
        resp = llm.invoke([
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

    score = 10  # Base score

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

    # Reserve at least 55% of budget for scraped content when available
    if scraped_blocks:
        max_search_chars = int(MAX_RESEARCH_CONTEXT_CHARS * 0.45)
        trimmed_search = search_payload[:max_search_chars]
        remaining = MAX_RESEARCH_CONTEXT_CHARS - len(search_header) - len(trimmed_search) - len(scraped_header)
        scraped_joined = "\n\n====================\n\n".join(scraped_blocks)
        trimmed_scraped = scraped_joined[: max(0, remaining)]
        return f"{search_header}{trimmed_search}{scraped_header}{trimmed_scraped}"

    return f"{search_header}{search_payload[:MAX_RESEARCH_CONTEXT_CHARS - len(search_header)]}"


def stream_research_pipeline(topic: str) -> Generator[Dict[str, Any], None, None]:
    """Yields real progress events and results across deep research execution stages."""
    state: ResearchState = {
        "topic": topic,
        "search_results": "",
        "scraped_content": "",
        "report": "",
        "feedback": "",
    }

    # Fast-path for greetings / casual prompts
    if is_conversational_prompt(topic):
        logger.info(f"[Pipeline] Fast-path conversational reply for '{topic}'")
        yield {"event": "writer_started", "data": {"stage": "writing", "status": "Preparing reply"}}
        state["report"] = run_conversational_reply(topic)
        yield {"event": "writer_completed", "data": {"stage": "writing"}}
        yield {"event": "finished", "data": state}
        return

    # Step 1: Research Planning & Query Generation
    logger.info(f"[Pipeline] Step 1: Planning deep research for topic '{topic}'")
    yield {"event": "search_started", "data": {"stage": "searching", "status": "Planning research strategy"}}

    queries = generate_search_queries(topic)
    logger.info(f"[Pipeline] Generated search queries: {queries}")

    # Step 2: Parallel Multi-Query Search & URL Deduplication
    all_results: List[Dict[str, str]] = []
    seen_urls = set()

    with ThreadPoolExecutor(max_workers=max(1, len(queries))) as executor:
        futures = {
            executor.submit(execute_raw_search, query, TAVILY_MAX_RESULTS): query
            for query in queries
        }
        for future in as_completed(futures):
            items = future.result()
            for item in items:
                url = item["url"]
                if url not in seen_urls:
                    seen_urls.add(url)
                    all_results.append(item)

    logger.info(f"[Pipeline] Multi-query search complete. Total unique sources found: {len(all_results)}")
    yield {
        "event": "search_completed",
        "data": {
            "stage": "searching",
            "found_sources": len(all_results),
            "queries_executed": len(queries),
        },
    }

    # Step 3: Domain Authority Scoring & Source Ranking
    ranked_results = sorted(all_results, key=score_source_authority, reverse=True)
    num_to_scrape = min(max(3, len(ranked_results)), 4)
    selected_sources = ranked_results[:num_to_scrape]
    selected_urls = [s["url"] for s in selected_sources]

    logger.info(f"[Pipeline] Selected top {len(selected_sources)} authority sources for scraping: {selected_urls}")

    search_payload_lines = [
        f"SOURCE [{idx}]:\nTitle: {s['title']}\nURL: {s['url']}\nSnippet: {s['snippet']}"
        for idx, s in enumerate(all_results, 1)
    ]
    state["search_results"] = "\n----\n".join(search_payload_lines)

    # Step 4: Parallel Multi-Page Web Scraping
    logger.info(f"[Pipeline] Step 4: Scraping {len(selected_sources)} top-ranked pages in parallel")
    yield {"event": "reader_started", "data": {"stage": "reading", "total_pages": len(selected_sources)}}

    scraped_blocks: List[str] = []
    if selected_sources:
        with ThreadPoolExecutor(max_workers=len(selected_sources)) as executor:
            scrape_futures = {
                executor.submit(scrape_url.invoke, source["url"]): (idx, source["url"])
                for idx, source in enumerate(selected_sources, 1)
            }
            ordered_scraped: List[tuple[int, str]] = []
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
        f"[Pipeline] Scraping complete. Total scraped pages: {len(scraped_blocks)}, "
        f"Total chars: {len(state['scraped_content'])}"
    )
    yield {"event": "reader_completed", "data": {"stage": "reading", "scraped_pages": len(scraped_blocks)}}

    # Step 5: Writer Chain & Bounded Evidence Synthesis
    logger.info("[Pipeline] Step 5: Running Writer Chain to draft report")
    yield {"event": "writer_started", "data": {"stage": "writing", "status": "Synthesizing evidence into report"}}

    research_combined = _build_bounded_research_context(
        search_payload=state["search_results"],
        scraped_blocks=scraped_blocks,
        total_sources=len(all_results),
    )
    logger.info(f"[Pipeline] Bounded research context payload sent to Writer: {len(research_combined)} chars")

    writer_result = writer_chain.invoke({
        "topic": topic,
        "research": research_combined,
    })

    state["report"] = writer_result
    logger.info(f"[Pipeline] Writer Chain completed. Final report length: {len(writer_result)} chars")
    yield {"event": "writer_completed", "data": {"stage": "writing"}}

    # Step 6: Critic Chain Review (non-blocking if rate-limited)
    logger.info("[Pipeline] Step 6: Running Critic Chain to review report")
    yield {"event": "critic_started", "data": {"stage": "checking"}}

    try:
        critic_result = critic_chain.invoke({"report": writer_result})
        state["feedback"] = critic_result
        logger.info("[Pipeline] Critic Chain completed evaluation.")
    except Exception as exc:
        logger.warning(f"[Pipeline] Critic Chain skipped due to error: {exc}")
        state["feedback"] = ""

    yield {"event": "critic_completed", "data": {"stage": "checking"}}

    logger.info("[Pipeline] Deep research pipeline execution completed successfully.")
    yield {"event": "finished", "data": state}


def run_research_pipeline(topic: str) -> ResearchState:
    """Executes the multi-agent research pipeline synchronously and returns final state."""
    final_state = None
    for event in stream_research_pipeline(topic):
        if event["event"] == "finished":
            final_state = event["data"]
    if final_state is None:
        raise RuntimeError("Pipeline failed to produce a final result state.")
    return final_state


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    topic_input = input("What do you want to research about? ")
    run_research_pipeline(topic_input)
