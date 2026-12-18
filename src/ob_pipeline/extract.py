"""Stage 2: Reducto extraction (official SDK `reductoai`, import name `reducto`).

Flow per docs.reducto.ai: client.upload(file=Path) -> reducto:// file id -> client.extract.run(input=file_id,
instructions={schema, system_prompt}, settings={citations:{enabled, numerical_confidence}}).
Async: client.extract.run_job(...) then poll client.job.get(job_id) until Completed/Failed.
Results are cached in data/cache/<file sha256>/ keyed by schema+settings hash, so reruns are free.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import config
from .ingest import sha256_file

LOW_CONF_NUMERIC = 0.6


@dataclass
class Extraction:
    values: dict
    confidence: dict = field(default_factory=dict)  # dotted path -> 'high'|'low'|float
    meta: dict = field(default_factory=dict)

    def to_dict(self):
        return {"values": self.values, "confidence": self.confidence, "meta": self.meta}

    @staticmethod
    def from_dict(d: dict) -> "Extraction":
        return Extraction(d["values"], d.get("confidence", {}), d.get("meta", {}))


def schema_file(doc_type: str, schema_version: str | None = None) -> Path:
    """Contracts / utility bills: fixed path from DOC_TYPES (frozen). Supporting types: schemas/supporting/."""
    if doc_type in config.DOC_TYPES:
        return config.DOC_TYPES[doc_type]["schema"]
    if doc_type in config.SUPPORTING_EXTRACT_TYPES:
        return config.supporting_schema_path(doc_type, schema_version)
    raise ValueError(f"no schema for doc type {doc_type!r}")


def load_schema(doc_type: str, schema_version: str | None = None) -> dict:
    return json.loads(schema_file(doc_type, schema_version).read_text())["instructions"]


def schema_hash(instructions: dict, settings: dict) -> str:
    blob = json.dumps({"i": instructions, "s": settings}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:10]


def _is_leaf(x) -> bool:
    return isinstance(x, dict) and "value" in x and "citations" in x


def _conf_of(citations) -> float | str | None:
    vals = []
    for c in citations or []:
        c = c if isinstance(c, dict) else getattr(c, "__dict__", {})
        if c.get("confidence") is not None:
            vals.append(c["confidence"])
    if not vals:
        return None
    nums = [v for v in vals if isinstance(v, (int, float))]
    if nums:
        return min(nums)
    return "low" if "low" in vals else "high"


def unwrap(result, path: str = "", conf: dict | None = None):
    """Strip Reducto citation wrappers: returns (plain values, {dotted_path: confidence})."""
    conf = {} if conf is None else conf
    if isinstance(result, list) and path == "" and len(result) == 1:
        result = result[0]
    if _is_leaf(result):
        c = _conf_of(result["citations"])
        if c is not None:
            conf[path] = c
        return unwrap(result["value"], path, conf)[0], conf
    if isinstance(result, dict):
        return {k: unwrap(v, f"{path}.{k}" if path else k, conf)[0] for k, v in result.items()}, conf
    if isinstance(result, list):
        return [unwrap(v, f"{path}[{i}]", conf)[0] for i, v in enumerate(result)], conf
    return result, conf


def is_low(c) -> bool:
    return c == "low" or (isinstance(c, (int, float)) and c < LOW_CONF_NUMERIC)


def _to_plain(obj):
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    return json.loads(json.dumps(obj, default=str))


def _retry(fn, attempts: int = 5, base: float = 2.0):
    last = None
    for i in range(attempts):
        try:
            return fn()
        except Exception as e:  # retry on network/429/5xx only
            code = getattr(e, "status_code", None)
            name = type(e).__name__
            retryable = code in (408, 409, 429) or (isinstance(code, int) and code >= 500) or "Connection" in name or "Timeout" in name
            if not retryable or i == attempts - 1:
                raise
            last = e
            time.sleep(base * (2 ** i))
    raise last  # pragma: no cover


def extract_file(path: str | Path, doc_type: str, *, citations: bool = True, use_async: bool = False,
                 force: bool = False, poll_every: float = 2.0, timeout_s: float = 600,
                 schema_version: str | None = None, instructions: dict | None = None,
                 cache_tag: str | None = None) -> Extraction:
    """instructions / cache_tag: used by the Reducto-led contract test (reducto_led.py) to pass a per-exporter prompt and
    keep its results in their own cache files (<cache_tag>.<hash>.*.json), apart from the rule-based run."""
    path = Path(path)
    instructions = instructions or load_schema(doc_type, schema_version)
    settings = {"citations": {"enabled": True, "numerical_confidence": True}} if citations else {}
    sha = sha256_file(path)
    cdir = config.CACHE_DIR / sha
    key = schema_hash(instructions, settings)
    name = cache_tag or doc_type
    structured_p, raw_p = cdir / f"{name}.{key}.structured.json", cdir / f"{name}.{key}.raw.json"
    if structured_p.exists() and not force:
        return Extraction.from_dict(json.loads(structured_p.read_text()))

    api_key = config.env("REDUCTO_API_KEY")
    if not api_key:
        raise RuntimeError("REDUCTO_API_KEY not set (and no cached extraction for this file)")
    from reducto import Reducto

    client = Reducto(api_key=api_key, max_retries=2)
    up = _retry(lambda: client.upload(file=path))
    kwargs = dict(input=up.file_id, instructions=instructions)
    if settings:
        kwargs["settings"] = settings
    if use_async:
        sub = _retry(lambda: client.extract.run_job(**kwargs))
        t0 = time.time()
        while True:
            job = _retry(lambda: client.job.get(sub.job_id))
            if job.status == "Completed":
                resp = job.result
                break
            if job.status == "Failed":
                raise RuntimeError(f"Reducto job failed: {getattr(job, 'error', '')}")
            if time.time() - t0 > timeout_s:
                raise TimeoutError("Reducto job timed out")
            time.sleep(poll_every)
        raw = _to_plain(resp)
        result = raw.get("result", raw) if isinstance(raw, dict) else raw
    else:
        resp = _retry(lambda: client.extract.run(**kwargs))
        raw = _to_plain(resp)
        result = raw["result"]
    values, conf = unwrap(result)
    ex = Extraction(values, conf, {"sha256": sha, "doc_type": doc_type, "settings_hash": key,
                                   "job_id": raw.get("job_id") if isinstance(raw, dict) else None,
                                   "usage": raw.get("usage") if isinstance(raw, dict) else None,
                                   "citations": citations, "extracted_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    cdir.mkdir(parents=True, exist_ok=True)
    raw_p.write_text(json.dumps(raw, indent=1))
    structured_p.write_text(json.dumps(ex.to_dict(), indent=1))
    return ex


def cached_extraction(path: str | Path, doc_type: str, citations: bool = True,
                      schema_version: str | None = None) -> Extraction | None:
    instructions = load_schema(doc_type, schema_version)
    settings = {"citations": {"enabled": True, "numerical_confidence": True}} if citations else {}
    p = config.CACHE_DIR / sha256_file(Path(path)) / f"{doc_type}.{schema_hash(instructions, settings)}.structured.json"
    return Extraction.from_dict(json.loads(p.read_text())) if p.exists() else None


def load_extraction_json(path: str | Path) -> tuple[Extraction, dict]:
    """--from-extraction: accepts a wrapper {values, confidence, skydo?, supporting?, review_date?} or a plain
    schema-shaped dict or a raw Reducto result (list / citation-wrapped)."""
    d = json.loads(Path(path).read_text())
    extras = {k: d[k] for k in ("skydo", "supporting", "review_date", "pdf_path", "upload_time") if isinstance(d, dict) and k in d}
    if isinstance(d, dict) and isinstance(d.get("values"), dict):
        return Extraction(d["values"], d.get("confidence", {}), {"from": str(path)}), extras
    if isinstance(d, dict) and isinstance(d.get("result"), (dict, list)):
        d = d["result"]
    values, conf = unwrap(d)
    return Extraction(values, conf, {"from": str(path)}), extras
