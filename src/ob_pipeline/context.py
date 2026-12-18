"""Shared types for the rules engine."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Callable

from . import config
from .extract import Extraction, is_low
from .skydo_data import SkydoRecord

OUTCOMES = ("pass", "fail", "needs_review", "not_evaluable")


@dataclass
class Out:
    outcome: str
    reason: str
    expected: Any = None
    actual: Any = None
    pairs: list | None = None  # per-comparison detail (categories only, never values); see rules_engine.build_pairs


@dataclass
class Field:
    name: str
    value: Any
    conf: Any = None

    @property
    def present(self) -> bool:
        v = self.value
        return not (v is None or (isinstance(v, str) and not v.strip()) or (isinstance(v, (list, dict)) and not v))

    @property
    def low(self) -> bool:
        return is_low(self.conf)


@dataclass
class Right:
    values: list[tuple[str, Any]] = field(default_factory=list)  # (label, value)
    unavailable: str | None = None
    missing: list[str] = field(default_factory=list)  # labels of fields on documents that ARE on file but empty


class SupportingStore:
    """Supporting-document extractions by exporter, normalised to
    {holder_name, business_name, address, pin_code, valid_until}. Default store reads
    data/supporting/<exporter_id>/<DOC_TYPE>.json. Produce those from Reducto extractions of the
    Udyam / Shop&Establishment / Trade Licence / Gumasta / Certificate of Practice docs once schemas exist."""

    def __init__(self, root: Path | None = None, data: dict | None = None):
        self.root = root or config.SUPPORTING_DIR
        self.data = data  # {doc_type: {...}} for one exporter (tests / --from-extraction)

    def get(self, exporter_id, doc_type: str) -> dict | None:
        if self.data is not None:
            return self.data.get(doc_type)
        p = self.root / config.eid(exporter_id) / f"{doc_type}.json"
        return json.loads(p.read_text()) if p.exists() else None


@dataclass
class ResolverResult:
    values: list[tuple[str, Any]] = field(default_factory=list)
    unavailable: str | None = None


@dataclass
class CaseContext:
    exporter_id: str
    doc_type: str
    extraction: Extraction | None
    skydo: SkydoRecord | None = None
    supporting: SupportingStore | None = None
    resolvers: dict[str, Callable] = field(default_factory=dict)
    review_date: date = field(default_factory=date.today)
    dayfirst: bool = True
    file_path: str | None = None
    upload_time: Any = None  # datetime of upload, if known

    def field(self, name: str) -> Field:
        """Dotted path into the extraction; dict values return their children's lowest confidence."""
        cur: Any = self.extraction.values if self.extraction else {}
        for part in name.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
        conf = self.extraction.confidence if self.extraction else {}
        c = conf.get(name)
        if c is None:
            kids = [v for k, v in conf.items() if k.startswith(name + ".")]
            lows = [k for k in kids if is_low(k)]
            c = lows[0] if lows else (kids[0] if kids else None)
        return Field(name, cur, c)
