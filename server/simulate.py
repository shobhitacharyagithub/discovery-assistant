"""Run a whole call against the real Claude API with the fictional transcript in sample_call.json.

No browser, no audio. Costs real money (roughly $0.30-0.80 with the default models).
    .venv/bin/python simulate.py            # live updates + wrap-up
    .venv/bin/python simulate.py --prep     # also the web-search prep brief
"""
import json
import sys
import time
from pathlib import Path

import ai
from frameworks import DEFAULT_FRAMEWORKS
from store import Store

sample = json.loads((Path(__file__).parent / "sample_call.json").read_text())
store = Store(Path(__file__).parent / "data" / "simulate.db")
call = store.create({"company": sample["company"], "website": sample["website"], "attendees": sample["attendees"],
                     "notes": sample["notes"], "frameworks": DEFAULT_FRAMEWORKS,
                     "consent": {"given": True, "how": "simulated"}, "status": "live"})
claude = ai.Claude()
total = 0.0

if "--prep" in sys.argv:
    t = time.time()
    brief, costs = ai.run_prep(claude, call)
    call["prep"] = {"status": "done", "brief": brief, "error": ""}
    total += sum(c["usd"] for c in costs)
    print(f"--- prep ({time.time() - t:.1f}s, ${sum(c['usd'] for c in costs):.4f})\n{brief}\n")

segs = sample["segments"]
for batch in (segs[:6], segs[6:12], segs[12:]):
    call["segments"].extend(batch)
    new = call["segments"][call["sent_segments"]:]
    chunk = ai.format_segments(new)
    t = time.time()
    result, cost = ai.run_live(claude, call, chunk)
    ai.merge_live(call, result, chunk, len(call["segments"]))
    total += cost["usd"]
    print(f"--- live update ({time.time() - t:.1f}s, ${cost['usd']:.4f}, cache read {cost['cache_read']} tok)")
    for k, v in call["live"]["checklist"].items():
        print(f"  {v['status']:12} {k}  {v['evidence'][:60]}")
    n = call["live"].get("now") or {}
    if n.get("listening") is not None and n.get("at_none", 0) >= n.get("at", 0):
        print(f"  NOW: (listening) {n['listening']}")
    elif n:
        print(f"  NOW [{n['type']}] {n['moment']}\n       SAY: {n['say']}  ({n['why']})")
    for tp in call["live"].get("talking_points", []):
        print(f"  TALKING POINT: {tp['point']} [{tp['source']}]")
    print()

t = time.time()
after, cost = ai.run_after(claude, call)
total += cost["usd"]
print(f"--- wrap-up ({time.time() - t:.1f}s, ${cost['usd']:.4f})")
print(json.dumps(after, indent=2))
print(f"\nTotal Claude cost: ${total:.4f}")
store.delete(call["id"])
