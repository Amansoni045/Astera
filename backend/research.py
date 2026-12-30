"""One research workflow for the CLI, JSON API and live progress stream."""

import logging
import re

from . import cache, prompts
from .config import FOLLOWUP_CONTEXT_MAX_CHARS
from .providers import Model, get_model
from .sources import find_sources, format_sources, read_pages, writer_context

logger = logging.getLogger(__name__)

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
    cleaned = " ".join(topic.lower().split()).strip("!?. ")
    return bool(_GREETING_PATTERN.fullmatch(cleaned)) or cleaned in _CONVERSATIONAL_PHRASES


def answer_followup(model: Model, topic: str, previous_topic: str, report: str) -> str:
    context = report[:FOLLOWUP_CONTEXT_MAX_CHARS]
    question = f"Previous topic: {previous_topic}\nReport: {context}\nFollow-up: {topic}"
    return model.ask([("system", prompts.FOLLOWUP), ("human", question)])


def plan_queries(model: Model, topic: str) -> list[str]:
    try:
        response = model.ask([("system", prompts.PLAN), ("human", topic)])
    except RuntimeError:
        logger.warning("Planning failed. Using the original topic and an overview query.")
        return [topic, f"{topic} latest overview"]

    queries = [topic]
    for line in response.splitlines():
        query = re.sub(r"^\d+[.)]\s*", "", line).strip(" \"'")
        if query and query.lower() not in [q.lower() for q in queries]:
            queries.append(query)
    return queries[:3]


def progress(event: str, stage: str, **details) -> dict:
    return {"event": event, "data": {"stage": stage, **details}}


def stream_research_pipeline(
    topic: str,
    previous_topic: str | None = None,
    previous_report: str | None = None,
    api_keys: dict[str, str] | None = None,
):
    keys = api_keys or {}
    model = get_model(keys)
    # Keep feedback for existing API clients and saved conversations.
    result = {"topic": topic, "search_results": "", "scraped_content": "", "report": "", "feedback": ""}
    followup = bool(previous_report and previous_report.strip())
    use_cache = not keys and not followup

    if is_conversational_prompt(topic):
        yield progress("writer_started", "writing", status="Preparing reply")
        result["report"] = model.ask([("system", prompts.GREETING), ("human", topic)])
        yield progress("writer_completed", "writing")
        yield {"event": "finished", "data": result}
        return

    if use_cache:
        cached = cache.lookup(topic)
        if cached:
            yield progress("search_completed", "searching", cached=True)
            yield progress("reader_completed", "reading", cached=True)
            yield progress("writer_completed", "writing", cached=True)
            yield {"event": "finished", "data": cached}
            return

    if followup:
        yield progress("writer_started", "writing", status="Answering follow-up")
        subject = previous_topic or "Previous research"
        reply = answer_followup(model, topic, subject, previous_report or "")
        if not reply.upper().startswith("NEED_SEARCH:"):
            result["report"] = reply
            yield progress("writer_completed", "writing")
            yield {"event": "finished", "data": result}
            return
        yield progress("search_started", "searching", status="Searching for additional facts")
        queries = [reply.partition(":")[2].strip() or f"{subject} {topic}"]
        page_limit = 2
    else:
        yield progress("search_started", "searching", status="Planning research strategy")
        queries = plan_queries(model, topic)
        page_limit = 4

    sources = find_sources(queries, keys.get("tavily"))
    result["search_results"] = format_sources(sources)
    yield progress(
        "search_completed", "searching", found_sources=len(sources), queries_executed=len(queries)
    )

    selected = sources[:page_limit]
    yield progress("reader_started", "reading", total_pages=len(selected))
    pages = read_pages(selected)
    result["scraped_content"] = "\n\n====================\n\n".join(pages)
    yield progress("reader_completed", "reading", scraped_pages=len(pages))

    yield progress("writer_started", "writing", status="Synthesizing evidence into report")
    context = writer_context(
        result["search_results"], result["scraped_content"], len(sources), len(pages)
    )
    evidence = f"Topic: {topic}\n\nEvidence:\n{context}"
    result["report"] = model.ask([("system", prompts.WRITE), ("human", evidence)])
    yield progress("writer_completed", "writing")
    if use_cache:
        cache.save(topic, result)
    yield {"event": "finished", "data": result}


def run_research_pipeline(topic: str, **options) -> dict:
    for event in stream_research_pipeline(topic, **options):
        if event["event"] == "finished":
            return event["data"]
    raise RuntimeError("Research ended without a result.")
