import os
import time
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import httpx
from .cache import EmbeddedSemanticCache
from .router import LLMRouter

app = FastAPI(
    title="mast-llm-router",
    description="Task-Aware Free-Tier & Local LLM Router with Sub-12ms Embedded Caching",
    version="0.1.0"
)

cache = EmbeddedSemanticCache(db_path=os.path.join(os.path.dirname(__file__), "..", "cache.db"))
router = LLMRouter()
http_client = httpx.AsyncClient()

@app.on_event("shutdown")
async def shutdown_event():
    await http_client.aclose()

@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "service": "mast-llm-router",
        "cache_stats": cache.stats,
        "providers": [
            {"name": p.name, "available": p.is_available, "priority": p.priority}
            for p in router.providers
        ]
    }

@app.get("/v1/models")
def list_models():
    return {
        "object": "list",
        "data": [
            {"id": "auto", "object": "model", "owned_by": "m4st"},
            {"id": "groq/llama-3.3-70b-versatile", "object": "model", "owned_by": "groq"},
            {"id": "gemini/gemini-1.5-flash", "object": "model", "owned_by": "google"},
            {"id": "deepseek/deepseek-chat", "object": "model", "owned_by": "deepseek"},
            {"id": "ollama/llama3.2", "object": "model", "owned_by": "local"}
        ]
    }

@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    payload = await request.json()
    messages = payload.get("messages", [])
    model = payload.get("model", "auto")
    temperature = payload.get("temperature", 0.7)

    # 1. Check Sub-12ms Embedded Cache
    prompt_hash = cache.generate_hash(messages, model, temperature)
    cached_result = cache.get(prompt_hash)

    if cached_result:
        data, lookup_latency_ms = cached_result
        # Inject cache hit metadata
        response_copy = data.copy()
        response_copy["_router_metadata"] = {
            "cached": True,
            "cache_lookup_latency_ms": round(lookup_latency_ms, 3),
            "cost_saved_usd": 0.03
        }
        return JSONResponse(content=response_copy)

    # 2. Cache Miss: Execute Router with Waterfall Failover
    data, provider, latency_ms = await router.execute_with_fallback(payload, http_client)

    # 3. Store into Cache for future requests
    cache.set(prompt_hash, model, data, latency_ms)

    return JSONResponse(content=data)
