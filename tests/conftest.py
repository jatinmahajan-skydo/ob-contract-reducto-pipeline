import json
from pathlib import Path

import pytest

from ob_pipeline.extract import load_extraction_json
from ob_pipeline.pipeline import run_case

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def run_fixture():
    def _run(name, doc_type, exporter="1", **kw):
        return run_case(exporter, doc_type, from_extraction=str(FIX / f"{name}.json"), dry_run=True, **kw)
    return _run


def outcome(rep, rule_id):
    return next(r for r in rep["results"] if r["rule_id"] == rule_id)["outcome"]
