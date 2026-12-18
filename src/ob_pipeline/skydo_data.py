"""Stage 4: Skydo-side data for an exporter. Sources: metabase (REST) or fixture (test_set.xlsx).

Select with SKYDO_SOURCE=fixture|metabase (default: metabase if METABASE_URL+METABASE_API_KEY are set,
else fixture) or the --skydo-source CLI flag.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

import openpyxl

from . import config
from .mb_client import MetabaseClient

EXPORTER_SQL = """
SELECT e.id                      AS exporter_id,
       e.business_legal_name     AS business_legal_name,
       e.correspondent_name      AS correspondent_name,
       e.business_pan            AS business_pan,
       e.communication_address   AS communication_address,
       e.business_type           AS business_type,
       e.gstin                   AS gstin,
       ebd.business_description  AS business_description
FROM exporter e
LEFT JOIN exporter_business_description ebd ON ebd.exporter_id = e.id
WHERE e.id IN ({ids})
"""
USER_SQL = """
SELECT id, exporter_id, created_at, full_name, registered_name, phone_number, preferred_calling_number, email_address,
       pan_number, is_ubo, is_director
FROM exporter_user
WHERE exporter_id IN ({ids}) AND COALESCE(is_deleted, false) = false
"""
UBO_SQL = """
SELECT exporter_id, full_name, pan_fetched_name, pan, is_primary
FROM ubo_details
WHERE exporter_id IN ({ids}) AND COALESCE(is_deleted, false) = false
"""
GST_SQL = """
SELECT exporter_id, address, street, city, state, pin_code, entry_type, auth_status
FROM gst_details
WHERE exporter_id IN ({ids}) AND COALESCE(is_deleted, false) = false
"""
# Several UBO rows not separated by ubo_details.is_primary + PAN: earliest created_at, then id.


@dataclass
class SkydoRecord:
    exporter_id: str
    business_legal_name: str | None = None  # falls back to exporter.correspondent_name when blank
    business_pan: str | None = None
    communication_address: str | None = None
    business_type: str | None = None
    gstin: str | None = None
    gst_address: str | None = None                  # principal-place-of-business address from gst_details (PRIMARY row)
    business_description: str | None = None
    correspondent_name: str | None = None
    proprietor_name: str | None = None              # registered_name, else full_name
    proprietor_registered_name: str | None = None   # exporter_user.registered_name (name fetched from PAN)
    proprietor_full_name: str | None = None         # exporter_user.full_name
    phone: str | None = None
    email: str | None = None
    proprietor_note: str | None = None              # why the proprietor could not be resolved, if so
    source: str = "unknown"

    def to_dict(self):
        return asdict(self)


def _clean(v):
    if v is None:
        return None
    s = str(v).strip()
    return None if s == "" or s.lower() in ("not on file", "none", "nan", "null") else s


def pick_proprietor(users: list[dict], ubos: list[dict] | None = None) -> tuple[dict | None, str | None]:
    """Approved rule: exporter_user row with is_ubo (not deleted). Several -> the one whose PAN matches the
    primary ubo_details row, else earliest created_at then id; if none has is_ubo, the only remaining row; otherwise
    unresolved (needs_review)."""
    rows = [u for u in users if not u.get("is_deleted")]
    ubo_rows = [u for u in rows if u.get("is_ubo") in (True, 1, "true", "t")]
    if len(ubo_rows) == 1:
        return ubo_rows[0], None
    if len(ubo_rows) > 1:
        prim = [b for b in (ubos or []) if b.get("is_primary") in (True, 1, "true", "t") and b.get("pan")]
        for b in prim:
            hit = [u for u in ubo_rows if u.get("pan_number") and u["pan_number"].upper() == str(b["pan"]).upper()]
            if len(hit) == 1:
                return hit[0], None
        key = lambda u: (u.get("created_at") is None, str(u.get("created_at") or ""), u.get("id") is None, u.get("id") or 0)
        return sorted(ubo_rows, key=key)[0], None
    if len(rows) == 1:
        return rows[0], None
    return None, "no UBO row and " + ("no user rows" if not rows else "several user rows")


def pick_gst_address(rows: list[dict]) -> str | None:
    """PRIMARY gst_details row (ACTIVE first), joined into one address string with its PIN."""
    if not rows:
        return None
    key = lambda g: (str(g.get("entry_type") or "").upper() != "PRIMARY", str(g.get("auth_status") or "").upper() != "ACTIVE")
    g = sorted(rows, key=key)[0]
    if str(g.get("entry_type") or "").upper() != "PRIMARY":
        return None
    parts = [_clean(g.get(k)) for k in ("address", "street", "city", "state", "pin_code")]
    text = ", ".join(p for p in dict.fromkeys(parts) if p)
    return text or None


def build_record(exporter_row: dict | None, users: list[dict], ubos: list[dict] | None = None, source="metabase",
                 gst_rows: list[dict] | None = None) -> SkydoRecord | None:
    if exporter_row is None:
        return None
    r = exporter_row
    rec = SkydoRecord(exporter_id=config.eid(r["exporter_id"]), source=source,
                      business_legal_name=_clean(r.get("business_legal_name")) or _clean(r.get("correspondent_name")),
                      correspondent_name=_clean(r.get("correspondent_name")),
                      **{k: _clean(r.get(k)) for k in ("business_pan", "communication_address", "business_type", "gstin",
                                                        "business_description")})
    rec.gst_address = pick_gst_address(gst_rows or [])
    u, note = pick_proprietor(users, ubos)
    rec.proprietor_note = note
    if u:
        rec.proprietor_registered_name = _clean(u.get("registered_name"))
        rec.proprietor_full_name = _clean(u.get("full_name"))
        rec.proprietor_name = rec.proprietor_registered_name or rec.proprietor_full_name
        rec.phone = _clean(u.get("preferred_calling_number")) or _clean(u.get("phone_number"))
        rec.email = _clean(u.get("email_address"))
    return rec


class MetabaseSource:
    name = "metabase"
    CHUNK = 200

    def __init__(self, client: MetabaseClient | None = None, cache_dir: Path | None = None):
        self.client = client or MetabaseClient()
        self.cache = (cache_dir or config.CACHE_DIR / "metabase")
        self.cache.mkdir(parents=True, exist_ok=True)

    def _path(self, e: str) -> Path:
        return self.cache / f"exporter_v2_{e}.json"

    def _read(self, e: str):
        p = self._path(e)
        if not p.exists():
            return False, None
        d = json.loads(p.read_text())
        return True, (SkydoRecord(**d) if d else None)

    def get_many(self, exporter_ids, refresh: bool = False) -> dict[str, SkydoRecord | None]:
        """Cached on disk per exporter_id (misses too); uncached ids are fetched in IN(...) batches."""
        ids = list(dict.fromkeys(config.eid(i) for i in exporter_ids))
        out, missing = {}, []
        for e in ids:
            hit, rec = (False, None) if refresh else self._read(e)
            if hit:
                out[e] = rec
            else:
                missing.append(e)
        for i in range(0, len(missing), self.CHUNK):
            chunk = [int(x) for x in missing[i:i + self.CHUNK]]  # int() makes the inlined list injection-proof
            lst = ", ".join(str(x) for x in chunk)
            ex = {config.eid(r["exporter_id"]): r for r in self.client.query(EXPORTER_SQL.format(ids=lst))}
            users: dict[str, list] = {}
            for r in self.client.query(USER_SQL.format(ids=lst)):
                users.setdefault(config.eid(r["exporter_id"]), []).append(r)
            ubos: dict[str, list] = {}
            for r in self.client.query(UBO_SQL.format(ids=lst)):
                ubos.setdefault(config.eid(r["exporter_id"]), []).append(r)
            gst: dict[str, list] = {}
            for r in self.client.query(GST_SQL.format(ids=lst)):
                gst.setdefault(config.eid(r["exporter_id"]), []).append(r)
            for x in chunk:
                e = str(x)
                rec = build_record(ex.get(e), users.get(e, []), ubos.get(e, []), gst_rows=gst.get(e, []))
                self._path(e).write_text(json.dumps(rec.to_dict() if rec else None))
                out[e] = rec
        return out

    def get(self, exporter_id) -> SkydoRecord | None:
        e = config.eid(exporter_id)
        return self.get_many([e])[e]


def _sheet_rows(ws):
    rows = list(ws.iter_rows(values_only=True))
    for i, r in enumerate(rows):
        if r and any(str(c or "").strip() == "Exporter ID" for c in r):
            hdr = [str(c or "").strip() for c in r]
            return [dict(zip(hdr, rr)) for rr in rows[i + 1:] if any(c is not None for c in rr)]
    return []


@lru_cache(maxsize=2)
def _load_fixture(path: str) -> dict[str, SkydoRecord]:
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    recs: dict[str, SkydoRecord] = {}

    def rec(e):
        return recs.setdefault(e, SkydoRecord(exporter_id=e, source="fixture:test_set.xlsx"))

    for sheet in ("Contract Agreement", "Utility Bill", "Utility Bill Cross-Val Sample"):
        if sheet in wb.sheetnames:
            for r in _sheet_rows(wb[sheet]):
                e = config.eid(r.get("Exporter ID"))
                x = rec(e)
                x.business_legal_name = x.business_legal_name or _clean(r.get("Exporter Name"))
                x.business_type = x.business_type or _clean(r.get("Business Type"))
    if "Contract Pipeline Sample" in wb.sheetnames:
        for r in _sheet_rows(wb["Contract Pipeline Sample"]):
            x = rec(config.eid(r.get("Exporter ID")))
            for k, v in r.items():
                if k.startswith("Skydo name"):
                    x.business_legal_name = _clean(v) or x.business_legal_name
                elif k.startswith("Skydo address"):
                    x.communication_address = _clean(v)
                elif k.startswith("Business description"):
                    x.business_description = _clean(v)
    wb.close()
    return recs


class FixtureSource:
    """Reads the labelled test set. Address/description only exist for the 10 contract sample exporters;
    utility-bill rows carry name + business type only (so UB-14 is not_evaluable offline)."""
    name = "fixture"

    def __init__(self, path: Path | str | None = None):
        self.path = str(path or config.TEST_SET)

    def get(self, exporter_id) -> SkydoRecord | None:
        return _load_fixture(self.path).get(config.eid(exporter_id))


class JsonSource:
    """Skydo record(s) supplied directly (tests, --skydo-json)."""
    name = "json"

    def __init__(self, data: dict):
        self.data = data

    def get(self, exporter_id):
        d = {k: v for k, v in self.data.items() if k in SkydoRecord.__dataclass_fields__}
        d.setdefault("exporter_id", config.eid(exporter_id))
        d["source"] = "json"
        return SkydoRecord(**d)


def get_source(name: str | None = None):
    name = name or config.env("SKYDO_SOURCE")
    if not name:
        name = "metabase" if (config.env_set("METABASE_URL") and config.env_set("METABASE_API_KEY")) else "fixture"
    if name == "metabase":
        return MetabaseSource()
    if name == "fixture":
        return FixtureSource()
    raise ValueError(f"unknown skydo source {name}")


def load_skydo_record(exporter_id, source: str | None = None) -> SkydoRecord | None:
    return get_source(source).get(exporter_id)
