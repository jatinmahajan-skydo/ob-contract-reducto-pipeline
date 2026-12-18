"""Backtest the Reducto-led contract pipeline (prompt v3) on a labelled test set.

    uv run python scripts/run_reducto_led.py --xlsx data/test_set.xlsx [--run r1] [--workers 4]

Test set: an .xlsx with the contract sheet read by ob_pipeline.eval.load_rows (exporter id, Correct/Incorrect label,
rejection reason, dates). Contract files go in docs/contract/<exporter_id>_*.pdf (never committed).
Writes out/reducto_led/run_<run>.json and prints approved/caught counts by label. A second --run name re-runs
Reducto (new cache files) so you can measure run-to-run stability.
"""
import argparse, json, logging
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from ob_pipeline import pipeline, reducto_led as RL
from ob_pipeline.eval import load_rows, review_date_for
from ob_pipeline.ingest import find_local

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("--xlsx", required=True, help="labelled test set")
ap.add_argument("--run", default="r1", help="run name; a new name forces fresh Reducto calls")
ap.add_argument("--workers", type=int, default=4)
a = ap.parse_args()
logging.disable(30)

rows = [r for r in load_rows("CONTRACT_AGREEMENT", a.xlsx) if find_local(r["exporter_id"], "CONTRACT_AGREEMENT")]
src = pipeline.get_source(None)
out, errs = {}, {}

def one(r):
    k = r["exporter_id"]; f = find_local(k, "CONTRACT_AGREEMENT"); sk = src.get(k); rd = review_date_for(r, "row")
    ex = RL.extract(f, sk, rd, run=a.run)
    res = RL.evaluate(ex.values, sk, f)
    return k, {"group": r["group"], "review_date": str(rd), "values": ex.values, "results": res, "verdict": RL.verdict(res)}

with ThreadPoolExecutor(a.workers) as pool:
    futs = {pool.submit(one, r): r["exporter_id"] for r in rows}
    for i, fu in enumerate(as_completed(futs), 1):
        try:
            k, d = fu.result(); out[k] = d
        except Exception as e:
            errs[futs[fu]] = f"{type(e).__name__}: {str(e)[:150]}"
        if i % 20 == 0:
            print(i, "done", flush=True)

Path("out/reducto_led").mkdir(parents=True, exist_ok=True)
json.dump({"run": a.run, "cases": out, "errors": errs}, open(f"out/reducto_led/run_{a.run}.json", "w"), default=str)
c = Counter((d["group"], d["verdict"]["verdict"]) for d in out.values())
print(f"good (Correct) approved: {c[('Correct', 'PASS')]} of {c[('Correct', 'PASS')] + c[('Correct', 'MANUAL_REVIEW')]}")
print(f"bad (Incorrect) caught:  {c[('Incorrect', 'MANUAL_REVIEW')]} of {c[('Incorrect', 'PASS')] + c[('Incorrect', 'MANUAL_REVIEW')]}")
print("could not be read:", errs or "none")
