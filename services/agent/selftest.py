"""Harness self-test: run the non-variant missions against the bundled gateway simulator.

Used by `./lab.sh selftest` to prove the lab plumbing (agent, model taps, tunnels-free path)
works before you point it at your Quilr AI tenant. Results against the simulator say nothing
about Quilr AI itself.
"""
import asyncio
import sys

import app
from scenarios import SCENARIOS


async def main():
    only = sys.argv[1:]
    passed = failed = 0
    for sc in SCENARIOS:
        if sc.get("variant") or (only and sc["lab"] not in only and sc["id"] not in only):
            continue
        r = await app.run_scenario(sc)
        mark = "PASS" if r["passed"] else "FAIL"
        print(f"{mark}  {sc['lab']:<14} {sc['id']:<26} {r['duration_ms']:>6} ms", flush=True)
        if not r["passed"]:
            failed += 1
            for c in r["checks"]:
                if not c["ok"]:
                    print(f"        ✗ {c['check']}: expected {c['expected']!r}, got {c['actual']!r}")
        else:
            passed += 1
    print(f"\n{passed} passed, {failed} failed (variants skipped)")
    sys.exit(1 if failed else 0)


asyncio.run(main())
