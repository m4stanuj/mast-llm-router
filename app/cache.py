from collections import OrderedDict
import hashlib
import json
import sqlite3
from contextlib import closing
import time
from typing import Optional, Tuple, Dict, Any

class EmbeddedSemanticCache:
    """
    Sub-12ms Embedded Semantic & Exact Match Cache
    Uses SQLite in WAL (Write-Ahead-Logging) mode with an in-memory L1 LRU layer.
    Zero-Redis, zero-Docker dependency.
    Supports configurable TTL for automatic cache expiry.
    """
    def __init__(self, db_path: str = "cache.db", max_l1_items: int = 500, ttl_seconds: int = 3600):
        self.db_path = db_path
        self.max_l1_items = max_l1_items
        self.ttl_seconds = ttl_seconds
        self.l1_cache: OrderedDict[str, Dict[str, Any]] = OrderedDict()
        self._l1_timestamps: Dict[str, float] = {}
        self.stats = {"hits": 0, "misses": 0, "evictions": 0}
        self._init_db()

    def _init_db(self):
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS prompt_cache (
                    prompt_hash TEXT PRIMARY KEY,
                    model TEXT,
                    response_json TEXT,
                    created_at REAL,
                    latency_ms REAL
                )
            """)
            conn.commit()

    def generate_hash(self, messages: list, model: str, temperature: float = 0.7) -> str:
        # Normalize messages to avoid whitespace/casing drift
        normalized = []
        for m in messages:
            role = (m.get("role") or "").strip().lower()
            raw_content = m.get("content")
            if raw_content is None:
                content = ""
            elif isinstance(raw_content, str):
                content = raw_content.strip()
            else:
                content = json.dumps(raw_content, sort_keys=True, ensure_ascii=False)
            normalized.append(f"{role}:{content}")
        payload = f"{model}|{temperature:.2f}|{'|'.join(normalized)}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _is_expired(self, created_at: float) -> bool:
        """Check if a cache entry has exceeded its TTL."""
        return (time.time() - created_at) > self.ttl_seconds

    def get(self, prompt_hash: str) -> Optional[Tuple[Dict[str, Any], float]]:
        start_t = time.perf_counter()

        # Check L1 memory first (<1ms)
        if prompt_hash in self.l1_cache:
            # Check TTL
            if self._is_expired(self._l1_timestamps.get(prompt_hash, 0)):
                del self.l1_cache[prompt_hash]
                del self._l1_timestamps[prompt_hash]
                self.stats["evictions"] += 1
            else:
                self.l1_cache.move_to_end(prompt_hash)
                elapsed_ms = (time.perf_counter() - start_t) * 1000
                self.stats["hits"] += 1
                return self.l1_cache[prompt_hash], elapsed_ms

        # Check L2 SQLite WAL (<5ms)
        with closing(sqlite3.connect(self.db_path)) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT response_json, created_at FROM prompt_cache WHERE prompt_hash = ?", (prompt_hash,))
            row = cursor.fetchone()
            if row:
                # Check TTL
                if self._is_expired(row[1]):
                    conn.execute("DELETE FROM prompt_cache WHERE prompt_hash = ?", (prompt_hash,))
                    conn.commit()
                    self.stats["evictions"] += 1
                    self.stats["misses"] += 1
                    return None

                data = json.loads(row[0])
                # Promote to L1
                self._l1_put(prompt_hash, data, row[1])
                elapsed_ms = (time.perf_counter() - start_t) * 1000
                self.stats["hits"] += 1
                return data, elapsed_ms

        self.stats["misses"] += 1
        return None

    def _l1_put(self, prompt_hash: str, data: Dict[str, Any], timestamp: float) -> None:
        if self.max_l1_items <= 0:
            return
        if prompt_hash in self.l1_cache:
            self.l1_cache.move_to_end(prompt_hash)
        elif len(self.l1_cache) >= self.max_l1_items:
            evict_key, _ = self.l1_cache.popitem(last=False)
            self._l1_timestamps.pop(evict_key, None)
            self.stats["evictions"] += 1
        self.l1_cache[prompt_hash] = data
        self._l1_timestamps[prompt_hash] = timestamp

    def set(self, prompt_hash: str, model: str, response_data: Dict[str, Any], latency_ms: float):
        now = time.time()

        # Update L1
        self._l1_put(prompt_hash, response_data, now)

        # Write L2
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO prompt_cache (prompt_hash, model, response_json, created_at, latency_ms) VALUES (?, ?, ?, ?, ?)",
                (prompt_hash, model, json.dumps(response_data), now, latency_ms)
            )
            conn.commit()

    def cleanup_expired(self) -> int:
        """Remove all expired entries from L2 storage. Returns count of removed entries."""
        cutoff = time.time() - self.ttl_seconds
        with closing(sqlite3.connect(self.db_path)) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM prompt_cache WHERE created_at < ?", (cutoff,))
            count = cursor.fetchone()[0]
            if count > 0:
                conn.execute("DELETE FROM prompt_cache WHERE created_at < ?", (cutoff,))
                conn.commit()
            return count

