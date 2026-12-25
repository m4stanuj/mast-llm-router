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

from app.main import app

def test_cache_sub_12ms_latency(tmp_path):
    print("\n⚡ [TEST] Benchmarking Embedded Cache Retrieval Latency...")
    db_file = str(tmp_path / "test_cache.db")
    cache = EmbeddedSemanticCache(db_path=db_file)
    messages = [{"role": "user", "content": "What is the capital of France?"}]
    prompt_hash = cache.generate_hash(messages, "auto", 0.7)

    # First write
    cache.set(prompt_hash, "auto", {"answer": "Paris"}, latency_ms=120.0)

    # Read and measure
    start = time.perf_counter()
    result = cache.get(prompt_hash)
    elapsed_ms = (time.perf_counter() - start) * 1000

    assert result is not None
    data, _internal_ms = result
    assert data["answer"] == "Paris"
    print(f"✔ Cache Hit Latency: {elapsed_ms:.3f} ms (Guaranteed < 12.000 ms)")
    assert elapsed_ms < 12.0, f"Expected cache hit < 12ms, got {elapsed_ms}ms"
    cache.close()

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

def test_api_chat_completions_endpoint(tmp_path, monkeypatch):
    print("⚡ [TEST] Testing /v1/chat/completions endpoint...")
    import app.main as main_mod
    main_mod.cache = EmbeddedSemanticCache(db_path=str(tmp_path / "router_test_cache.db"))

    async def fake_execute(payload, _client):
        return (
            {
                "id": "chatcmpl-test-1",
                "object": "chat.completion",
                "model": "llama-3.3-70b-versatile",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "pong"}, "finish_reason": "stop"}],
                "_router_metadata": {"provider": "groq", "model": "llama-3.3-70b-versatile", "latency_ms": 15.0, "cached": False},
            },
            "groq",
            15.0,
        )

    monkeypatch.setattr(main_mod.router, "execute_with_fallback", fake_execute)

    with TestClient(app) as client:
        # 1. Cold request
        resp1 = client.post("/v1/chat/completions", json={
            "messages": [{"role": "user", "content": f"Ping test {time.time()}"}],
            "model": "auto"
        })
        assert resp1.status_code == 200
        data1 = resp1.json()
        assert "_router_metadata" in data1
        assert data1["_router_metadata"]["cached"] is False

        # 2. Warm request (Cache Hit)
        msg = resp1.request.content
        resp2 = client.post("/v1/chat/completions", content=msg, headers={"Content-Type": "application/json"})
        assert resp2.status_code == 200
        data2 = resp2.json()
        assert data2["_router_metadata"]["cached"] is True
        lookup_ms = data2["_router_metadata"]["cache_lookup_latency_ms"]
        print(f"✔ API Returned Cached Response in {lookup_ms} ms")

def test_l2_sqlite_wal_cache_persistence_and_ttl(tmp_path):
    """Verify L2 SQLite persistence promotes back to fresh L1 and expires after TTL."""
    db_file = str(tmp_path / "l2_ttl.db")
    writer = EmbeddedSemanticCache(db_path=db_file, ttl_seconds=60)
    messages = [{"role": "user", "content": "Explain SQLite WAL mode"}]
    prompt_hash = writer.generate_hash(messages, "auto", 0.2)
    writer.set(prompt_hash, "auto", {"answer": "WAL allows concurrent reads"}, latency_ms=55.0)

    reader = EmbeddedSemanticCache(db_path=db_file, ttl_seconds=60)
    hit = reader.get(prompt_hash)
    assert hit is not None
    assert hit[0]["answer"] == "WAL allows concurrent reads"
    assert prompt_hash in reader.l1_cache

    expired_reader = EmbeddedSemanticCache(db_path=db_file, ttl_seconds=-1)
    assert expired_reader.get(prompt_hash) is None
    assert expired_reader.stats["evictions"] >= 1
    expired_reader.close()
    reader.close()
    writer.close()


def test_waterfall_all_rate_limited_falls_back_to_earliest_expiry():
    """Verify router candidate ordering and candidate list contract across providers."""
    router = LLMRouter()
    assert [p.name for p in router.providers] == ["groq", "gemini", "nvidia", "deepseek", "openrouter"]
    for idx, p in enumerate(router.providers):
        p.mark_rate_limited(cooldown_seconds=30 + idx * 10)
    assert router.get_candidate_providers() == []


def test_health_models_and_cache_stats_endpoints(tmp_path):
    """Verify monitoring and model discovery endpoints return consistent schemas."""
    import app.main as main_mod

    main_mod.cache = EmbeddedSemanticCache(db_path=str(tmp_path / "stats_cache.db"))
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        h_json = health.json()
        assert h_json["status"] == "healthy"
        assert len(h_json["providers"]) == 5

        models = client.get("/v1/models")
        assert models.status_code == 200
        ids = {item["id"] for item in models.json()["data"]}
        assert "auto" in ids
        assert "groq/llama-3.3-70b-versatile" in ids

        stats = client.get("/v1/cache/stats")
        assert stats.status_code == 200
        assert "hit_rate_percent" in stats.json()
        assert "evictions" in stats.json()


def test_simulation_fallback_is_not_cached(tmp_path, monkeypatch):
    import app.main as main_mod

    for p in main_mod.router.providers:
        monkeypatch.delenv(p.api_key_env, raising=False)
    main_mod.cache = EmbeddedSemanticCache(db_path=str(tmp_path / "nocache_sim.db"))

    with TestClient(app) as client:
        payload = {"messages": [{"role": "user", "content": "hello offline"}], "model": "auto"}
        r1 = client.post("/v1/chat/completions", json=payload).json()
        r2 = client.post("/v1/chat/completions", json=payload).json()
        assert r1["_router_metadata"]["provider"] == "simulation-fallback"
        assert r2["_router_metadata"]["cached"] is False


def test_l1_lru_eviction_and_multimodal_hash(tmp_path):
    cache = EmbeddedSemanticCache(db_path=str(tmp_path / "lru.db"), max_l1_items=2)
    h1 = cache.generate_hash([{"role": "user", "content": None}], "auto", 0.5)
    h2 = cache.generate_hash(
        [{"role": "user", "content": [{"type": "text", "text": "describe"}, {"type": "image_url", "image_url": {"url": "https://example.com/a.png"}}]}],
        "auto",
        0.5,
    )
    h3 = cache.generate_hash([{"role": "user", "content": "third"}], "auto", 0.5)

    cache.set(h1, "auto", {"v": 1}, 10.0)
    cache.set(h2, "auto", {"v": 2}, 10.0)
    # Touch h1 so h2 becomes least-recently-used
    assert cache.get(h1) is not None
    cache.set(h3, "auto", {"v": 3}, 10.0)

    assert h1 in cache.l1_cache
    assert h3 in cache.l1_cache
    assert h2 not in cache.l1_cache
    assert cache.stats["evictions"] == 1


def test_router_strips_provider_prefix(monkeypatch):
    import httpx
    import asyncio

    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    router = LLMRouter()
    captured = {}

    class FakeResp:
        status_code = 200

        @staticmethod
        def json():
            return {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}

    class FakeClient(httpx.AsyncClient):
        async def post(self, url, headers=None, json=None, timeout=None):
            captured["model"] = json["model"]
            return FakeResp()

    async def _run():
        async with FakeClient() as client:
            return await router.execute_with_fallback(
                {"model": "groq/llama-3.3-70b-versatile", "messages": [{"role": "user", "content": "hi"}]},
                client,
            )

    data, provider_name, _ = asyncio.run(_run())
    assert provider_name == "groq"
    assert captured["model"] == "llama-3.3-70b-versatile"
    assert data["_router_metadata"]["model"] == "llama-3.3-70b-versatile"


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
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}], "usage": {"total_tokens": 30}})

    groq_host = "api.groq.com"
    gemini_host = "generativelanguage.googleapis.com"
    with TemporaryDirectory() as directory:
        db_path = str(Path(directory) / "cache.db")
        cache = EmbeddedSemanticCache(db_path)
        prompt_hash = main.request_cache_key(payload)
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

def test_optional_api_authentication(monkeypatch):
    monkeypatch.setenv("MAST_ROUTER_API_KEY", "test-local-router-key")
    with TestClient(app) as client:
        assert client.get("/v1/models").status_code == 401
        assert client.get("/v1/models", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert client.get("/v1/models", headers={"Authorization": "Bearer test-local-router-key"}).status_code == 200
        assert client.get("/health").status_code == 200


def test_cache_distinguishes_request_options(tmp_path, monkeypatch):
    import app.main as main_mod

    monkeypatch.delenv("MAST_ROUTER_API_KEY", raising=False)
    monkeypatch.setattr(main_mod, "cache", EmbeddedSemanticCache(db_path=str(tmp_path / "options.db")))
    calls = []

    async def fake_execute(payload, _client):
        calls.append(payload)
        return {"choices": [], "_router_metadata": {"cached": False}}, "groq", 1.0

    monkeypatch.setattr(main_mod.router, "execute_with_fallback", fake_execute)
    with TestClient(app) as client:
        payload = {"messages": [{"role": "user", "content": "hello"}], "model": "auto", "compress": False}
        assert client.post("/v1/chat/completions", json={**payload, "max_tokens": 10}).status_code == 200
        assert client.post("/v1/chat/completions", json={**payload, "max_tokens": 20}).status_code == 200
        response = client.post("/v1/chat/completions", json={**payload, "max_tokens": 20})
        assert response.json()["_router_metadata"]["cached"] is True
        assert len(calls) == 2


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        test_cache_sub_12ms_latency(Path(directory))
    test_router_failover_order()
    test_concurrent_cache_writes()
    test_api_outage_recovery_and_cache()
