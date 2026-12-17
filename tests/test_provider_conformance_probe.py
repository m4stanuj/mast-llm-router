"""Smoke coverage for the collaborative probe; strict conformance is opt-in."""
import asyncio

from demos.provider_conformance import run_all, usable_response


def test_probe_runs_all_synthetic_cases():
    rows = asyncio.run(run_all())
    assert len(rows) == 8
    assert len({row["id"] for row in rows}) == 8
    assert all(row["observed"]["provider_attempts"] > 0 for row in rows)
    assert all(isinstance(row["differences"], dict) for row in rows)
    # These scenarios already have clear expected behavior upstream.
    by_id = {row["id"]: row for row in rows}
    for case in ("text_success", "tool_only_success", "timeout_then_success"):
        assert not by_id[case]["differences"]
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
