#!/usr/bin/env python3
"""
Stress test for Sentinel Guard Engine.

For each key, many threads submit the same request at the same moment. The
action counts how often it really runs. The engine passes if every key ran its
action exactly once and every other request was blocked.

    python stress_test.py                          # 200 keys x 20 threads, in memory
    python stress_test.py --keys 500 --threads 20  # larger run
    python stress_test.py --file                   # use a temporary SQLite file

This uses threads in one process on one machine. It does not test several
servers sharing one database.

Standard library only.
"""

from __future__ import annotations

import argparse
import collections
import os
import sys
import tempfile
import threading
import time

from guard_engine import GuardEngine, StateStore


def run(keys: int, threads: int, use_file: bool, hold: float) -> int:
    tmp = tempfile.TemporaryDirectory() if use_file else None
    path = os.path.join(tmp.name, "stress.db") if tmp else ":memory:"
    store = StateStore(path)

    executions: collections.Counter = collections.Counter()
    exec_lock = threading.Lock()

    def action(payload):
        with exec_lock:
            executions[payload["key"]] += 1
        time.sleep(hold)
        return {"ok": True}

    engine = GuardEngine(store, {"act": action})
    outcomes: collections.Counter = collections.Counter()
    outcome_lock = threading.Lock()

    def worker(key: str, barrier: threading.Barrier) -> None:
        barrier.wait()  # release all threads for this key together
        result = engine.submit(
            {"action": "act", "idempotency_key": key, "payload": {"key": key}}
        )
        with outcome_lock:
            outcomes[result["status"]] += 1

    started = time.time()
    for i in range(keys):
        key = f"key-{i}"
        barrier = threading.Barrier(threads)
        pool = [threading.Thread(target=worker, args=(key, barrier)) for _ in range(threads)]
        for t in pool:
            t.start()
        for t in pool:
            t.join()
    seconds = time.time() - started

    once = sum(1 for n in executions.values() if n == 1)
    more = sum(1 for n in executions.values() if n > 1)
    never = keys - len(executions)
    total = keys * threads

    print(f"requests sent:             {total} ({keys} keys x {threads} duplicates each)")
    print(f"keys that ran exactly once: {once}")
    print(f"keys that ran twice or more: {more}")
    print(f"keys that never ran:        {never}")
    print(f"outcomes:                   {dict(outcomes)}")
    print(f"time:                       {seconds:.1f}s")

    if tmp:
        tmp.cleanup()

    ok = once == keys and more == 0 and never == 0
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--keys", type=int, default=200)
    parser.add_argument("--threads", type=int, default=20)
    parser.add_argument("--file", action="store_true", help="use a temporary SQLite file")
    parser.add_argument("--hold", type=float, default=0.002, help="seconds each action takes")
    args = parser.parse_args()
    if args.keys < 1 or args.threads < 2:
        parser.error("--keys must be at least 1 and --threads at least 2")
    return run(args.keys, args.threads, args.file, args.hold)


if __name__ == "__main__":
    sys.exit(main())
