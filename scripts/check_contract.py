"""Check one contract with the Reducto-led pipeline (prompt v3) and print every check and the verdict.

    uv run python scripts/check_contract.py --file path/to/contract.pdf --exporter 100001 [--review-date 2026-12-18] [--skydo-source metabase|fixture]

Needs REDUCTO_API_KEY (and METABASE_* for live Skydo data) in .env. One Reducto call per file and prompt; repeats use the cache.
"""
import argparse, json
from datetime import date

from ob_pipeline import pipeline, reducto_led as RL

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("--file", required=True, help="the contract file (PDF or image)")
ap.add_argument("--exporter", required=True, help="Skydo exporter id, used to fetch names, address and business activity")
ap.add_argument("--review-date", default=None, help="YYYY-MM-DD the contract is checked as of (default today)")
ap.add_argument("--skydo-source", default=None, help="metabase (default from .env SKYDO_SOURCE) or fixture")
ap.add_argument("--json", action="store_true", help="print the full result as JSON")
a = ap.parse_args()

sk = pipeline.get_source(a.skydo_source).get(a.exporter)
rd = date.fromisoformat(a.review_date) if a.review_date else date.today()
ex = RL.extract(a.file, sk, rd, run="cli")
res = RL.evaluate(ex.values, sk, a.file)
v = RL.verdict(res)
if a.json:
    print(json.dumps({"verdict": v, "checks": res, "reducto_answers": ex.values}, indent=2, ensure_ascii=False, default=str))
else:
    print(f"VERDICT: {'APPROVE' if v['verdict'] == 'PASS' else 'SEND TO A PERSON'}")
    for rid, x in res.items():
        flag = "required" if x["required"] else "optional"
        print(f"  {rid:8} {x['outcome']:13} {flag:8} {x['what']}: {x['reason']}")
