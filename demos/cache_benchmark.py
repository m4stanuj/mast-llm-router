"""Synthetic cache-only latency, from repo root: python demos/cache_benchmark.py.

Each worker has its own L1 and shares a temporary SQLite database. Measure
unique absent keys, first reads of preseeded rows and repeat L1 hits separately.
Exclude setup, hashing, scheduling and provider latency. Report nearest ranks.
"""
import json
import math
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter_ns

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.cache import EmbeddedSemanticCache  # noqa: E402


def measure(workers, count=200):
    with tempfile.TemporaryDirectory() as folder:
        path = str(Path(folder) / "cache.db")
        seed = EmbeddedSemanticCache(path)
        for i in range(count):
            seed.set(str(i), "mock", {"content": "x" * 512}, 1)
        barrier = threading.Barrier(workers, timeout=30)

        def worker(index):
            cache = EmbeddedSemanticCache(path, max_l1_items=count)
            samples = {}
            for phase in ("miss", "sqlite", "l1"):
                values = []
                barrier.wait()
                for i in range(count):
                    key = f"absent-{index}-{i}" if phase == "miss" else str(i)
                    start = perf_counter_ns()
                    result = cache.get(key)
                    values.append((perf_counter_ns() - start) / 1000)
                    if (result is None) != (phase == "miss"):
                        raise RuntimeError(f"Unexpected result during {phase}")
                samples[phase] = values
            return samples

        with ThreadPoolExecutor(workers) as pool:
            results = list(pool.map(worker, range(workers)))
        for phase in results[0]:
            times = sorted(t for row in results for t in row[phase])
            yield {"phase": phase, "workers": workers, "n": len(times),
                   **{f"p{p}_us": times[math.ceil(len(times) * p / 100) - 1]
                      for p in (50, 95, 99)}}


if __name__ == "__main__":
    print(json.dumps([row for n in (1, 4) for row in measure(n)], indent=2))
