"""Shop and Establishment validity by state (rules/shop_establishment_validity.yaml).

Used by UB-10 when a certificate carries no expiry date: a certificate whose state is listed as `perpetual`
with medium/high confidence counts as valid; every other state (renewal required, varies, unclear, low confidence),
and a certificate whose state cannot be read, goes to manual review. The table is DRAFT research from public web
sources, not yet reviewed by compliance; set `enabled: false` in the YAML to switch it off.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from . import config

TABLE = config.RULES_DIR / "shop_establishment_validity.yaml"
PERPETUAL_WORDS = re.compile(r"\b(permanent|permanently|lifetime|life\s*time|perpetual|no renewal|until (?:closure|cancell?ed|revoked)|till (?:closure|cancell?ed))\b", re.I)
SAFE_CONFIDENCE = ("medium", "high")


@dataclass
class Assessment:
    outcome: str          # pass | needs_review
    reason: str
    how: str              # short category for the per-pair view (no customer data)


@lru_cache(maxsize=1)
def load(path: str | None = None) -> dict:
    p = Path(path) if path else TABLE
    return yaml.safe_load(p.read_text()) if p.exists() else {"enabled": False, "states": {}}


def enabled() -> bool:
    return bool(load().get("enabled"))


def lookup(state_text: str | None) -> tuple[str, dict] | None:
    """Longest table state name contained in the text ('Government of Telangana' -> Telangana)."""
    if not state_text:
        return None
    t = " " + re.sub(r"[^a-z& ]+", " ", state_text.lower()) + " "
    best = None
    for name, row in load()["states"].items():
        n = " " + re.sub(r"[^a-z& ]+", " ", name.lower()).replace(" and ", " and ") + " "
        if n in t and (best is None or len(name) > len(best[0])):
            best = (name, row)
    return best


def assess_no_expiry(doc: dict | None) -> Assessment:
    doc = doc or {}
    stmt = doc.get("validity_statement")
    if stmt and PERPETUAL_WORDS.search(str(stmt)):
        return Assessment("pass", "no expiry date, but the certificate itself says it does not expire", "certificate says it never expires")
    hit = lookup(doc.get("issuing_state"))
    if hit is None:
        return Assessment("needs_review", "no expiry date and the issuing state is missing or not in the state table: a person must "
                          "confirm whether this certificate expires", "no expiry date; state not found")
    name, row = hit
    v, c = row.get("validity"), row.get("confidence")
    if v == "perpetual" and c in SAFE_CONFIDENCE:
        return Assessment("pass", f"no expiry date; {name} certificates do not expire (state table, {c} confidence)",
                          f"no expiry date; state never expires ({c} confidence)")
    return Assessment("needs_review", f"no expiry date; state table says {name} is '{v}' with {c} confidence: a person must confirm",
                      f"no expiry date; state table says {v} ({c} confidence)")
