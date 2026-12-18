"""Per-pair cross-validation detail.

A rule that compares one document with several others (UB-13..17, UB-09..11, CON-25..27) still returns ONE outcome
(the engine's best-across-documents logic is unchanged). In addition its result carries `pairs`: one entry per
comparison, e.g. {left: 'Utility bill: account holder name', right: 'Udyam certificate: enterprise name',
outcome: 'needs_review', match_kind: 'some words match'}; address pairs also carry pin (same|different|unknown)
and locality_overlap_pct. Pairs hold CATEGORIES ONLY: never a name, address, PIN or number from a customer.
`crossval-matrix` (CLI) collects them for the labelled cases into out/crossval_matrix.json with anonymised case labels.
"""
from __future__ import annotations

DOC_LABEL = {
    "UTILITY_BILL": "Utility bill", "CONTRACT_AGREEMENT": "Contract",
    "UDYAM_CERTIFICATE": "Udyam certificate", "SHOP_ESTABLISHMENT": "Shop and Establishment certificate",
    "TRADE_LICENSE": "Trade licence", "CERTIFICATE_OF_PRACTICE": "Certificate of Practice",
    "GUMASTA_REGISTRATION": "Gumasta certificate",
}
FIELD_LABEL = {
    "account_holder_name": "account holder name", "service_address": "service address", "exporter_name": "exporter name",
    "exporter_address": "exporter address", "scope_of_work": "scope of work",
}
SKYDO_LABEL = {
    "business_legal_name": "business legal name", "correspondent_name": "correspondent name",
    "proprietor_name": "proprietor name", "proprietor_registered_name": "proprietor name (as registered)",
    "proprietor_full_name": "proprietor name (full)", "communication_address": "communication address",
    "business_description": "declared business activity", "gstin": "GSTIN",
    "gst_address": "GST record: principal place of business",
}
SUPPORT_FIELD = {"holder_name": "owner name", "business_name": "business name", "address": "address", "valid_until": "validity date"}
EXTERNAL_LABEL = {"gst_record": "GST record: principal place of business", "buyer_registry": "Buyer registry: company record",
                  "state_table": "State rules table: does the certificate expire?"}


def left_label(doc_type: str, field: str) -> str:
    return f"{DOC_LABEL.get(doc_type, doc_type)}: {FIELD_LABEL.get(field, field.replace('_', ' '))}"


def right_label(raw: str) -> str:
    """'skydo.proprietor_name' -> 'Skydo: proprietor name'; 'UDYAM_CERTIFICATE.business_name' -> 'Udyam certificate: enterprise name'."""
    if raw == "review_date":
        return "Review date"
    src, _, fld = raw.partition(".")
    if src == "skydo":
        return f"Skydo: {SKYDO_LABEL.get(fld, fld.replace('_', ' '))}"
    if src in EXTERNAL_LABEL and not fld:
        return EXTERNAL_LABEL[src]
    if src == "UDYAM_CERTIFICATE" and fld == "business_name":
        return f"{DOC_LABEL[src]}: enterprise name"
    return f"{DOC_LABEL.get(src, src)}: {SUPPORT_FIELD.get(fld, fld.replace('_', ' '))}"


def make_pairs(left: str, raw_pairs: list[dict]) -> list[dict]:
    out = []
    for p in raw_pairs:
        d = {"left": p.get("left") or left, "right": right_label(p["right_label"]), "outcome": p["outcome"], "match_kind": p["match_kind"]}
        for k in ("pin", "locality_overlap_pct"):
            if k in p:
                d[k] = p[k]
        out.append(d)
    return out


def not_evaluable_pairs(left: str, raw_labels: list[str], kind: str, address: bool = False) -> list[dict]:
    out = []
    for lab in raw_labels:
        d = {"left": left, "right": right_label(lab), "outcome": "not_evaluable", "match_kind": kind}
        if address:
            d.update(pin="unknown", locality_overlap_pct=None)
        out.append(d)
    return out


# ------------------------------------------------------------------ matrix
def case_entry(rep: dict, case: str, group: str) -> dict:
    """One anonymised matrix row from a pipeline report: label, group, verdict, each rule's outcome and its pairs.
    Deliberately omits exporter id, review date, rule reasons, inputs and extraction (they contain customer values)."""
    return {"case": case, "group": group, "verdict": rep["verdict"]["verdict"],
            "rules": [{k: res[k] for k in ("rule_id", "outcome", "mandatory")} | ({"pairs": res["pairs"]} if "pairs" in res else {})
                      for res in rep["results"]]}


def build_matrix(doc_types=("UTILITY_BILL", "CONTRACT_AGREEMENT"), review_date: str = "row", skydo_source: str | None = None,
                 xlsx=None) -> dict:
    """Re-run every labelled case that has a local document and a cached extraction (never calls Reducto) and collect
    outcomes + pairs. Cases are labelled 'Case 1'.. in a fixed order (Correct rows first, then Incorrect, each in
    test-set sheet order); exporter ids, names, addresses, dates and rule reasons are NOT exported."""
    from . import config
    from .eval import load_rows, review_date_for
    from .ingest import find_local
    from .pipeline import run_case
    from .rules_engine import load_rules

    out: dict = {"review_date_mode": review_date, "doc_types": {}}
    for dt in doc_types:
        rows = [r for r in load_rows(dt, xlsx) if find_local(r["exporter_id"], dt) is not None]
        rows = [r for r in rows if r["group"] == "Correct"] + [r for r in rows if r["group"] == "Incorrect"]
        meta = [{"rule_id": s["id"], "check": s["check_type"], "mandatory": bool(s["mandatory"]), "on_fail": s["on_fail"],
                 "status": s.get("status", "implemented")} for s in load_rules(dt)["rules"]]
        cases, skipped = [], 0
        for r in rows:
            try:
                rep = run_case(r["exporter_id"], dt, file=str(find_local(r["exporter_id"], dt)), dry_run=True,
                               review_date=review_date_for(r, review_date), skydo_source=skydo_source)
            except RuntimeError:  # no cached extraction
                skipped += 1
                continue
            cases.append(case_entry(rep, f"Case {len(cases) + 1}", r["group"]))
        out["doc_types"][dt] = {"rules": meta, "cases": cases, "skipped_no_cached_extraction": skipped}
    return out


def write_matrix(path=None, **kw) -> dict:
    import json
    from . import config
    path = path or config.OUT_DIR / "crossval_matrix.json"
    config.OUT_DIR.mkdir(exist_ok=True)
    m = build_matrix(**kw)
    path.write_text(json.dumps(m, indent=1))
    return m
