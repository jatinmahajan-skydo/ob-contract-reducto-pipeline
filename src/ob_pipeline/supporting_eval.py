"""Score supporting-document extractions against hand-verified ground truth (data/supporting_eval/ground_truth.json,
local only). Outcomes per field: correct | wrong | missing | hallucinated.
  expected null, got null            -> correct       expected value, got null  -> missing
  expected null, got a value         -> hallucinated  both present, differ      -> wrong
Ground-truth leaf forms: string, null, {"contains_any": [...], "or_null": bool}, list (NIC codes)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import config

GT_PATH = config.ROOT / "data" / "supporting_eval" / "ground_truth.json"
TOKEN_FIELDS = {"official_address", "establishment_address", "business_address", "address", "enterprise_name", "owner_name",
                "establishment_name", "holder_name", "business_name", "nature_of_business", "nature_of_trade"}
RULE_FIELDS = {  # fields the rules (UDY-/SE-/TL-/COP-/UB-) depend on
    "UDYAM_CERTIFICATE": ["document_type_as_shown", "udyam_registration_number", "enterprise_name", "owner_name", "type_of_organisation",
                          "nic_codes", "official_address", "pin_code"],
    "SHOP_ESTABLISHMENT": ["document_type_as_shown", "registration_number", "establishment_name", "owner_name", "establishment_address",
                           "pin_code", "valid_until", "issuing_authority"],
    "TRADE_LICENSE": ["document_type_as_shown", "holder_name", "business_name", "business_address", "pin_code", "valid_until", "issuing_authority"],
    "CERTIFICATE_OF_PRACTICE": ["document_type_as_shown", "holder_name", "issuing_body", "profession", "date_of_birth", "photo_present"],
}


def empty(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip()) or v == [] or v == {}


def norm(s) -> str:
    return re.sub(r"[\W_]+", "", str(s).casefold())


def tokens(s) -> list[str]:
    return [t for t in re.split(r"[\W_]+", str(s).casefold()) if t]


def _token_match(got: str, exp: str) -> bool:
    g, e = tokens(got), tokens(exp)
    if not e:
        return norm(got) == norm(exp)
    gs = set(g)
    recall = sum(t in gs for t in e) / len(e)
    es = set(e)
    precision = sum(t in es for t in g) / len(g) if g else 0
    return recall >= 0.9 and precision >= 0.7


def _codes(v) -> list[str]:
    out = []
    for r in v or []:
        c = r.get("nic_code") if isinstance(r, dict) else r
        if c:
            out.append(re.sub(r"\D", "", str(c)))
    return out


def matches(field: str, got, exp) -> bool:
    if field == "nic_codes":
        g, e = _codes(got), list(exp)
        return len(g) == len(e) and all(any(x.startswith(c) or c.startswith(x) for x in e) for c in g if c)
    if field in ("mobile_number",):
        return re.sub(r"\D", "", str(got))[-10:] == re.sub(r"\D", "", str(exp))[-10:]
    if field in TOKEN_FIELDS:
        return _token_match(str(got), str(exp))
    return norm(got) == norm(exp)


def outcome(field: str, got, exp, alts=None) -> str:
    if field == "document_type_as_shown":
        return "correct" if got == exp or got in (alts or []) else ("missing" if empty(got) else "wrong")
    if isinstance(exp, dict):
        if empty(got):
            return "correct" if exp.get("or_null") else "missing"
        txt = norm(json.dumps(got, ensure_ascii=False) if not isinstance(got, str) else got)
        return "correct" if any(norm(c) in txt for c in exp["contains_any"]) else "wrong"
    if empty(exp):
        return "correct" if empty(got) else "hallucinated"
    if empty(got):
        return "missing"
    return "correct" if matches(field, got, exp) else "wrong"


def load_gt(path: Path | None = None) -> dict:
    return json.loads((path or GT_PATH).read_text())["docs"]


def score(doc_type: str, extractions: dict, gt: dict) -> dict:
    """extractions: {filename: Extraction.to_dict() or {'values':...}}; returns per-file outcomes and summary."""
    files, tally = {}, {"correct": 0, "wrong": 0, "missing": 0, "hallucinated": 0}
    rule_tally = dict(tally)
    genuine_tally = dict(tally)
    for fname, g in gt[doc_type].items():
        ex = extractions.get(fname) or {}
        vals = ex.get("values") or {}
        outs = {}
        for f, exp in g["fields"].items():
            outs[f] = outcome(f, vals.get(f), exp, g.get("doc_type_alternatives"))
        files[fname] = {"actual_type": g["actual"], "extracted_type": vals.get("document_type_as_shown"),
                        "error": ex.get("error"), "outcomes": outs}
        genuine = g["actual"] == config_type_to_enum(doc_type) or g.get("doc_type_alternatives") is not None and g["actual"] == "iata_registration"
        for f, o in outs.items():
            tally[o] += 1
            if f in RULE_FIELDS[doc_type]:
                rule_tally[o] += 1
            if genuine:
                genuine_tally[o] += 1
    n = sum(tally.values())
    return {"files": files, "tally": tally, "score": round(tally["correct"] / n, 4) if n else None,
            "rule_field_tally": rule_tally, "rule_field_score": round(rule_tally["correct"] / max(1, sum(rule_tally.values())), 4),
            "genuine_docs_tally": genuine_tally,
            "genuine_docs_score": round(genuine_tally["correct"] / max(1, sum(genuine_tally.values())), 4)}


def config_type_to_enum(doc_type: str) -> str:
    return {"UDYAM_CERTIFICATE": "udyam_registration_certificate", "SHOP_ESTABLISHMENT": "shop_and_establishment_certificate",
            "TRADE_LICENSE": "trade_licence", "CERTIFICATE_OF_PRACTICE": "certificate_of_practice"}[doc_type]


def failures(result: dict) -> list[tuple[str, str, str]]:
    return [(f, fld, o) for f, r in result["files"].items() for fld, o in r["outcomes"].items() if o != "correct"]
