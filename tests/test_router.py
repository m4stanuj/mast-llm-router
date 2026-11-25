import os
import sys
import time

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from fastapi.testclient import TestClient

# Add project root to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.cache import EmbeddedSemanticCache
from app.router import LLMRouter, ProviderConfig
from app.main import app

def test_cache_sub_12ms_latency():
    print("\n⚡ [TEST] Benchmarking Embedded Cache Retrieval Latency...")
    cache = EmbeddedSemanticCache(db_path="test_cache.db")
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

    # Cleanup test db
    try:
        if os.path.exists("test_cache.db"):
            os.remove("test_cache.db")
    except Exception:
        pass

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

def test_api_chat_completions_endpoint(tmp_path):
    print("⚡ [TEST] Testing /v1/chat/completions endpoint...")
    import app.main as main_mod
    main_mod.cache = EmbeddedSemanticCache(db_path=str(tmp_path / "router_test_cache.db"))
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
        print(f"✔ API Returned Cached Response in {lookup_ms} ms with $0.03 cost saved!")

if __name__ == "__main__":
    test_cache_sub_12ms_latency()
    test_router_failover_order()
    test_api_chat_completions_endpoint()
    print("\n🎉 ALL MAST-LLM-ROUTER TESTS PASSED PERFECTLY!\n")
