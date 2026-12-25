"""Run mock-only provider conformance probes against the original MAST router.

Run from the repository root: python demos/provider_conformance.py
Use --strict to exit nonzero for contract differences. No live API calls.
The cache-write and HTTP-status paths are not exercised by this router-level probe.
"""
import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.router import LLMRouter, ProviderConfig  # noqa: E402


def usable_response(data):
    """Proposed structural check; does not authorize or execute tool calls."""
    if not isinstance(data, dict):
        return False
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return False
    for choice in choices:
        if not isinstance(choice, dict):
            return False
        message = choice.get("message")
        if not isinstance(message, dict):
            return False
        text = message.get("content")
        refusal = message.get("refusal")
        calls = message.get("tool_calls")
        valid_calls = (
            isinstance(calls, list)
            and bool(calls)
            and all(
                isinstance(call, dict)
                and isinstance(call.get("function"), dict)
                and isinstance(call["function"].get("name"), str)
                and bool(call["function"]["name"])
                and isinstance(call["function"].get("arguments"), str)
                for call in calls
            )
        )
        if calls is not None and calls != [] and not valid_calls:
            return False
        if not (
            (isinstance(text, str) and bool(text.strip()))
            or (isinstance(refusal, str) and bool(refusal.strip()))
            or valid_calls
        ):
            return False
    return True


async def observe(case):
    router = LLMRouter()
    attempts = case["attempts"]
    router.providers = [
        ProviderConfig(
            f"mock-{i}", f"https://provider-{i}.invalid/v1",
            f"MAST_CONFORMANCE_KEY_{i}", "fixture-model", i,
        )
        for i in range(1, len(attempts) + 1)
    ]
    env = {p.api_key_env: "synthetic-only" for p in router.providers}
    seen = []

    def handler(request):
        index = len(seen)
        if index >= len(attempts):
            raise AssertionError("Unexpected extra provider call")
        if request.url.host != f"provider-{index + 1}.invalid":
            raise AssertionError("Unexpected provider order")
        seen.append(request.url.host)
        spec = attempts[index]
        if spec.get("transport_error") == "timeout":
            raise httpx.ReadTimeout("synthetic timeout", request=request)
        return httpx.Response(
            spec["status"], json=spec["json"], headers=spec.get("headers", {})
        )

    with patch.dict(os.environ, env), patch("app.router.time.time", return_value=1000):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            data, provider, _ = await router.execute_with_fallback(
                {"model": "auto", "messages": [{"role": "user", "content": "fixture"}]},
                client,
            )
    live = provider != "simulation-fallback"
    usable = live and usable_response(data)
    expected = case["expected"]
    observed = {
        "usable": usable,
        "provider_attempts": len(seen),
        # Mirrors upstream's current cache admission condition, not a cache-write test.
        "cache_eligible": live,
    }
    if "cache_attempt" in expected:
        observed["cache_attempt"] = int(provider.split("-")[-1]) if live else None
    if "cooldown_seconds" in expected:
        observed["cooldown_seconds"] = router.providers[0].rate_limited_until - 1000
    differences = {
        key: {"expected": expected[key], "observed": val}
        for key, val in observed.items()
        if val != expected[key]
    }
    return {
        "id": case["id"],
        "provider": provider,
        "observed": observed,
        "differences": differences,
        "not_measured": sorted(set(expected) - set(observed)),
    }


async def run_all():
    fixture = ROOT / "tests" / "fixtures" / "provider_conformance_v1.json"
    cases = json.loads(fixture.read_text(encoding="utf-8"))["cases"]
    return [await observe(case) for case in cases]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    results = asyncio.run(run_all())
    report = {
        "scope": "mock router-level observations; no actual cache writes or HTTP status",
        "cases": results,
        "matching_measured_fields": sum(not row["differences"] for row in results),
        "cases_with_differences": sum(bool(row["differences"]) for row in results),
    }
    print(json.dumps(report, indent=2))
    return int(args.strict and bool(report["cases_with_differences"]))


if __name__ == "__main__":
    raise SystemExit(main())
