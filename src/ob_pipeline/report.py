"""JSON + markdown report per case."""
from __future__ import annotations

import json
from pathlib import Path

from . import config

ICON = {"pass": "PASS", "fail": "FAIL", "needs_review": "REVIEW", "not_evaluable": "n/a"}


def _s(v, n=140):
    t = json.dumps(v, ensure_ascii=False, default=str) if not isinstance(v, str) else v
    return (t[: n - 1] + "…") if len(t) > n else t


def to_markdown(rep: dict) -> str:
    v = rep["verdict"]
    L = [f"# {rep['doc_type']} · exporter {rep['exporter_id']} · {v['verdict']}", "",
         f"- review date: {rep['review_date']}  |  file: `{rep['file'].get('path')}`  |  sha256: `{(rep['file'].get('sha256') or '')[:12]}`",
         f"- skydo source: {rep.get('skydo_source')}  |  rules version: {rep['rules_version']}",
         f"- counts: {v['counts']}"]
    if v["suggested_customer_reason"]:
        L += ["", "**Suggested customer-facing reason:** " + v["suggested_customer_reason"]]
    if v.get("note"):
        L += ["", "> " + v["note"]]
    if v["mandatory_not_evaluated"]:
        L += ["", "Mandatory rules NOT evaluated: " + ", ".join(v["mandatory_not_evaluated"])]
    L += ["", "| Rule | M | Outcome | Reason | Expected | Actual |", "|---|---|---|---|---|---|"]
    for r in rep["results"]:
        L.append("| {} | {} | {} | {} | {} | {} |".format(
            r["rule_id"], "Y" if r["mandatory"] else "", ICON[r["outcome"]], _s(r["reason"], 160).replace("|", "/"),
            _s(r["expected"], 60).replace("|", "/") if r["expected"] is not None else "",
            _s(r["actual"], 60).replace("|", "/") if r["actual"] is not None else ""))
    return "\n".join(L) + "\n"


def write_report(rep: dict, out_dir: Path | None = None) -> tuple[Path, Path]:
    d = (out_dir or config.OUT_DIR) / rep["doc_type"].lower()
    d.mkdir(parents=True, exist_ok=True)
    base = f"{rep['exporter_id']}"
    jp, mp = d / f"{base}.json", d / f"{base}.md"
    jp.write_text(json.dumps(rep, indent=1, ensure_ascii=False, default=str))
    mp.write_text(to_markdown(rep))
    return jp, mp
