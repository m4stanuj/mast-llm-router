import asyncio
import os
from contextlib import asynccontextmanager
from secrets import compare_digest

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from httpx import AsyncClient

from .cache import EmbeddedSemanticCache
from .router import LLMRouter, ProviderUnavailableError


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.router_api_key = os.getenv("ROUTER_API_KEY", "").strip()
    cache_enabled = os.getenv("ROUTER_CACHE_ENABLED", "").strip().lower() in ("1", "true")
    app.state.cache = (
        EmbeddedSemanticCache(db_path=None) if app.state.router_api_key and cache_enabled else None
    )
    app.state.router = LLMRouter()
    try:
        timeout = float(os.getenv("ROUTER_TIMEOUT_SECONDS", "25"))
        if not 0 < timeout <= 300:
            raise ValueError
    except ValueError:
        raise ValueError("ROUTER_TIMEOUT_SECONDS must be greater than 0 and at most 300.") from None
    app.state.request_timeout_seconds = timeout
    async with AsyncClient() as client:
        app.state.http_client = client
        yield


app = FastAPI(
    title="mast-llm-router",
    description="Free-tier and local LLM router with optional in-memory caching",
    version="0.1.0",
    lifespan=lifespan
)


@app.get("/health")
def health_check():
    return {"status": "healthy", "service": "mast-llm-router"}


def require_router_key(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(HTTPBearer(auto_error=False)),
) -> None:
    expected_key = getattr(request.app.state, "router_api_key", "")
    if not expected_key:
        raise HTTPException(status_code=503, detail="Router authentication is not configured.")
    if credentials is None or not compare_digest(
        credentials.credentials.encode("utf-8"), expected_key.encode("utf-8")
    ):
        raise HTTPException(
            status_code=401,
            detail="A valid router bearer token is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )


api = APIRouter(prefix="/v1", dependencies=[Depends(require_router_key)])


@api.get("/cache/stats")
async def cache_stats(request: Request):
    """Dedicated cache monitoring endpoint."""
    cache = request.app.state.cache
    stats = cache.stats if cache is not None else {"hits": 0, "misses": 0, "evictions": 0}
    total = stats["hits"] + stats["misses"]
    hit_rate = round(stats["hits"] / total * 100, 1) if total else 0.0
    return {
        "enabled": cache is not None,
        **stats,
        "total_lookups": total,
        "hit_rate_percent": hit_rate,
        "l1_cache_size": len(cache.l1_cache) if cache is not None else 0,
        "max_l1_items": cache.max_l1_items if cache is not None else 0,
        "cache_ttl_seconds": cache.ttl_seconds if cache is not None else 0,
    }


@api.get("/models")
def list_models(request: Request):
    providers = request.app.state.router.providers
    return {
        "object": "list",
        "data": [
            {"id": "auto", "object": "model", "owned_by": "m4st"},
            *(
                {"id": f"{p.name}/{p.default_model}", "object": "model", "owned_by": p.name}
                for p in providers if p.configured
            ),
        ]
    }


@api.get("/providers")
def provider_status(request: Request):
    """Show configured routes and cooldowns without probing providers or returning secrets."""
    providers = []
    for provider in request.app.state.router.providers:
        configured = provider.configured
        cooldown = provider.retry_in_seconds
        providers.append({
            "name": provider.name,
            "model": f"{provider.name}/{provider.default_model}",
            "configured": configured,
            "retry_in_seconds": cooldown if configured else 0,
        })
    return {"providers": providers}


@api.post("/chat/completions")
async def chat_completions(request: Request):
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Expected a JSON object.") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Expected a JSON object.")
    if payload.get("stream") is True:
        raise HTTPException(status_code=400, detail="Streaming completions are unsupported.")

    response_headers = {"Cache-Control": "no-store"}
    cache = request.app.state.cache
    if cache is not None:
        try:
            prompt_hash = cache.generate_hash(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Expected valid JSON values.") from exc
        cached_result = cache.get(prompt_hash)
        if cached_result is not None:
            data, lookup_latency_ms = cached_result
            metadata = {
                **data["_router_metadata"],
                "cached": True,
                "cache_lookup_latency_ms": round(lookup_latency_ms, 3),
            }
            return JSONResponse(
                content={**data, "_router_metadata": metadata}, headers=response_headers
            )

    try:
        data, _, latency_ms = await asyncio.wait_for(
            request.app.state.router.execute_with_fallback(payload, request.app.state.http_client),
            timeout=request.app.state.request_timeout_seconds,
        )
    except asyncio.TimeoutError:
        return JSONResponse(
            content={"error": {
                "message": "The router did not complete the request before its deadline.",
                "type": "gateway_timeout",
                "code": "router_timeout",
            }},
            status_code=504,
            headers=response_headers,
        )
    except ProviderUnavailableError:
        return JSONResponse(
            content={
                "error": {
                    "message": "No inference provider could complete the request.",
                    "type": "service_unavailable",
                    "code": "provider_unavailable",
                },
            },
            status_code=503,
            headers=response_headers,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid completion parameters.") from exc

    response = JSONResponse(content=data, headers=response_headers)
    if cache is not None:
        cache.set(prompt_hash, payload.get("model", "auto"), data, latency_ms)
    return response


app.include_router(api)
