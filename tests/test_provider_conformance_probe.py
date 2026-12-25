"""Require all measured provider behaviors to match the shared fixtures."""
import json
import asyncio

from demos.provider_conformance import run_all, usable_response


def test_probe_runs_all_synthetic_cases():
    rows = asyncio.run(run_all())
    assert len(rows) == 8
    assert len({row["id"] for row in rows}) == 8
    assert all(row["observed"]["provider_attempts"] > 0 for row in rows)
    assert not [row for row in rows if row["differences"]]
    by_id = {row["id"]: row for row in rows}
    assert "live_mode_status" in by_id["all_unavailable"]["not_measured"]


def test_structural_validator_accepts_text_and_refusal():
    for message in ({"content": "ok"}, {"refusal": "cannot comply"}):
        assert usable_response({"choices": [{"message": message}]})


def test_structural_validator_rejects_empty_and_wrong_argument_type():
    assert not usable_response({"choices": []})
    assert not usable_response({"choices": [{"message": {
        "content": None,
        "tool_calls": [{"function": {"name": "demo", "arguments": {}}}],
    }}]})


def test_retry_after_formats_and_bounds():
    from unittest.mock import patch
    from app.router import retry_delay

    with patch("app.router.time.time", return_value=0):
        assert retry_delay("Thu, 01 Jan 1970 00:02:00 GMT") == 120
    assert retry_delay("invalid") == 60
    assert retry_delay("0") == 0
    assert retry_delay("9" * 5000) == 3600


def test_cooling_providers_are_not_retried():
    from unittest.mock import patch
    from app.router import LLMRouter

    router = LLMRouter()
    for provider in router.providers:
        provider.mark_rate_limited()
    with patch.dict("os.environ", {p.api_key_env: "fake" for p in router.providers}):
        _, name, _ = asyncio.run(router.execute_with_fallback({}, None))
        assert name == "simulation-fallback"


def test_invalid_completion_never_enters_sqlite_or_memory(tmp_path):
    from unittest.mock import patch

    import httpx
    from fastapi.testclient import TestClient

    import app.main as main
    from app.cache import EmbeddedSemanticCache
    from app.router import LLMRouter

    router = LLMRouter()
    router.providers = router.providers[:1]
    cache = EmbeddedSemanticCache(str(tmp_path / "responses.db"))
    responses = iter([None, {"choices": [{"message": {"content": "ok"}}]}])

    async def fake_post(*args, **kwargs):
        return httpx.Response(200, content=json.dumps(next(responses)))

    payload = {"messages": [{"role": "user", "content": "synthetic"}]}
    with patch.dict("os.environ", {router.providers[0].api_key_env: "fake"}), \
            patch.object(main, "router", router), patch.object(main, "cache", cache), \
            TestClient(main.app) as client, patch.object(main.http_client, "post", fake_post):
        def send():
            return client.post("/v1/chat/completions", json=payload).json()

        assert send()["_router_metadata"]["provider"] == "simulation-fallback"
        assert send()["choices"][0]["message"]["content"] == "ok"
        assert send()["_router_metadata"]["cached"]
        cache.l1_cache.clear()
        assert send()["_router_metadata"]["cached"]


def test_empty_tool_list_still_requires_text_or_refusal():
    from app.router import usable_response as accepts

    for validate in (usable_response, accepts):
        for message, expected in [
            ({"content": "ok", "tool_calls": []}, True),
            ({"refusal": "declined", "tool_calls": []}, True),
            ({"content": " ", "tool_calls": []}, False),
            ({"content": "ok", "tool_calls": {}}, False),
        ]:
            assert validate({"choices": [{"message": message}]}) is expected
