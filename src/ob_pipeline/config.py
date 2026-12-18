"""Paths and environment. Secrets are read from .env / environment and never printed."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

DOCS_DIR = ROOT / "docs"
CACHE_DIR = ROOT / "data" / "cache"
SUPPORTING_DIR = ROOT / "data" / "supporting"
OUT_DIR = ROOT / "out"
RULES_DIR = ROOT / "rules"
SCHEMAS_DIR = ROOT / "schemas"
TEST_SET = ROOT / "data" / "test_set.xlsx"
RULES_XLSX = RULES_DIR / "cross_validation_rules.xlsx"
# Contract rules come from the workbook the user supplied on 2026-12-16; its other tabs' changes are NOT applied.
CONTRACT_RULES_XLSX = RULES_DIR / "cross_validation_rules_contract_20261216.xlsx"

# doc type (system) -> (schema file, rules file, local folder names accepted under docs/)
DOC_TYPES = {
    "CONTRACT_AGREEMENT": {
        "schema": SCHEMAS_DIR / "contract.json",
        "rules": RULES_DIR / "contract.yaml",
        "rules_xlsx": CONTRACT_RULES_XLSX,
        "prefix": "CON",
        "dirs": ["contract_agreement", "contract", "CONTRACT_AGREEMENT"],
        "dayfirst": False,  # overseas (mostly US) buyers; ambiguity is still flagged
    },
    "UTILITY_BILL": {
        "schema": SCHEMAS_DIR / "utility_bill.json",
        "rules": RULES_DIR / "utility_bill.yaml",
        "prefix": "UB",
        "dirs": ["utility_bill", "UTILITY_BILL"],
        "dayfirst": True,  # Indian bills
    },
}
SUPPORTING_SCHEMAS_DIR = SCHEMAS_DIR / "supporting"
SUPPORTING_DOC_TYPES = {
    "UDYAM_CERTIFICATE": ["udyam_certificate", "UDYAM_CERTIFICATE"],
    "SHOP_ESTABLISHMENT": ["shop_establishment", "SHOP_ESTABLISHMENT"],
    "TRADE_LICENSE": ["trade_license", "trade_licence", "TRADE_LICENSE"],
    "GUMASTA_REGISTRATION": ["gumasta_registration", "GUMASTA_REGISTRATION"],
    "CERTIFICATE_OF_PRACTICE": ["certificate_of_practice", "CERTIFICATE_OF_PRACTICE"],
}


def env(name: str) -> str | None:
    v = os.environ.get(name)
    return v if v else None


def env_set(name: str) -> bool:
    return env(name) is not None


def normalize_doc_type(s: str) -> str:
    s = s.strip().upper().replace(" ", "_")
    aliases = {"CONTRACT": "CONTRACT_AGREEMENT", "UTILITY": "UTILITY_BILL"}
    s = aliases.get(s, s)
    if s not in DOC_TYPES:
        raise ValueError(f"unsupported doc type {s!r}; supported: {sorted(DOC_TYPES)}")
    return s


def eid(x) -> str:
    """Exporter ids come as 100001.0 from Excel; normalise to '100001'."""
    s = str(x).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s


# Supporting-document types that have an extraction schema (schemas/supporting/<type lower>[.vN].json).
SUPPORTING_EXTRACT_TYPES = ["UDYAM_CERTIFICATE", "SHOP_ESTABLISHMENT", "TRADE_LICENSE", "CERTIFICATE_OF_PRACTICE"]


def supporting_schema_path(doc_type: str, version: str | None = None) -> Path:
    """version None -> final schema `<type>.json`; 'v1' -> `<type>.v1.json`."""
    stem = doc_type.lower() + (f".{version}" if version else "")
    return SUPPORTING_SCHEMAS_DIR / f"{stem}.json"
