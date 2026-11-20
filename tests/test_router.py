import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.cache import EmbeddedSemanticCache
from app.main import app


ROUTER_HEADERS = {"Authorization": "Bearer test-router-key"}
CHAT_PATH = "/v1/chat/completions"
PAYLOAD = {"model": "auto", "messages": [{"role": "user", "content": "Fixture prompt"}]}


def completion() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl-fixture",
            "object": "chat.completion",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "Fixture reply"}}],
        },
    )


class RouterTests(unittest.TestCase):
    def setUp(self) -> None:
        env = patch.dict(os.environ, {"ROUTER_API_KEY": "test-router-key", "GROQ_API_KEY": "test-groq-key"})
        env.start()
        self.addCleanup(env.stop)
        for name in (
            "ROUTER_CACHE_ENABLED", "GEMINI_API_KEY", "DEEPSEEK_API_KEY",
            "OLLAMA_HOST", "OLLAMA_MODEL", "GROQ_MODEL", "GEMINI_MODEL", "DEEPSEEK_MODEL",
            "ROUTER_TIMEOUT_SECONDS",
        ):
            os.environ.pop(name, None)

    @contextmanager
    def router_client(self, provider):
        upstream = httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False)
        with patch("app.main.AsyncClient", return_value=upstream), TestClient(app) as client:
            yield client

    def unexpected_provider_call(self, request: httpx.Request) -> None:
        self.fail("This request should stop at the router")

    def test_v1_fails_closed_without_configured_key(self) -> None:
        os.environ.pop("ROUTER_API_KEY")
        os.environ["ROUTER_CACHE_ENABLED"] = "true"
        with self.router_client(self.unexpected_provider_call) as client:
            for method, path in (
                ("POST", CHAT_PATH),
                ("GET", "/v1/models"),
                ("GET", "/v1/cache/stats"),
                ("GET", "/v1/providers"),
            ):
                with self.subTest(path=path):
                    self.assertEqual(client.request(method, path, headers=ROUTER_HEADERS).status_code, 503)
            self.assertIsNone(client.app.state.cache)
            self.assertEqual(client.get("/health").json(), {"status": "healthy", "service": "mast-llm-router"})

    def test_v1_requires_valid_bearer_credentials(self) -> None:
        with self.router_client(self.unexpected_provider_call) as client:
            for method, path in (
                ("POST", CHAT_PATH),
                ("GET", "/v1/models"),
                ("GET", "/v1/cache/stats"),
                ("GET", "/v1/providers"),
            ):
                for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "Basic test-router-key"}):
                    with self.subTest(path=path, headers=headers):
                        response = client.request(method, path, headers=headers)
                        self.assertEqual(response.status_code, 401)
                        self.assertEqual(response.headers["WWW-Authenticate"], "Bearer")
            self.assertEqual(client.get("/v1/models", headers=ROUTER_HEADERS).status_code, 200)

    def test_cache_is_disabled_by_default(self) -> None:
        calls = []

        def provider(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            self.assertEqual(request.headers["Authorization"], "Bearer test-groq-key")
            return completion()

        with self.router_client(provider) as client:
            for _ in range(2):
                response = client.post(CHAT_PATH, headers=ROUTER_HEADERS, json=PAYLOAD)
                self.assertEqual(response.status_code, 200)
                self.assertFalse(response.json()["_router_metadata"]["cached"])
                self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(len(calls), 2)
            stats = client.get("/v1/cache/stats", headers=ROUTER_HEADERS).json()
            self.assertFalse(stats["enabled"])
            self.assertEqual(stats["total_lookups"], 0)

    def test_opt_in_cache_keys_the_complete_request(self) -> None:
        os.environ["ROUTER_CACHE_ENABLED"] = "1"
        calls = []

        def provider(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return completion()

        payload = {
            "model": "auto",
            "messages": [{"role": "user", "content": [{"type": "text", "text": "Fixture prompt "}]}],
            "temperature": 0.701,
            "tools": [{"type": "function", "function": {"name": "fixture"}}],
            "response_format": {"type": "json_object"},
        }
        reordered = {
            **dict(reversed(list(payload.items()))),
            "messages": [{"content": [{"text": "Fixture prompt ", "type": "text"}], "role": "user"}],
        }

        with self.router_client(provider) as client:
            self.assertIsNone(client.app.state.cache.db_path)
            cold_response = client.post(CHAT_PATH, headers=ROUTER_HEADERS, json=payload)
            self.assertEqual(cold_response.status_code, 200)
            self.assertFalse(cold_response.json()["_router_metadata"]["cached"])
            warm_response = client.post(CHAT_PATH, headers=ROUTER_HEADERS, json=reordered)
            self.assertEqual(warm_response.status_code, 200)
            self.assertTrue(warm_response.json()["_router_metadata"]["cached"])
            self.assertEqual(warm_response.json()["_router_metadata"]["provider"], "groq")
            self.assertEqual(len(calls), 1)

            for changed in (
                {"messages": [{"role": "user", "content": [{"type": "text", "text": "Fixture prompt"}]}]},
                {"temperature": 0.702},
                {"tools": [{"type": "function", "function": {"name": "different_fixture"}}]},
                {"response_format": {"type": "text"}},
                {"max_tokens": 12},
            ):
                response = client.post(CHAT_PATH, headers=ROUTER_HEADERS, json={**payload, **changed})
                self.assertEqual(response.status_code, 200)
                self.assertFalse(response.json()["_router_metadata"]["cached"])

            self.assertEqual(len(calls), 6)

        with self.router_client(provider) as client:
            after_restart = client.post(CHAT_PATH, headers=ROUTER_HEADERS, json=payload)
            self.assertFalse(after_restart.json()["_router_metadata"]["cached"])

    def test_rate_limit_falls_through_to_real_provider(self) -> None:
        os.environ["GEMINI_API_KEY"] = "test-gemini-key"
        hosts = []

        def provider(request: httpx.Request) -> httpx.Response:
            hosts.append(request.url.host)
            if request.url.host == "api.groq.com":
                return httpx.Response(429)
            return completion()

        with self.router_client(provider) as client:
            for _ in range(2):
                response = client.post(CHAT_PATH, headers=ROUTER_HEADERS, json=PAYLOAD)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["_router_metadata"]["provider"], "gemini")

        self.assertEqual(
            hosts,
            ["api.groq.com", "generativelanguage.googleapis.com", "generativelanguage.googleapis.com"],
        )

    def test_provider_failure_is_safe_and_never_cached(self) -> None:
        os.environ["ROUTER_CACHE_ENABLED"] = "true"
        responses = iter((
            httpx.Response(200, json={"choices": [{}], "error": "private upstream context"}),
            httpx.Response(401, text="private upstream context"),
            completion(),
        ))

        with self.router_client(lambda request: next(responses)) as client:
            failed = client.post(CHAT_PATH, headers=ROUTER_HEADERS, json=PAYLOAD)
            self.assertEqual(failed.status_code, 503)
            self.assertEqual(failed.json()["error"]["code"], "provider_unavailable")
            self.assertNotIn("private upstream context", failed.text)
            self.assertEqual(client.get("/v1/cache/stats", headers=ROUTER_HEADERS).json()["l1_cache_size"], 0)

            cold = client.post(CHAT_PATH, headers=ROUTER_HEADERS, json=PAYLOAD)
            self.assertEqual(cold.status_code, 200)
            self.assertFalse(cold.json()["_router_metadata"]["cached"])
            warm = client.post(CHAT_PATH, headers=ROUTER_HEADERS, json=PAYLOAD)
            self.assertEqual(warm.status_code, 200)
            self.assertTrue(warm.json()["_router_metadata"]["cached"])

    def test_provider_cooldowns_do_not_trigger_extra_requests(self) -> None:
        os.environ.pop("GROQ_API_KEY")
        calls = []

        def provider(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            raise httpx.ConnectError("Fixture connection failure", request=request)

        with self.router_client(provider) as client:
            for _ in range(2):
                response = client.post(CHAT_PATH, headers=ROUTER_HEADERS, json=PAYLOAD)
                self.assertEqual(response.status_code, 503)

        self.assertEqual([request.url.host for request in calls], ["localhost"])

    def test_model_discovery_lists_configured_routes_and_hides_keys(self) -> None:
        os.environ["GROQ_MODEL"] = "fixture-model"
        with self.router_client(self.unexpected_provider_call) as client:
            models = client.get("/v1/models", headers=ROUTER_HEADERS).json()["data"]
            self.assertEqual([model["id"] for model in models], ["auto", "groq/fixture-model", "ollama/llama3.2"])
            response = client.get("/v1/providers", headers=ROUTER_HEADERS)
            status = {item["name"]: item for item in response.json()["providers"]}
            self.assertTrue(status["groq"]["configured"])
            self.assertFalse(status["gemini"]["configured"])
            self.assertNotIn("test-groq-key", response.text)

    def test_qualified_model_uses_only_its_provider(self) -> None:
        os.environ["GEMINI_API_KEY"] = "test-gemini-key"
        calls = []

        def provider(request: httpx.Request) -> httpx.Response:
            calls.append((request.url.host, json.loads(request.content)["model"]))
            return httpx.Response(429)

        with self.router_client(provider) as client:
            payload = {**PAYLOAD, "model": "gemini/fixture-model"}
            response = client.post(CHAT_PATH, headers=ROUTER_HEADERS, json=payload)
            self.assertEqual(response.status_code, 503)
            status = client.get("/v1/providers", headers=ROUTER_HEADERS).json()["providers"]
            self.assertGreater(next(item for item in status if item["name"] == "gemini")["retry_in_seconds"], 0)

        self.assertEqual(calls, [("generativelanguage.googleapis.com", "fixture-model")])

    def test_ollama_host_is_used_as_address(self) -> None:
        os.environ["OLLAMA_HOST"] = "127.0.0.1:11435"

        def provider(request: httpx.Request) -> httpx.Response:
            self.assertEqual(str(request.url), "http://127.0.0.1:11435/v1/chat/completions")
            self.assertEqual(request.headers["Authorization"], "Bearer ollama")
            self.assertEqual(json.loads(request.content)["model"], "library/fixture:latest")
            return completion()

        with self.router_client(provider) as client:
            payload = {**PAYLOAD, "model": "ollama/library/fixture:latest"}
            self.assertEqual(client.post(CHAT_PATH, headers=ROUTER_HEADERS, json=payload).status_code, 200)

    def test_cache_sub_12ms_latency(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            cache = EmbeddedSemanticCache(db_path=str(Path(directory) / "cache.db"))
            prompt_hash = cache.generate_hash(PAYLOAD)
            cache.set(prompt_hash, "auto", {"answer": "Fixture reply"}, latency_ms=120.0)
            start = time.perf_counter()
            result = cache.get(prompt_hash)
            elapsed_ms = (time.perf_counter() - start) * 1000
            self.assertIsNotNone(result)
            self.assertEqual(result[0], {"answer": "Fixture reply"})
            self.assertLess(elapsed_ms, 12.0)


    def test_request_deadline_cancels_hanging_provider_and_does_not_cache(self) -> None:
        os.environ["ROUTER_TIMEOUT_SECONDS"] = "0.05"
        os.environ["ROUTER_CACHE_ENABLED"] = "true"
        cancelled = []

        async def provider(request: httpx.Request) -> httpx.Response:
            try:
                await asyncio.sleep(10)
            finally:
                cancelled.append(request.url.host)
            return completion()

        with self.router_client(provider) as client:
            response = client.post(CHAT_PATH, headers=ROUTER_HEADERS, json=PAYLOAD)
            self.assertEqual(response.status_code, 504)
            self.assertEqual(response.json()["error"]["code"], "router_timeout")
            self.assertEqual(client.get("/v1/cache/stats", headers=ROUTER_HEADERS).json()["l1_cache_size"], 0)
        self.assertEqual(cancelled, ["api.groq.com"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
