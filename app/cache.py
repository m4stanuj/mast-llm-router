from collections import OrderedDict
import hashlib
import json
import sqlite3
import time
from threading import Lock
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
        self._lock = Lock()
        self._connection = None
        self.open()

    def open(self):
        with self._lock:
            if self._connection is not None:
                return
            conn = sqlite3.connect(self.db_path, check_same_thread=False)
            try:
                with conn:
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
            except BaseException:
                conn.close()
                raise
            self._connection = conn

    def close(self):
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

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

    @staticmethod
    def _is_cacheable(data: Dict[str, Any]) -> bool:
        return data.get("_router_metadata", {}).get("provider") != "simulation-fallback"

    def get(self, prompt_hash: str) -> Optional[Tuple[Dict[str, Any], float]]:
        start = time.perf_counter()
        with self._lock:
            if prompt_hash in self.l1_cache:
                if not self._is_expired(self._l1_timestamps[prompt_hash]):
                    self.l1_cache.move_to_end(prompt_hash)
                    self.stats["hits"] += 1
                    return self.l1_cache[prompt_hash], (time.perf_counter() - start) * 1000
                del self.l1_cache[prompt_hash]
                del self._l1_timestamps[prompt_hash]
                self.stats["evictions"] += 1

            row = self._connection.execute(
                "SELECT response_json, created_at FROM prompt_cache WHERE prompt_hash = ?",
                (prompt_hash,),
            ).fetchone()
            if row:
                response_json, created_at = row
                data = None if self._is_expired(created_at) else json.loads(response_json)
                if data is not None and self._is_cacheable(data):
                    self._l1_put(prompt_hash, data, created_at)
                    self.stats["hits"] += 1
                    return data, (time.perf_counter() - start) * 1000
                with self._connection as conn:
                    conn.execute(
                        "DELETE FROM prompt_cache WHERE prompt_hash = ? AND created_at = ?",
                        (prompt_hash, created_at),
                    )
                self.stats["evictions"] += 1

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
        if not self._is_cacheable(response_data):
            return
        with self._lock:
            now = time.time()
            with self._connection as conn:
                conn.execute(
                    """INSERT OR REPLACE INTO prompt_cache
                    (prompt_hash, model, response_json, created_at, latency_ms) VALUES (?, ?, ?, ?, ?)""",
                    (prompt_hash, model, json.dumps(response_data), now, latency_ms),
                )
            self._l1_put(prompt_hash, response_data, now)

    def cleanup_expired(self) -> int:
        """Remove all expired entries from L2 storage. Returns count of removed entries."""
        cutoff = time.time() - self.ttl_seconds
        with self._lock, self._connection as conn:
            return conn.execute("DELETE FROM prompt_cache WHERE created_at < ?", (cutoff,)).rowcount

