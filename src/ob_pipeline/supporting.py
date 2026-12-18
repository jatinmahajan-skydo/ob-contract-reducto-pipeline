"""Supporting-document extraction -> the shape the rules engine reads.

Each supporting schema (schemas/supporting/<type>.json) has its own field names; the engine's SupportingStore expects
data/supporting/<exporter_id>/<DOC_TYPE>.json = {holder_name, business_name, address, pin_code, valid_until}.
This module maps one to the other (schemas stay frozen/hand-tuned), flags mis-typed uploads via `document_type_as_shown`
and writes the files. Values are passed through exactly as extracted (no normalisation)."""
from __future__ import annotations

import json
from pathlib import Path

from . import config

# engine key -> extraction field, per supporting doc type (None = the document has no such concept)
FIELD_MAP: dict[str, dict[str, str | None]] = {
    "UDYAM_CERTIFICATE": {"holder_name": "owner_name", "business_name": "enterprise_name", "address": "official_address",
                          "pin_code": "pin_code", "valid_until": None},  # Udyam certificates do not expire
    "SHOP_ESTABLISHMENT": {"holder_name": "owner_name", "business_name": "establishment_name", "address": "establishment_address",
                           "pin_code": "pin_code", "valid_until": "valid_until",
                           "issuing_state": "issuing_state", "validity_statement": "validity_statement"},
    "TRADE_LICENSE": {"holder_name": "holder_name", "business_name": "business_name", "address": "business_address",
                      "pin_code": "pin_code", "valid_until": "valid_until"},
    "CERTIFICATE_OF_PRACTICE": {"holder_name": "holder_name", "business_name": None, "address": "address",
                                "pin_code": "pin_code", "valid_until": "valid_until"},
}
# document_type_as_shown values accepted for each declared type
ACCEPTED_TYPES: dict[str, set[str]] = {
    "UDYAM_CERTIFICATE": {"udyam_registration_certificate", "udyog_aadhaar_memorandum"},
    "SHOP_ESTABLISHMENT": {"shop_and_establishment_certificate"},
    "TRADE_LICENSE": {"trade_licence", "iata_registration"},
    "CERTIFICATE_OF_PRACTICE": {"certificate_of_practice"},
}


def _clean(v):
    if v is None:
        return None
    if isinstance(v, str):
        v = v.strip()
        return v or None
    return v


def check_type(doc_type: str, values: dict) -> tuple[bool, str | None]:
    """(ok, shown). ok is False when the document says it is something else, or the type could not be determined."""
    shown = _clean((values or {}).get("document_type_as_shown"))
    return (shown in ACCEPTED_TYPES[doc_type], shown)


def map_extraction(doc_type: str, values: dict) -> dict:
    """Engine shape {holder_name, business_name, address, pin_code, valid_until} from an extraction's values."""
    if doc_type not in FIELD_MAP:
        raise ValueError(f"no supporting mapping for {doc_type!r}")
    values = values or {}
    return {k: (_clean(values.get(src)) if src else None) for k, src in FIELD_MAP[doc_type].items()}


def write_supporting(exporter_id, doc_type: str, values: dict, root: Path | None = None, meta: dict | None = None) -> Path | None:
    """Write data/supporting/<exporter_id>/<DOC_TYPE>.json unless the document is mis-typed. Returns the path or None."""
    ok, _ = check_type(doc_type, values)
    if not ok:
        return None
    root = root or config.SUPPORTING_DIR
    p = root / config.eid(exporter_id) / f"{doc_type}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    rec = map_extraction(doc_type, values)
    if meta:
        rec["_meta"] = meta
    p.write_text(json.dumps(rec, indent=1, ensure_ascii=False))
    return p


def parse_name(path: Path) -> tuple[str, str] | None:
    """'<exporter_id>_supporting_<DOC_TYPE>.<ext>' -> (exporter_id, DOC_TYPE)."""
    if "_supporting_" not in path.name:
        return None
    eid, rest = path.name.split("_supporting_", 1)
    dt = rest.rsplit(".", 1)[0].upper()
    return (eid, dt) if dt in FIELD_MAP else None


def process_dir(docs_dir: Path | None = None, root: Path | None = None, schema_version: str | None = None,
                cached_only: bool = False) -> dict:
    """Extract every docs/supporting file with its declared type's schema, write the engine files, record mis-typed uploads
    in <root>/mistyped.json. Returns {'written': [...], 'mistyped': [...], 'errors': [...]}."""
    from .extract import cached_extraction, extract_file

    docs_dir = docs_dir or config.DOCS_DIR / "supporting"
    root = root or config.SUPPORTING_DIR
    out = {"written": [], "mistyped": [], "errors": []}
    for f in sorted(docs_dir.iterdir()):
        pn = parse_name(f)
        if not pn:
            continue
        eid, dt = pn
        try:
            ex = cached_extraction(f, dt, schema_version=schema_version) if cached_only else extract_file(f, dt, schema_version=schema_version)
            if ex is None:
                out["errors"].append({"file": f.name, "error": "no cached extraction"})
                continue
            ok, shown = check_type(dt, ex.values)
            if ok:
                write_supporting(eid, dt, ex.values, root, {"file": f.name, "document_type_as_shown": shown,
                                                            "schema_version": schema_version or "final"})
                out["written"].append({"exporter_id": eid, "doc_type": dt, "file": f.name})
            else:
                out["mistyped"].append({"exporter_id": eid, "declared_type": dt, "shown_type": shown, "file": f.name})
        except Exception as e:  # keep going; report
            out["errors"].append({"file": f.name, "error": f"{type(e).__name__}: {str(e)[:150]}"})
    root.mkdir(parents=True, exist_ok=True)
    (root / "mistyped.json").write_text(json.dumps(out["mistyped"], indent=1))
    return out
