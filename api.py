"""Production-ready FastAPI application for Astera backend.

Exposes JSON API, SSE progress stream, health check, and dynamic production CORS.
"""

import json
import logging
import queue
import re
import threading
import time
from typing import Dict, Optional, Set
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel
from config import ALLOWED_ORIGINS, RATE_LIMIT_COOLDOWN_SEC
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


# Per-IP concurrency guard and cooldown for free-tier protection
_RATE_LOCK = threading.Lock()
_ACTIVE_IPS: Set[str] = set()
_LAST_REQUEST_AT: Dict[str, float] = {}


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _acquire_ip_slot(ip: str) -> None:
    now = time.monotonic()
    with _RATE_LOCK:
        if ip in _ACTIVE_IPS:
            raise HTTPException(
                status_code=429,
                detail="A research request is already running. Please wait for it to finish.",
            )
        last_at = _LAST_REQUEST_AT.get(ip, 0.0)
        remaining = RATE_LIMIT_COOLDOWN_SEC - (now - last_at)
        if remaining > 0:
            raise HTTPException(
                status_code=429,
                detail=f"Please wait {int(remaining) + 1}s before starting another request.",
            )
        _ACTIVE_IPS.add(ip)
        _LAST_REQUEST_AT[ip] = now


def _release_ip_slot(ip: str) -> None:
    with _RATE_LOCK:
        _ACTIVE_IPS.discard(ip)


class ResearchRequest(BaseModel):
    topic: str
    previous_topic: Optional[str] = None
    previous_report: Optional[str] = None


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
    _acquire_ip_slot(client_ip)
    logger.info(f"API: Starting synchronous research pipeline for topic='{topic}'")
    try:
        result = run_research_pipeline(
            topic,
            previous_topic=request.previous_topic,
            previous_report=request.previous_report,
        )
        return ResearchResponse(**result)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Pipeline error: {exc}")
        raise HTTPException(status_code=500, detail=f"Research pipeline failed: {str(exc)}")
    finally:
        _release_ip_slot(client_ip)


def _build_sse_response(
    request: Request,
    topic_clean: str,
    previous_topic: Optional[str] = None,
    previous_report: Optional[str] = None,
) -> StreamingResponse:
    """Create SSE StreamingResponse with keepalive heartbeats, timeout guard, and IP slot release."""
    client_ip = _get_client_ip(request)
    _acquire_ip_slot(client_ip)
    origin = get_cors_origin(request)
    logger.info(
        f"API: Starting SSE stream for topic='{topic_clean}' "
        f"(has_followup_context={bool(previous_report)})"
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
                ):
                    ev_queue.put(("item", item))
            except Exception as exc:
                logger.error(f"SSE stream error: {exc}")
                ev_queue.put(("error", str(exc)))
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
                    err_data = json.dumps({"detail": payload})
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
    return _build_sse_response(
        request,
        topic_clean,
        previous_topic=body.previous_topic,
        previous_report=body.previous_report,
    )


if __name__ == "__main__":
    import os
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    logger.info(f"Starting server on 0.0.0.0:{port}")
    uvicorn.run(app, host="0.0.0.0", port=port)
