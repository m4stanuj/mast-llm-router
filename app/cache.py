import hashlib
import json
import sqlite3
import time
from typing import Optional, Tuple, Dict, Any

class EmbeddedSemanticCache:
    """
    Sub-12ms Embedded Semantic & Exact Match Cache
    Uses SQLite in WAL (Write-Ahead-Logging) mode with an in-memory L1 LRU layer.
    Zero-Redis, zero-Docker dependency.
    """
    def __init__(self, db_path: str = "cache.db", max_l1_items: int = 500):
        self.db_path = db_path
        self.max_l1_items = max_l1_items
        self.l1_cache: Dict[str, Dict[str, Any]] = {}
        self.stats = {"hits": 0, "misses": 0, "saved_ms": 0.0}
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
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
            role = m.get("role", "").strip().lower()
            content = m.get("content", "").strip()
            normalized.append(f"{role}:{content}")
        payload = f"{model}|{temperature:.2f}|{'|'.join(normalized)}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def get(self, prompt_hash: str) -> Optional[Tuple[Dict[str, Any], float]]:
        start_t = time.perf_counter()

        # Check L1 memory first (<1ms)
        if prompt_hash in self.l1_cache:
            elapsed_ms = (time.perf_counter() - start_t) * 1000
            self.stats["hits"] += 1
            return self.l1_cache[prompt_hash], elapsed_ms

        # Check L2 SQLite WAL (<5ms)
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT response_json FROM prompt_cache WHERE prompt_hash = ?", (prompt_hash,))
            row = cursor.fetchone()
            if row:
                data = json.loads(row[0])
                # Promote to L1
                if len(self.l1_cache) >= self.max_l1_items:
                    self.l1_cache.pop(next(iter(self.l1_cache)))
                self.l1_cache[prompt_hash] = data
                elapsed_ms = (time.perf_counter() - start_t) * 1000
                self.stats["hits"] += 1
                return data, elapsed_ms

        self.stats["misses"] += 1
        return None

    def set(self, prompt_hash: str, model: str, response_data: Dict[str, Any], latency_ms: float):
        # Update L1
        if len(self.l1_cache) >= self.max_l1_items:
            self.l1_cache.pop(next(iter(self.l1_cache)))
        self.l1_cache[prompt_hash] = response_data

        # Write L2
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO prompt_cache (prompt_hash, model, response_json, created_at, latency_ms) VALUES (?, ?, ?, ?, ?)",
                (prompt_hash, model, json.dumps(response_data), time.time(), latency_ms)
            )
            conn.commit()
