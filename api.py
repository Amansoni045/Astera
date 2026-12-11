"""Production-ready FastAPI application for Astera backend.

Exposes JSON API, SSE progress stream, health check, and dynamic production CORS.
"""

import json
import logging
import queue
import re
import threading
import time
from typing import Dict, List, Optional, Set
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel
from config import (
    ALLOWED_ORIGINS,
    MAX_REQUESTS_PER_WINDOW,
    RATE_LIMIT_COOLDOWN_SEC,
    RATE_LIMIT_WINDOW_SEC,
)
from models.provider_manager import RateLimitError, is_limit_error
from pipelines.research_pipeline import run_research_pipeline, stream_research_pipeline

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Astera API",
    version="1.0.0",
    docs_url="/docs",
    redoc_url=None,
)

# Allow explicit origins from config plus any Vercel deployment (*.vercel.app)
VERCEL_REGEX = re.compile(r"^https://.*\.vercel\.app$")


def get_cors_origin(request: Request) -> str:
    """Dynamically validate request origin against allowed list and Vercel pattern."""
    origin = request.headers.get("origin", "")
    if not origin:
        return ALLOWED_ORIGINS[0]
    if origin in ALLOWED_ORIGINS or VERCEL_REGEX.match(origin):
        return origin
    return ALLOWED_ORIGINS[0]


app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_origin_regex=r"https://.*\.vercel\.app",
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Global exception handler ensuring unhandled errors return CORS headers and clean JSON."""
    logger.error(f"Unhandled backend exception: {exc}")
    origin = get_cors_origin(request)
    status_code = exc.status_code if isinstance(exc, HTTPException) else 500
    detail = exc.detail if isinstance(exc, HTTPException) else "An unexpected server error occurred."

    return JSONResponse(
        status_code=status_code,
        content={"detail": detail},
        headers={
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Credentials": "true",
        },
    )


@app.get("/")
@app.get("/health")
def health_check():
    """Health check endpoint for Render & infrastructure deployment."""
    return {"status": "ok", "service": "Astera Backend", "version": "1.0.0"}


# Per-IP concurrency guard, cooldown, and sliding-window quota for free-tier protection
_RATE_LOCK = threading.Lock()
_ACTIVE_IPS: Set[str] = set()
_LAST_REQUEST_AT: Dict[str, float] = {}
_IP_REQUEST_TIMESTAMPS: Dict[str, List[float]] = {}


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _acquire_ip_slot(ip: str, bypass_quota: bool = False) -> None:
    now = time.monotonic()
    with _RATE_LOCK:
        if ip in _ACTIVE_IPS:
            raise HTTPException(
                status_code=429,
                detail="A research request is already running. Please wait for it to finish.",
            )
        if not bypass_quota:
            last_at = _LAST_REQUEST_AT.get(ip, 0.0)
            remaining = RATE_LIMIT_COOLDOWN_SEC - (now - last_at)
            if remaining > 0:
                raise HTTPException(
                    status_code=429,
                    detail=f"Out of limit: Please wait {int(remaining) + 1}s before sending another follow-up.",
                )

            cutoff = now - RATE_LIMIT_WINDOW_SEC
            recent = [ts for ts in _IP_REQUEST_TIMESTAMPS.get(ip, []) if ts > cutoff]
            if len(recent) >= MAX_REQUESTS_PER_WINDOW:
                oldest_remaining = max(1, int(recent[0] + RATE_LIMIT_WINDOW_SEC - now))
                wait_mins = max(1, (oldest_remaining + 59) // 60)
                _IP_REQUEST_TIMESTAMPS[ip] = recent
                raise HTTPException(
                    status_code=429,
                    detail=(
                        f"Out of limit: Free-tier limit reached ({MAX_REQUESTS_PER_WINDOW} requests "
                        f"per {int(RATE_LIMIT_WINDOW_SEC // 60)} min). Please wait ~{wait_mins} min or add your own API key in Settings."
                    ),
                )

            recent.append(now)
            _IP_REQUEST_TIMESTAMPS[ip] = recent
            _LAST_REQUEST_AT[ip] = now

        _ACTIVE_IPS.add(ip)


def _release_ip_slot(ip: str) -> None:
    with _RATE_LOCK:
        _ACTIVE_IPS.discard(ip)


class CustomApiKeys(BaseModel):
    tavily: Optional[str] = None
    groq: Optional[str] = None
    gemini: Optional[str] = None
    mistral: Optional[str] = None
    openrouter: Optional[str] = None


def _extract_api_keys(keys_model: Optional[CustomApiKeys]) -> Dict[str, str]:
    if not keys_model:
        return {}
    raw = {
        "tavily": keys_model.tavily,
        "groq": keys_model.groq,
        "gemini": keys_model.gemini,
        "mistral": keys_model.mistral,
        "openrouter": keys_model.openrouter,
    }
    return {k: v.strip() for k, v in raw.items() if isinstance(v, str) and v.strip()}


def _has_full_byok(api_keys: Dict[str, str]) -> bool:
    has_llm = any(k in api_keys for k in ("groq", "gemini", "mistral", "openrouter"))
    has_tavily = "tavily" in api_keys
    return has_llm and has_tavily


class ResearchRequest(BaseModel):
    topic: str
    previous_topic: Optional[str] = None
    previous_report: Optional[str] = None
    api_keys: Optional[CustomApiKeys] = None


class ResearchResponse(BaseModel):
    topic: str
    search_results: str
    scraped_content: str
    report: str
    feedback: str


@app.options("/research")
@app.options("/research/stream")
def cors_preflight(request: Request):
    """Preflight OPTIONS handler returning dynamic CORS headers."""
    origin = get_cors_origin(request)
    return JSONResponse(
        content={},
        headers={
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
            "Access-Control-Allow-Headers": "*",
            "Access-Control-Allow-Credentials": "true",
        },
    )


@app.post("/research", response_model=ResearchResponse)
def research(request: ResearchRequest, req: Request) -> ResearchResponse:
    """Run the multi-agent research pipeline synchronously."""
    topic = request.topic.strip()
    if not topic:
        raise HTTPException(status_code=422, detail="Topic must not be empty.")

    client_ip = _get_client_ip(req)
    keys_dict = _extract_api_keys(request.api_keys)
    _acquire_ip_slot(client_ip, bypass_quota=_has_full_byok(keys_dict))
    logger.info(f"API: Starting synchronous research pipeline for topic='{topic}'")
    try:
        result = run_research_pipeline(
            topic,
            previous_topic=request.previous_topic,
            previous_report=request.previous_report,
            api_keys=keys_dict or None,
        )
        return ResearchResponse(**result)
    except HTTPException:
        raise
    except RateLimitError as exc:
        logger.warning(f"Rate limit error: {exc}")
        raise HTTPException(status_code=429, detail=str(exc))
    except Exception as exc:
        logger.error(f"Pipeline error: {exc}")
        status = 429 if is_limit_error(exc) else 500
        raise HTTPException(status_code=status, detail=f"Research pipeline failed: {str(exc)}")
    finally:
        _release_ip_slot(client_ip)


def _build_sse_response(
    request: Request,
    topic_clean: str,
    previous_topic: Optional[str] = None,
    previous_report: Optional[str] = None,
    api_keys: Optional[Dict[str, str]] = None,
) -> StreamingResponse:
    """Create SSE StreamingResponse with keepalive heartbeats, timeout guard, and IP slot release."""
    client_ip = _get_client_ip(request)
    _acquire_ip_slot(client_ip, bypass_quota=_has_full_byok(api_keys or {}))
    origin = get_cors_origin(request)
    logger.info(
        f"API: Starting SSE stream for topic='{topic_clean}' "
        f"(has_followup_context={bool(previous_report)}, has_custom_keys={bool(api_keys)})"
    )

    def event_generator():
        ev_queue: queue.Queue = queue.Queue()
        max_duration_sec = 180.0
        heartbeat_interval_sec = 8.0
        start_time = time.monotonic()

        def worker():
            try:
                for item in stream_research_pipeline(
                    topic_clean,
                    previous_topic=previous_topic,
                    previous_report=previous_report,
                    api_keys=api_keys or None,
                ):
                    ev_queue.put(("item", item))
            except Exception as exc:
                logger.error(f"SSE stream error: {exc}")
                code = "rate_limit" if isinstance(exc, RateLimitError) or is_limit_error(exc) else "pipeline_error"
                ev_queue.put(("error", {"code": code, "detail": str(exc)}))
            finally:
                ev_queue.put(("done", None))

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()

        try:
            while True:
                elapsed = time.monotonic() - start_time
                if elapsed > max_duration_sec:
                    err_data = json.dumps({
                        "detail": "Research timed out while waiting for the LLM provider. Please retry."
                    })
                    yield f"event: error\ndata: {err_data}\n\n"
                    break

                try:
                    kind, payload = ev_queue.get(timeout=heartbeat_interval_sec)
                except queue.Empty:
                    hb_data = json.dumps({"elapsed": int(time.monotonic() - start_time)})
                    yield f"event: heartbeat\ndata: {hb_data}\n\n"
                    continue

                if kind == "item":
                    event_name = payload["event"]
                    data_str = json.dumps(payload["data"])
                    yield f"event: {event_name}\ndata: {data_str}\n\n"
                elif kind == "error":
                    err_payload = payload if isinstance(payload, dict) else {"detail": str(payload)}
                    err_data = json.dumps(err_payload)
                    yield f"event: error\ndata: {err_data}\n\n"
                    break
                elif kind == "done":
                    break
        finally:
            _release_ip_slot(client_ip)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
            "Access-Control-Allow-Headers": "*",
            "Access-Control-Allow-Credentials": "true",
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/research/stream")
def research_stream_get(topic: str, request: Request):
    """Stream real-time research pipeline progress events via GET SSE."""
    topic_clean = topic.strip()
    if not topic_clean:
        raise HTTPException(status_code=422, detail="Topic must not be empty.")
    return _build_sse_response(request, topic_clean)


@app.post("/research/stream")
def research_stream_post(body: ResearchRequest, request: Request):
    """Stream real-time research or context-aware follow-up events via POST SSE."""
    topic_clean = body.topic.strip()
    if not topic_clean:
        raise HTTPException(status_code=422, detail="Topic must not be empty.")
    keys_dict = _extract_api_keys(body.api_keys)
    return _build_sse_response(
        request,
        topic_clean,
        previous_topic=body.previous_topic,
        previous_report=body.previous_report,
        api_keys=keys_dict or None,
    )


if __name__ == "__main__":
    import os
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    logger.info(f"Starting server on 0.0.0.0:{port}")
    uvicorn.run(app, host="0.0.0.0", port=port)
