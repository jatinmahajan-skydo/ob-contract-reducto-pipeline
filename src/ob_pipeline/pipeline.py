"""Glue: run one case end to end (ingest -> extract -> skydo -> rules -> verdict -> report)."""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from . import config
from .context import CaseContext, SupportingStore
from .extract import Extraction, cached_extraction, extract_file, load_extraction_json
from .ingest import ingest_case
from .rules_engine import load_rules, run_rules
from .skydo_data import JsonSource, SkydoRecord, get_source
from .verdict import aggregate


def evaluate(extraction: Extraction | None, doc_type: str, exporter_id, *, skydo: SkydoRecord | None,
             review_date: date | None = None, supporting: SupportingStore | None = None, file_path: str | None = None,
             upload_time: datetime | None = None, resolvers: dict | None = None, rules_path: Path | None = None,
             file_info: dict | None = None) -> dict:
    review_date = review_date or date.today()
    rules = load_rules(doc_type, rules_path)
    ctx = CaseContext(exporter_id=config.eid(exporter_id), doc_type=doc_type, extraction=extraction, skydo=skydo,
                      supporting=supporting or SupportingStore(), resolvers=resolvers or {}, review_date=review_date,
                      dayfirst=config.DOC_TYPES[doc_type]["dayfirst"], file_path=file_path, upload_time=upload_time)
    results = run_rules(rules, ctx)
    return {
        "exporter_id": ctx.exporter_id, "doc_type": doc_type, "review_date": str(review_date),
        "rules_version": str(rules["version"]), "file": file_info or {"path": file_path},
        "skydo_source": skydo.source if skydo else None, "skydo_record": skydo.to_dict() if skydo else None,
        "extraction": extraction.to_dict() if extraction else None,
        "verdict": aggregate(results), "results": results,
    }


def run_case(exporter_id, doc_type: str, *, file: str | None = None, from_extraction: str | None = None,
             dry_run: bool = False, review_date: date | None = None, skydo_source: str | None = None,
             skydo_json: dict | None = None, s3_url: str | None = None, use_async: bool = False,
             citations: bool = True, upload_time: datetime | None = None) -> dict:
    """Extraction precedence: --from-extraction JSON > cached extraction > Reducto (skipped when dry_run)."""
    extras: dict = {}
    if file:
        p = Path(file)
        from .ingest import sha256_file
        info = {"path": str(p), "sha256": sha256_file(p), "source": "explicit"}
    else:
        fi = ingest_case(exporter_id, doc_type, s3_url=s3_url)
        info = fi.to_dict()
        p = Path(fi.path) if fi.path else None
    ex = None
    if from_extraction:
        ex, extras = load_extraction_json(from_extraction)
    elif p is not None:
        ex = cached_extraction(p, doc_type, citations)
        if ex is None and not dry_run:
            if info.get("supported") is False:
                raise RuntimeError(info.get("note"))
            ex = extract_file(p, doc_type, citations=citations, use_async=use_async)
    if ex is None:
        raise RuntimeError("no extraction: provide --from-extraction, a local file (not --dry-run), or a cached extraction")
    if skydo_json is not None or extras.get("skydo"):
        skydo = JsonSource(skydo_json or extras["skydo"]).get(exporter_id)
    else:
        skydo = get_source(skydo_source).get(exporter_id)
    rd = review_date or (date.fromisoformat(extras["review_date"]) if extras.get("review_date") else None)
    sup = SupportingStore(data=extras["supporting"]) if extras.get("supporting") else SupportingStore()
    return evaluate(ex, doc_type, exporter_id, skydo=skydo, review_date=rd, supporting=sup,
                    file_path=str(p) if p else extras.get("pdf_path"), upload_time=upload_time, file_info=info)
