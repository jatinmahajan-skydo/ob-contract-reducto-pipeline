import pytest
import json

from ob_pipeline import config, eval as ev
from ob_pipeline.extract import load_extraction_json, unwrap
from ob_pipeline.ingest import find_local, ingest_case
from ob_pipeline.skydo_data import FixtureSource


def test_unwrap_reducto_citations():
    raw = [{"a": {"value": "x", "citations": [{"confidence": 0.9}, {"confidence": 0.4}]},
            "blk": {"s": {"value": True, "citations": [{"confidence": "low"}]}}}]
    vals, conf = unwrap(raw)
    assert vals == {"a": "x", "blk": {"s": True}} and conf["a"] == 0.4 and conf["blk.s"] == "low"


def test_load_extraction_plain_and_wrapper(tmp_path):
    p = tmp_path / "e.json"
    p.write_text(json.dumps({"utility_provider": "BSNL"}))
    assert load_extraction_json(p)[0].values == {"utility_provider": "BSNL"}


def test_ingest_local_and_missing(tmp_path):
    d = tmp_path / "utility_bill"
    d.mkdir()
    (d / "123_bill.pdf").write_bytes(b"%PDF-1.4 x")
    (d / "1234_other.pdf").write_bytes(b"y")
    assert find_local("123.0", "UTILITY_BILL", tmp_path).name == "123_bill.pdf"  # no 1234 prefix clash
    r = ingest_case(123, "UTILITY_BILL", docs_dir=tmp_path)
    assert r.source == "local" and r.supported and len(r.sha256) == 64
    assert ingest_case(999, "UTILITY_BILL", docs_dir=tmp_path).source == "missing"
    (d / "55_x.xyz").write_bytes(b"z")
    assert not ingest_case(55, "UTILITY_BILL", docs_dir=tmp_path).supported


@pytest.mark.skipif(not config.TEST_SET.exists(), reason="labelled test set is not in the repo")
def test_fixture_source_reads_test_set():
    s = FixtureSource().get("100003")
    assert s.business_legal_name.strip() and "828202" in s.communication_address
    assert s.business_description is None  # 'Not on file' normalised


def test_split_is_deterministic_and_about_a_third():
    ids = [str(i) for i in range(1000, 1600)]
    t = [i for i in ids if ev.split_of(i) == "test"]
    assert t == [i for i in ids if ev.split_of(i) == "test"] and 150 < len(t) < 250


@pytest.mark.skipif(not config.TEST_SET.exists(), reason="labelled test set is not in the repo")
def test_eval_with_zero_docs(capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DOCS_DIR", tmp_path)
    out = ev.run_eval(list(config.DOC_TYPES), split="all")
    assert out["n"] == 0
    assert "no local docs found" in capsys.readouterr().out


def test_reason_consistency():
    assert ev.reason_consistent("The Utility Bill provided is not dated within the last 3 months.", ["UB-06"]) is True
    assert ev.reason_consistent("The Utility Bill provided is not dated within the last 3 months.", ["UB-14"]) is False
    assert ev.reason_consistent("something unmapped", ["UB-14"]) is None
