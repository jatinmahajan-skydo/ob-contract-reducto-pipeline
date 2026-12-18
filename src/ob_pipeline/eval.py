"""Stage 7: eval harness over labelled test-set rows that have local files."""
from __future__ import annotations

import hashlib
import json
import re
import time
from collections import Counter, defaultdict
from datetime import date, datetime

import openpyxl

from . import config
from .ingest import find_local
from .pipeline import run_case

SHEETS = {"CONTRACT_AGREEMENT": "Contract Agreement", "UTILITY_BILL": "Utility Bill"}

# rejection-reason text -> rule ids that would be a consistent explanation (prefix match on id)
REASON_RULES = [
    (r"does not appear to be an actual contract|valid contract between|not.*valid contract", ["CON-"]),
    (r"not (been )?signed by all|duly signed", ["CON-SIG", "CON-13", "CON-14", "CON-18"]),
    (r"appears to have expired|has expired", ["CON-23"]),
    (r"proprietor'?s name|not in the .*name", ["UB-13", "UB-16"]),
    (r"not dated within|last (3|three) months|older than", ["UB-06", "UB-03"]),
    (r"does not match the address|address.*(does not|not) match", ["UB-14", "UB-15", "UB-17", "UB-02"]),
    (r"not appear to be a valid utility bill|recogni[sz]ed utility", ["UB-04", "UB-07", "UB-12", "UB-01", "UB-02", "UB-03"]),
]


def split_of(exporter_id) -> str:
    """Deterministic: one third of exporters (by sha1 of id) form the held-out test split."""
    h = int(hashlib.sha1(config.eid(exporter_id).encode()).hexdigest(), 16)
    return "test" if h % 3 == 0 else "train"


def load_rows(doc_type: str, xlsx=None) -> list[dict]:
    wb = openpyxl.load_workbook(xlsx or config.TEST_SET, data_only=True, read_only=True)
    rows = list(wb[SHEETS[doc_type]].iter_rows(values_only=True))
    wb.close()
    hdr = [str(c) for c in rows[0]]
    out = []
    for r in rows[1:]:
        d = dict(zip(hdr, r))
        if d.get("Exporter ID") is None:
            continue
        lu = d.get("Doc Last Updated")
        _d = lambda v: v.date() if isinstance(v, datetime) else None
        out.append({"closed_on": _d(d.get("OB Closed On")), "last_rejection": _d(d.get("Last Rejection Email")),"exporter_id": config.eid(d["Exporter ID"]), "group": d["Group"], "reason": d.get("Rejection Reason (from email)") or "",
                    "doc_type": doc_type, "last_updated": lu.date() if isinstance(lu, datetime) else None,
                    "s3": d.get("Doc S3 Link")})
    return out


def review_date_for(row: dict, mode: str = "row") -> date | None:
    """The date a labelled row was (most plausibly) reviewed by an analyst; "within 3 months" is measured from it.
    row    (default) Correct -> Doc Last Updated (when the verified document was last touched; falls back to OB Closed On).
                     Incorrect -> Last Rejection Email (when the analyst rejected it; falls back to Doc Last Updated).
    updated  Doc Last Updated for every row (the earlier default).
    closed   Correct -> OB Closed On, Incorrect -> Last Rejection Email.
    today    no review date (the engine uses today);  YYYY-MM-DD  a fixed date.
    Why: in the Utility Bill sheet OB Closed On equals Doc Last Updated for most Correct rows (median 0 days) but is up to
    237 days later for 9 of 100 (the case stays open for other documents), which would make a bill the analyst saw fresh
    look stale; for Incorrect rows Doc Last Updated can be up to 456 days BEFORE the rejection email, so only the
    email date is when the analyst judged the document."""
    correct = row["group"] == "Correct"
    if mode == "row":
        return (row["last_updated"] or row["closed_on"]) if correct else (row["last_rejection"] or row["last_updated"])
    if mode == "updated":
        return row["last_updated"]
    if mode == "closed":
        return (row["closed_on"] or row["last_updated"]) if correct else (row["last_rejection"] or row["last_updated"])
    if mode == "today":
        return None
    return date.fromisoformat(mode)


def reason_consistent(reason: str, fired: list[str]) -> bool | None:
    for rx, ids in REASON_RULES:
        if re.search(rx, reason, re.I):
            return any(f.startswith(i) or f == i for f in fired for i in ids)
    return None  # reason not mapped


def table(rows: list[list], header: list[str]) -> str:
    w = [max(len(str(x)) for x in col) for col in zip(header, *rows)] if rows else [len(h) for h in header]
    fmt = lambda r: "  ".join(str(x).ljust(w[i]) for i, x in enumerate(r))
    return "\n".join([fmt(header), fmt(["-" * x for x in w])] + [fmt(r) for r in rows])


def run_eval(doc_types: list[str], split: str = "test", cached_only: bool = False, review_date: str = "row",
             limit: int | None = None, skydo_source: str | None = None, xlsx=None) -> dict:
    cases, skipped = [], 0
    for dt in doc_types:
        for row in load_rows(dt, xlsx):
            if split != "all" and split_of(row["exporter_id"]) != split:
                continue
            p = find_local(row["exporter_id"], dt)
            if p is None:
                skipped += 1
                continue
            cases.append((row, p))
    if limit:
        cases = cases[:limit]
    if not cases:
        msg = f"no local docs found, {skipped} rows skipped"
        print(msg)
        return {"n": 0, "skipped": skipped, "message": msg}
    from .skydo_data import get_source
    try:  # one batched Metabase fetch (disk-cached) instead of one call per exporter
        src = get_source(skydo_source)
        if hasattr(src, "get_many"):
            src.get_many([r["exporter_id"] for r, _ in cases])
    except Exception as e:
        print(f"skydo prefetch skipped: {type(e).__name__}: {str(e)[:100]}")
    recs, errors = [], []
    for row, p in cases:
        rd = review_date_for(row, review_date)
        try:
            rep = run_case(row["exporter_id"], row["doc_type"], file=str(p), dry_run=cached_only, review_date=rd,
                           skydo_source=skydo_source)
        except Exception as e:
            errors.append({"exporter_id": row["exporter_id"], "doc_type": row["doc_type"], "error": f"{type(e).__name__}: {str(e)[:150]}"})
            continue
        fired = [r["rule_id"] for r in rep["results"] if r["mandatory"] and r["outcome"] in ("fail", "needs_review")]
        recs.append({**{k: row[k] for k in ("exporter_id", "group", "doc_type", "reason")}, "verdict": rep["verdict"]["verdict"],
                     "fired": fired, "all_fired": [r["rule_id"] for r in rep["results"] if r["outcome"] in ("fail", "needs_review")],
                     "consistent": reason_consistent(row["reason"], fired) if row["group"] == "Incorrect" else None,
                     "split": split_of(row["exporter_id"])})
    return summarize(recs, errors, skipped)


def summarize(recs, errors, skipped) -> dict:
    out = {"n": len(recs), "skipped": skipped, "errors": errors}
    lines = [f"cases evaluated: {len(recs)}  skipped (no local file): {skipped}  errors: {len(errors)}"]
    for dt in sorted({r["doc_type"] for r in recs}):
        rs = [r for r in recs if r["doc_type"] == dt]
        # positive = should NOT pass (label Incorrect); predicted positive = verdict != PASS
        tp = sum(1 for r in rs if r["group"] == "Incorrect" and r["verdict"] != "PASS")
        fn = sum(1 for r in rs if r["group"] == "Incorrect" and r["verdict"] == "PASS")
        fp = sum(1 for r in rs if r["group"] == "Correct" and r["verdict"] != "PASS")
        tn = sum(1 for r in rs if r["group"] == "Correct" and r["verdict"] == "PASS")
        prec = tp / (tp + fp) if tp + fp else float("nan")
        rec = tp / (tp + fn) if tp + fn else float("nan")
        lines += ["", f"== {dt} (n={len(rs)}) ==", "Confusion matrix (rows = label, cols = pipeline):",
                  table([["Incorrect", tp, fn], ["Correct", fp, tn]], ["", "flagged (not PASS)", "PASS"]),
                  f"precision (flagged that are truly Incorrect) = {prec:.2f}   recall (Incorrect that got flagged) = {rec:.2f}",
                  "", "Verdict by label:"]
        vc = Counter((r["group"], r["verdict"]) for r in rs)
        verdicts = sorted({r["verdict"] for r in rs})
        lines.append(table([[g] + [vc[(g, v)] for v in verdicts] for g in ("Correct", "Incorrect")], [""] + verdicts))
        inc = [r for r in rs if r["group"] == "Incorrect" and r["consistent"] is not None]
        if inc:
            lines.append(f"\nIncorrect rows where a fired mandatory rule is consistent with the rejection reason sent: "
                         f"{sum(r['consistent'] for r in inc)}/{len(inc)} (rows with an unmapped reason excluded)")
        fr = defaultdict(lambda: Counter())
        for r in rs:
            for rid in set(r["all_fired"]):
                fr[rid][r["group"]] += 1
        nc, ni = sum(r["group"] == "Correct" for r in rs), sum(r["group"] == "Incorrect" for r in rs)
        lines += ["", "Per-rule fire rate (fail or needs_review):",
                  table([[rid, f"{c['Correct']}/{nc}", f"{c['Incorrect']}/{ni}"] for rid, c in sorted(fr.items())],
                        ["rule", "Correct fired", "Incorrect fired"])]
        out[dt] = {"tp": tp, "fn": fn, "fp": fp, "tn": tn, "precision": prec, "recall": rec}
    for e in errors[:10]:
        lines.append(f"error: {e['doc_type']} {e['exporter_id']}: {e['error']}")
    text = "\n".join(lines)
    print(text)
    out["text"] = text
    out["records"] = recs
    config.OUT_DIR.mkdir(exist_ok=True)
    (config.OUT_DIR / f"eval_{time.strftime('%Y%m%d_%H%M%S')}.json").write_text(json.dumps(out, indent=1, default=str))
    return out
