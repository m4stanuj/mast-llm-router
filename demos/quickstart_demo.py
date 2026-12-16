#!/usr/bin/env python3
"""Offline quickstart demo for mast-llm-router using FastAPI TestClient."""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app.main as main_mod  # noqa: E402
from app.cache import EmbeddedSemanticCache  # noqa: E402


def run_demo() -> None:
    print("=" * 60)
    print("  mast-llm-router Offline Quickstart Demo")
    print("=" * 60)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        db_path = os.path.join(tmpdir, "demo_cache.db")
        main_mod.cache = EmbeddedSemanticCache(db_path=db_path, max_l1_items=64, ttl_seconds=3600)

        async def fake_execute(payload, _client):
            return (
                {
                    "id": f"chatcmpl-demo-{int(time.time())}",
                    "object": "chat.completion",
                    "created": int(time.time()),
                    "model": "llama-3.3-70b-versatile",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "Waterfall routing + L1/L2 caching keeps agent loops fast.",
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "_router_metadata": {
                        "provider": "groq",
                        "model": payload.get("model", "auto"),
                        "latency_ms": 42.5,
                        "cached": False,
                    },
                },
                "groq",
                42.5,
            )

        original_execute = main_mod.router.execute_with_fallback
        main_mod.router.execute_with_fallback = AsyncMock(side_effect=fake_execute)

        request_body = {
            "model": "groq/llama-3.3-70b-versatile",
            "messages": [
                {"role": "system", "content": "You are a concise engineering assistant."},
                {"role": "system", "content": "You are a concise engineering assistant."},
                {"role": "user", "content": "Summarize why L1/L2 caching helps AI agents."},
            ],
        }

        try:
            with TestClient(main_mod.app) as client:
                # 1. Cold request (prompt compression + cache miss -> upstream)
                resp1 = client.post("/v1/chat/completions", json=request_body)
                data1 = resp1.json()
                saved_chars = resp1.headers.get("X-Router-Saved-Chars", "0")
                print(f"[1/4] Cold /v1/chat/completions -> status={resp1.status_code}")
                print(f"      compressed_saved_chars={saved_chars}, cached={data1['_router_metadata']['cached']}")

                # 2. Warm request (L1 in-memory cache hit)
                resp2 = client.post("/v1/chat/completions", json=request_body)
                data2 = resp2.json()
                print(f"[2/4] Warm L1 Cache Hit -> cached={data2['_router_metadata']['cached']}, "
                      f"latency={data2['_router_metadata']['cache_lookup_latency_ms']} ms")

                # 3. Simulated restart (fresh L1, warm L2 SQLite WAL)
                main_mod.cache = EmbeddedSemanticCache(db_path=db_path, max_l1_items=64, ttl_seconds=3600)
                resp3 = client.post("/v1/chat/completions", json=request_body)
                data3 = resp3.json()
                print(f"[3/4] L2 SQLite WAL Hit (promoted to L1) -> cached={data3['_router_metadata']['cached']}, "
                      f"latency={data3['_router_metadata']['cache_lookup_latency_ms']} ms")

                # 4. Cache stats
                stats = client.get("/v1/cache/stats").json()
                print(f"[4/4] /v1/cache/stats -> {stats}")
        finally:
            main_mod.router.execute_with_fallback = original_execute

    print("\nOffline demo complete! Temp SQLite cache cleaned up automatically.")


if __name__ == "__main__":
    run_demo()
