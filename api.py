"""HTTP entry point. Both response formats run the same research workflow."""

import json
import logging
import queue
import threading
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from backend import limits
from backend.config import ALLOWED_ORIGINS, PROVIDER_PRIORITY
from backend.providers import is_limit_error
from backend.research import run_research_pipeline, stream_research_pipeline

logging.basicConfig(level=logging.INFO)

app = FastAPI(
    title="Astera API",
    version="1.0.0",
    docs_url="/docs",
    redoc_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_origin_regex=r"https://.*\.vercel\.app",
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


@app.get("/")
@app.get("/health")
def health_check():
    """Health check endpoint for Render & infrastructure deployment."""
    return {"status": "ok", "service": "Astera Backend", "version": "1.0.0"}


class CustomApiKeys(BaseModel):
    tavily: str | None = None
    groq: str | None = None
    gemini: str | None = None
    mistral: str | None = None
    openrouter: str | None = None


class ResearchRequest(BaseModel):
    topic: str
    previous_topic: str | None = None
    previous_report: str | None = None
    api_keys: CustomApiKeys | None = None


class ResearchResponse(BaseModel):
    topic: str
    search_results: str
    scraped_content: str
    report: str
    feedback: str


def prepare_request(body: ResearchRequest, request: Request) -> tuple[str, dict]:
    topic = body.topic.strip()
    if not topic:
        raise HTTPException(status_code=422, detail="Topic must not be empty.")

    raw = body.api_keys.model_dump(exclude_none=True) if body.api_keys else {}
    keys = {name: value.strip() for name, value in raw.items() if value.strip()}
    options = {
        "topic": topic,
        "previous_topic": body.previous_topic,
        "previous_report": body.previous_report,
        "api_keys": keys,
    }
    ip = limits.client_ip(request)
    own_keys = "tavily" in keys and any(name in keys for name in PROVIDER_PRIORITY)
    limits.acquire(ip, bypass_quota=own_keys)
    return ip, options


@app.post("/research", response_model=ResearchResponse)
def research(body: ResearchRequest, request: Request):
    ip, options = prepare_request(body, request)
    try:
        return run_research_pipeline(**options)
    except Exception as error:
        raise HTTPException(
            status_code=429 if is_limit_error(error) else 500, detail=str(error)
        ) from error
    finally:
        limits.release(ip)


def stream_events(options: dict):
    # Keep sending heartbeats while the worker waits for search and model calls.
    events = queue.Queue()

    def worker():
        try:
            for item in stream_research_pipeline(**options):
                events.put(item)
        except Exception as error:  # noqa: BLE001 - send worker failures to the stream client
            code = "rate_limit" if is_limit_error(error) else "pipeline_error"
            events.put({"event": "error", "data": {"code": code, "detail": str(error)}})
        finally:
            events.put(None)

    started = time.monotonic()
    threading.Thread(target=worker, daemon=True).start()
    while True:
        remaining = 180 - (time.monotonic() - started)
        if remaining <= 0:
            yield 'event: error\ndata: {"detail":"Research timed out. Please retry."}\n\n'
            return
        try:
            item = events.get(timeout=min(8, remaining))
        except queue.Empty:
            item = {"event": "heartbeat", "data": {"elapsed": int(time.monotonic() - started)}}
        if item is None:
            return
        yield f"event: {item['event']}\ndata: {json.dumps(item['data'])}\n\n"


@app.post("/research/stream")
def research_stream_post(body: ResearchRequest, request: Request):
    ip, options = prepare_request(body, request)

    def generate():
        try:
            yield from stream_events(options)
        finally:
            limits.release(ip)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@app.get("/research/stream")
def research_stream_get(topic: str, request: Request):
    return research_stream_post(ResearchRequest(topic=topic), request)


if __name__ == "__main__":
    import os

    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
