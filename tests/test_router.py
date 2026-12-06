import os
import sys
import time
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import httpx
from fastapi.testclient import TestClient

# Add project root to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.cache import EmbeddedSemanticCache
from app.router import LLMRouter
from app import main

def test_cache_sub_12ms_latency():
    print("\n⚡ [TEST] Benchmarking Embedded Cache Retrieval Latency...")
    with TemporaryDirectory() as directory:
        with closing(EmbeddedSemanticCache(str(Path(directory) / "cache.db"))) as cache:
            check_cache_latency(cache)


def check_cache_latency(cache):
    messages = [{"role": "user", "content": "What is the capital of France?"}]
    prompt_hash = cache.generate_hash(messages, "auto", 0.7)

    # First write
    cache.set(prompt_hash, "auto", {"answer": "Paris"}, latency_ms=120.0)

    # Read and measure
    start = time.perf_counter()
    result = cache.get(prompt_hash)
    elapsed_ms = (time.perf_counter() - start) * 1000

    assert result is not None
    data, internal_ms = result
    assert data["answer"] == "Paris"
    print(f"✔ Cache Hit Latency: {elapsed_ms:.3f} ms (Guaranteed < 12.000 ms)")
    assert elapsed_ms < 12.0, f"Expected cache hit < 12ms, got {elapsed_ms}ms"

def test_router_failover_order():
    print("⚡ [TEST] Verifying Provider Failover Order & Rate Limit Handling...")
    router = LLMRouter()
    initial_candidates = [p.name for p in router.get_candidate_providers()]
    assert initial_candidates[0] == "groq"

    # Simulate Groq 429 rate limit
    groq = next(p for p in router.providers if p.name == "groq")
    groq.mark_rate_limited(cooldown_seconds=30)

    updated_candidates = [p.name for p in router.get_candidate_providers()]
    assert updated_candidates[0] == "gemini", "Should fallback to Gemini when Groq is rate-limited"
    print("✔ Auto-failover successfully bypassed 429 rate-limited provider.")

def test_concurrent_cache_writes():
    with TemporaryDirectory() as directory:
        db_path = str(Path(directory) / "cache.db")
        with closing(EmbeddedSemanticCache(db_path, max_l1_items=4)) as cache:
            def record(key):
                cache.set(str(key), "auto", {"value": key}, 1.0)
                assert cache.get(str(key))[0] == {"value": key}

            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(record, range(32)))

        with closing(EmbeddedSemanticCache(db_path)) as reopened:
            assert [reopened.get(str(key))[0]["value"] for key in range(32)] == list(range(32))


def test_api_outage_recovery_and_cache():
    router = LLMRouter()
    payload = {"messages": [{"role": "user", "content": "Ping"}], "model": "auto"}
    clock = SimpleNamespace(now=1000, perf_counter=time.perf_counter)
    clock.time = lambda: clock.now
    healthy = set()
    calls = []

    def respond(request):
        host = request.url.host
        calls.append(host)
        if host not in healthy:
            return httpx.Response(503)
        return httpx.Response(200, json={"choices": [], "usage": {"total_tokens": 30}})

    groq_host = "api.groq.com"
    gemini_host = "generativelanguage.googleapis.com"
    with TemporaryDirectory() as directory:
        db_path = str(Path(directory) / "cache.db")
        cache = EmbeddedSemanticCache(db_path)
        prompt_hash = cache.generate_hash(payload["messages"], "auto")
        old_simulation = {"_router_metadata": {"provider": "simulation-fallback"}}
        with sqlite3.connect(db_path) as connection:
            connection.execute(
                "INSERT INTO prompt_cache VALUES (?, ?, ?, ?, ?)",
                (prompt_hash, "auto", json.dumps(old_simulation), time.time(), 1),
            )
        connection.close()
        upstream = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        with (
            patch.object(main, "cache", cache),
            patch.object(main, "router", router),
            patch("app.router.time", clock),
            patch.dict(os.environ, {"GROQ_API_KEY": "test", "GEMINI_API_KEY": "test"}, clear=True),
            patch.object(main.httpx, "AsyncClient", return_value=upstream),
            TestClient(main.app) as client,
        ):
            outage = client.post("/v1/chat/completions", json=payload)
            assert outage.status_code == 200
            assert outage.json()["_router_metadata"]["provider"] == "simulation-fallback"
            assert outage.json()["_router_metadata"]["cached"] is False
            assert calls == [groq_host, gemini_host]
            assert cache.get(prompt_hash) is None

            healthy.add(gemini_host)
            clock.now += 61
            live = client.post("/v1/chat/completions", json=payload).json()
            assert live["_router_metadata"]["provider"] == "gemini"
            assert live["_router_metadata"]["cached"] is False
            assert calls[-2:] == [groq_host, gemini_host]

            for storage in (nullcontext(cache), closing(EmbeddedSemanticCache(db_path))):
                with storage as active_cache, patch.object(main, "cache", active_cache):
                    cached = client.post("/v1/chat/completions", json=payload).json()
                metadata = cached["_router_metadata"]
                assert metadata["cached"] is True
                for key in ("provider", "model", "latency_ms"):
                    assert metadata[key] == live["_router_metadata"][key]
                assert metadata["cost_saved_usd"] is None
                assert len(calls) == 4

            healthy.add(groq_host)
            clock.now += 61
            fresh = client.post("/v1/chat/completions", json={**payload, "temperature": 0.1}).json()
            assert fresh["_router_metadata"]["provider"] == "groq"
            assert calls[-1] == groq_host

if __name__ == "__main__":
    test_cache_sub_12ms_latency()
    test_router_failover_order()
    test_concurrent_cache_writes()
    test_api_outage_recovery_and_cache()
    print("\n🎉 ALL MAST-LLM-ROUTER TESTS PASSED PERFECTLY!\n")
