"""CLI: uv run python -m ob_pipeline <command> ...  (see README.md)"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date

from . import config


def _doc(a):
    return config.normalize_doc_type(a.doc_type)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ob_pipeline")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def case_args(p):
        p.add_argument("--exporter", required=True)
        p.add_argument("--doc-type", required=True, help="CONTRACT_AGREEMENT | UTILITY_BILL")

    p = sub.add_parser("ingest", help="resolve a case to a local file and hash it")
    case_args(p)
    p.add_argument("--s3-url")

    p = sub.add_parser("extract", help="run Reducto on a file (cached by hash)")
    p.add_argument("--doc-type", required=True)
    p.add_argument("--file")
    p.add_argument("--exporter")
    p.add_argument("--async", dest="use_async", action="store_true")
    p.add_argument("--no-citations", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--schema-version", help="supporting types only: v1, v2, ... (default: final schemas/supporting/<type>.json)")

    p = sub.add_parser("skydo", help="show Skydo-side data for an exporter")
    p.add_argument("--exporter", help="one id, or comma-separated ids (batched, one Metabase query set)")
    p.add_argument("--source", choices=["fixture", "metabase"])
    p.add_argument("--check", action="store_true", help="verify Metabase connectivity (SELECT 1); skipped if no key")
    p.add_argument("--refresh", action="store_true", help="ignore the on-disk Metabase cache")

    sub.add_parser("import-rules", help="regenerate rules/*.yaml from the xlsx")

    p = sub.add_parser("run", help="full case: ingest/extract/rules/verdict/report")
    case_args(p)
    p.add_argument("--file")
    p.add_argument("--from-extraction", help="saved extraction JSON (no Reducto call)")
    p.add_argument("--dry-run", action="store_true", help="never call Reducto; use cached/--from-extraction only")
    p.add_argument("--review-date", help="YYYY-MM-DD (default today)")
    p.add_argument("--skydo-source", choices=["fixture", "metabase"])
    p.add_argument("--skydo-json", help="JSON file with Skydo record fields")
    p.add_argument("--s3-url")
    p.add_argument("--async", dest="use_async", action="store_true")
    p.add_argument("--no-citations", action="store_true")
    p.add_argument("--quiet", action="store_true")

    p = sub.add_parser("supporting", help="extract docs/supporting/*, write data/supporting/<id>/<TYPE>.json, list mis-typed uploads")
    p.add_argument("--schema-version", help="v1, v2, ... (default: final schemas/supporting/<type>.json)")
    p.add_argument("--cached-only", action="store_true")

    p = sub.add_parser("eval", help="run labelled test-set rows that have local files")
    p.add_argument("--doc-type", default="both")
    p.add_argument("--split", choices=["test", "train", "all"], default="test")
    p.add_argument("--cached-only", action="store_true", help="do not call Reducto")
    p.add_argument("--review-date", default="row", help="'row' (Correct: doc last updated; Incorrect: last rejection email), 'updated', 'closed', 'today' or YYYY-MM-DD")
    p.add_argument("--limit", type=int)

    p = sub.add_parser("crossval-matrix", help="write out/crossval_matrix.json (anonymised per-pair cross-validation detail) from cached data; never calls Reducto")
    p.add_argument("--doc-type", default="both")
    p.add_argument("--review-date", default="row", help="as for eval")
    p.add_argument("--skydo-source", choices=["fixture", "metabase"])
    p.add_argument("--out", help="default out/crossval_matrix.json")

    a = ap.parse_args(argv)

    if a.cmd == "import-rules":
        from .import_rules import main as m
        m([])
        return 0
    if a.cmd == "ingest":
        from .ingest import ingest_case
        print(json.dumps(ingest_case(a.exporter, _doc(a), a.s3_url).to_dict(), indent=1))
        return 0
    if a.cmd == "skydo":
        from .skydo_data import get_source
        if a.check:
            if not config.env_set("METABASE_API_KEY"):
                print("skipped: METABASE_API_KEY is empty")
                return 0
            from .mb_client import MetabaseClient
            try:
                ok = MetabaseClient().check()
            except Exception as e:
                print(f"metabase check FAILED: {type(e).__name__}: {str(e)[:150]}")
                return 1
            print("metabase check ok" if ok else "metabase check FAILED: unexpected result")
            return 0 if ok else 1
        if not a.exporter:
            print("--exporter required", file=sys.stderr)
            return 2
        src = get_source(a.source)
        ids = [x.strip() for x in a.exporter.split(",") if x.strip()]
        if hasattr(src, "get_many"):
            recs = src.get_many(ids, refresh=a.refresh)
        else:
            recs = {config.eid(i): src.get(i) for i in ids}
        out = {k: (v.to_dict() if v else None) for k, v in recs.items()}
        print(json.dumps(out if len(ids) > 1 else next(iter(out.values())), indent=1, ensure_ascii=False))
        return 0
    if a.cmd == "extract":
        from .extract import extract_file
        from .ingest import find_local
        raw_dt = a.doc_type.strip().upper().replace(" ", "_")
        dt = raw_dt if raw_dt in config.SUPPORTING_EXTRACT_TYPES else config.normalize_doc_type(a.doc_type)
        f = a.file or (find_local(a.exporter, dt) if a.exporter else None)
        if not f:
            print("no file: pass --file or --exporter with a file under docs/", file=sys.stderr)
            return 2
        ex = extract_file(f, dt, citations=not a.no_citations, use_async=a.use_async, force=a.force,
                          schema_version=a.schema_version)
        print(json.dumps(ex.to_dict(), indent=1, ensure_ascii=False))
        return 0
    if a.cmd == "run":
        from .pipeline import run_case
        from .report import write_report
        sj = json.load(open(a.skydo_json)) if a.skydo_json else None
        try:
            rep = run_case(a.exporter, _doc(a), file=a.file, from_extraction=a.from_extraction, dry_run=a.dry_run,
                           review_date=date.fromisoformat(a.review_date) if a.review_date else None,
                           skydo_source=a.skydo_source, skydo_json=sj, s3_url=a.s3_url, use_async=a.use_async,
                           citations=not a.no_citations)
        except RuntimeError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        jp, mp = write_report(rep)
        v = rep["verdict"]
        print(f"{rep['doc_type']} exporter {rep['exporter_id']}: {v['verdict']}  {v['counts']}")
        if not a.quiet:
            if v["driving_rules"]:
                print("driving rules:", ", ".join(v["driving_rules"]))
            if v["suggested_customer_reason"]:
                print("customer reason:", v["suggested_customer_reason"])
        print(f"reports: {jp}  {mp}")
        return 0
    if a.cmd == "supporting":
        from .supporting import process_dir
        r = process_dir(schema_version=a.schema_version, cached_only=a.cached_only)
        print(f"written {len(r['written'])}, mis-typed {len(r['mistyped'])}, errors {len(r['errors'])}")
        for m in r["mistyped"]:
            print(f"  mis-typed: {m['file']} declared {m['declared_type']} shows {m['shown_type']}")
        for e in r["errors"]:
            print(f"  error: {e['file']}: {e['error']}")
        return 0
    if a.cmd == "crossval-matrix":
        from pathlib import Path
        from .crossval import write_matrix
        dts = list(config.DOC_TYPES) if a.doc_type == "both" else [config.normalize_doc_type(a.doc_type)]
        m = write_matrix(Path(a.out) if a.out else None, doc_types=dts, review_date=a.review_date, skydo_source=a.skydo_source)
        for dt, d in m["doc_types"].items():
            print(f"{dt}: {len(d['cases'])} cases ({d['skipped_no_cached_extraction']} skipped: no cached extraction)")
        print(f"written {a.out or config.OUT_DIR / 'crossval_matrix.json'}")
        return 0
    if a.cmd == "eval":
        from .eval import run_eval
        dts = list(config.DOC_TYPES) if a.doc_type == "both" else [config.normalize_doc_type(a.doc_type)]
        run_eval(dts, a.split, a.cached_only, a.review_date, a.limit)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
