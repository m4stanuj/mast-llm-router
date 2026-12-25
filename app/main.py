import hashlib
import hmac
import json
import os
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .cache import EmbeddedSemanticCache
from .compressor import compress_messages
from .router import LLMRouter

# Module-level state
cache = EmbeddedSemanticCache(db_path=os.path.join(os.path.dirname(__file__), "..", "cache.db"))
router = LLMRouter()
http_client: httpx.AsyncClient = None
_start_time: float = 0.0
_request_count: int = 0
_saved_chars_total: int = 0

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Modern lifespan handler (replaces deprecated on_event)."""
    global http_client, _start_time
    http_client = httpx.AsyncClient()
    _start_time = time.time()
    cache.open()
    try:
        yield
    finally:
        cache.close()
        await http_client.aclose()

app = FastAPI(
    title="mast-llm-router",
    description="Task-Aware Free-Tier & Local LLM Router with Sub-12ms Embedded Caching",
    version="0.1.0",
    lifespan=lifespan
)

@app.middleware("http")
async def protect_api(request: Request, call_next):
    """Optional shared bearer token for trusted single-tenant deployments."""
    key = os.environ.get("MAST_ROUTER_API_KEY", "")
    if key and request.url.path.startswith("/v1/"):
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(
            token.encode("utf-8"), key.encode("utf-8")
        ):
            return JSONResponse(
                status_code=401,
                content={"detail": "Unauthorized"},
                headers={"WWW-Authenticate": "Bearer"},
            )
    return await call_next(request)


def request_cache_key(payload):
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(("request-v2:" + canonical).encode("utf-8")).hexdigest()


@app.get("/health")
def health_check():
    uptime_seconds = round(time.time() - _start_time, 1) if _start_time else 0
    return {
        "status": "healthy",
        "service": "mast-llm-router",
        "version": "0.1.0",
        "uptime_seconds": uptime_seconds,
        "total_requests": _request_count,
        "saved_chars_total": _saved_chars_total,
        "cache_stats": cache.stats,
        "providers": [
            {"name": p.name, "available": p.is_available, "priority": p.priority}
            for p in router.providers
        ]
    }

@app.get("/v1/cache/stats")
def cache_stats():
    """Dedicated cache monitoring endpoint."""
    total = cache.stats["hits"] + cache.stats["misses"]
    hit_rate = round((cache.stats["hits"] / total * 100), 1) if total > 0 else 0.0
    return {
        "hits": cache.stats["hits"],
        "misses": cache.stats["misses"],
        "evictions": cache.stats["evictions"],
        "total_lookups": total,
        "hit_rate_percent": hit_rate,
        "l1_cache_size": len(cache.l1_cache),
        "max_l1_items": cache.max_l1_items,
        "cache_ttl_seconds": cache.ttl_seconds
    }

@app.get("/v1/models")
def list_models():
    return {
        "object": "list",
        "data": [{"id": "auto", "object": "model", "owned_by": "m4st"}]
        + [
            {"id": f"{p.name}/{p.default_model}", "object": "model", "owned_by": p.name}
            for p in router.providers
        ],
    }

@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    global _request_count, _saved_chars_total
    _request_count += 1

    payload = await request.json()
    raw_messages = payload.get("messages", [])
    model = payload.get("model", "auto")
    should_compress = payload.get("compress", True) and request.headers.get("x-router-compress", "true").lower() != "false"

    if should_compress and isinstance(raw_messages, list):
        messages, saved_chars = compress_messages(raw_messages)
        _saved_chars_total += saved_chars
        payload = {**payload, "messages": messages}
    else:
        messages = raw_messages
        saved_chars = 0

    # 1. Check Sub-12ms Embedded Cache
    prompt_hash = request_cache_key(payload)
    cached_result = cache.get(prompt_hash)

    if cached_result:
        data, lookup_latency_ms = cached_result
        # Inject cache hit metadata
        response_copy = data.copy()
        response_copy["_router_metadata"] = {
            **data.get("_router_metadata", {}),
            "cached": True,
            "cache_lookup_latency_ms": round(lookup_latency_ms, 3),
            "cost_saved_usd": None,
            "compressed_saved_chars": saved_chars,
        }
        return JSONResponse(content=response_copy, headers={"X-Router-Saved-Chars": str(saved_chars)})

    # 2. Cache Miss: Execute Router with Waterfall Failover
    data, provider_name, latency_ms = await router.execute_with_fallback(payload, http_client)

    # 3. Store into Cache for future requests (never cache simulation fallbacks)
    if provider_name != "simulation-fallback":
        cache.set(prompt_hash, model, data, latency_ms)

    return JSONResponse(content=data, headers={"X-Router-Saved-Chars": str(saved_chars)})
