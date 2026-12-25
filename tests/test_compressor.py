import os
import sys

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.cache import EmbeddedSemanticCache
from app.compressor import compress_messages
from app.main import app


def test_compress_deduplicates_repeated_system_and_collapses_logs():
    repeated_sys = "You are a strict Python reviewer. " * 8
    repeated_log = "\n".join(["INFO waiting for upstream worker"] * 12)
    messages = [
        {"role": "system", "content": repeated_sys},
        {"role": "assistant", "content": "Checking files...\n\n\n\nDone."},
        {"role": "system", "content": repeated_sys},
        {"role": "tool", "content": f"header\n{repeated_log}\n" + ("pad " * 600)},
        {"role": "user", "content": "Final question\n\n\n\nkept intact"},
    ]
    out, saved = compress_messages(messages)
    assert saved > 0
    assert len(out) == 4  # older duplicate system block dropped
    assert out[-1]["role"] == "user"
    assert "Final question" in out[-1]["content"]
    assert "[... 11 identical lines collapsed ...]" in out[2]["content"]


def test_chat_completions_emits_saved_chars_header(tmp_path):
    import app.main as main_mod

    main_mod.cache = EmbeddedSemanticCache(db_path=str(tmp_path / "comp_cache.db"))
    repeated_sys = "System policy rule block. " * 10
    with TestClient(app) as client:
        resp = client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "messages": [
                    {"role": "system", "content": repeated_sys},
                    {"role": "system", "content": repeated_sys},
                    {"role": "user", "content": "hi"},
                ],
            },
        )
        assert resp.status_code == 200
        assert int(resp.headers["X-Router-Saved-Chars"]) >= len(repeated_sys)
