"""Headroom-style deterministic context compressor for mast-llm-router."""

from __future__ import annotations

import hashlib
import re
from typing import Any

_MULTI_BLANK_RE = re.compile(r"\n{3,}")


def _collapse_repeated_lines(text: str) -> str:
    """Collapse 4+ consecutive identical lines into a single counted summary line."""
    lines = text.splitlines()
    if len(lines) < 6:
        return text

    out: list[str] = []
    idx = 0
    while idx < len(lines):
        cur = lines[idx]
        run = 1
        while idx + run < len(lines) and lines[idx + run] == cur:
            run += 1
        out.append(cur)
        if run >= 4:
            out.append(f"[... {run - 1} identical lines collapsed ...]")
        else:
            out.extend(lines[idx + 1 : idx + run])
        idx += run
    return "\n".join(out)


def _compact_text(text: str, is_final_user: bool) -> str:
    """Normalize excess whitespace and collapse long repetitive logs safely."""
    compacted = _MULTI_BLANK_RE.sub("\n\n", text)
    if not is_final_user and len(compacted) > 2000:
        compacted = _collapse_repeated_lines(compacted)
    return compacted


def compress_messages(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Deduplicate identical non-final context blocks and compact excess bloat.

    Preserves message order, keeps the newest copy of repeated system/tool/assistant blocks,
    and never drops or truncates the final user turn.
    """
    if not messages:
        return messages, 0

    before_chars = sum(len(str(m.get("content", ""))) for m in messages)
    seen_hashes: set[str] = set()
    kept_reversed: list[dict[str, Any]] = []
    last_idx = len(messages) - 1

    # Walk newest-to-oldest so we keep the most recent copy of duplicate blocks
    for i in range(last_idx, -1, -1):
        msg = messages[i]
        role = str(msg.get("role", ""))
        content = msg.get("content")
        is_final_user = i == last_idx and role == "user"

        if isinstance(content, str):
            new_content = _compact_text(content, is_final_user=is_final_user)
            if not is_final_user and role in {"system", "tool", "assistant"} and len(new_content) >= 120:
                digest = hashlib.sha256(f"{role}:{new_content}".encode("utf-8", errors="ignore")).hexdigest()
                if digest in seen_hashes:
                    continue
                seen_hashes.add(digest)
            cloned = dict(msg)
            cloned["content"] = new_content
            kept_reversed.append(cloned)
        else:
            kept_reversed.append(dict(msg))

    compressed = list(reversed(kept_reversed))
    after_chars = sum(len(str(m.get("content", ""))) for m in compressed)
    return compressed, max(0, before_chars - after_chars)
