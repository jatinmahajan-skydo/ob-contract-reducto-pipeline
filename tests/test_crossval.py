"""Per-pair cross-validation detail, the anonymised matrix, and the date / provider matching fixes of 2026-12-15."""
import json
import re
from datetime import date

import pytest

from conftest import FIX, outcome
from ob_pipeline import config, crossval as X, eval as ev, normalize as N
from ob_pipeline.context import CaseContext
from ob_pipeline.extract import Extraction, load_extraction_json
from ob_pipeline.pipeline import run_case

UB, CON = "UTILITY_BILL", "CONTRACT_AGREEMENT"
KINDS_NAME = {"exact", "same words, different order", "one word differs by spelling", "same words, some given as initials",
              "same words, several differ by spelling or initials", "all words of the shorter name are in the longer name",
              "only an initial matches", "some words match", "no match", "non-Latin script", "name empty after normalisation",
              "field not on document", "Skydo field not on file", "field not on the document under review"}


def pairs_of(rep, rule):
    return next(r for r in rep["results"] if r["rule_id"] == rule)["pairs"]


# ------------------------------------------------------------ pairs
def test_pairs_per_supporting_document_and_skydo(run_fixture):
    rep = run_fixture("utility_bill_with_supporting_docs_match", UB)
    p16 = pairs_of(rep, "UB-16")
    rights = {p["right"] for p in p16}
    assert {"Udyam certificate: owner name", "Udyam certificate: enterprise name", "Trade licence: owner name", "Skydo: business legal name"} <= rights
    assert all(p["left"] == "Utility bill: account holder name" for p in p16)
    by = {p["right"]: p for p in p16}
    assert by["Udyam certificate: owner name"]["outcome"] == "pass" and by["Udyam certificate: owner name"]["match_kind"] == "exact"
    assert by["Udyam certificate: enterprise name"]["outcome"] == "needs_review" and by["Udyam certificate: enterprise name"]["match_kind"] == "some words match"
    p17 = pairs_of(rep, "UB-17")
    assert {p["right"] for p in p17} == {"Udyam certificate: address", "Trade licence: address"}
    for p in p17:
        assert p["pin"] in ("same", "different", "unknown") and 0 <= p["locality_overlap_pct"] <= 100
    p14 = pairs_of(rep, "UB-14")
    assert p14[0]["right"] == "Skydo: communication address" and p14[0]["pin"] == "same"
    # one trade-licence validity pair; UB-11 (no Gumasta on file) has none; UB-15 (GST) is a not_evaluable placeholder
    assert [p["outcome"] for p in pairs_of(rep, "UB-09")] == ["pass"]
    assert pairs_of(rep, "UB-09")[0]["left"] == "Trade licence: validity date"
    assert pairs_of(rep, "UB-11") == []
    assert pairs_of(rep, "UB-15")[0]["outcome"] == "not_evaluable"


def test_pairs_do_not_change_overall_outcomes(run_fixture):
    rep = run_fixture("utility_bill_with_supporting_docs_match", UB)
    assert outcome(rep, "UB-16") == "pass" and outcome(rep, "UB-17") == "pass" and outcome(rep, "UB-13") == "pass"
    rep = run_fixture("utility_bill_name_mismatch_known_proprietor", UB)
    assert outcome(rep, "UB-13") == "fail" and "fail" in {p["outcome"] for p in pairs_of(rep, "UB-13")} and "pass" not in {p["outcome"] for p in pairs_of(rep, "UB-13")}


def test_missing_field_on_document_becomes_not_evaluable_pair(run_fixture):
    rep = run_fixture("utility_bill_with_supporting_docs_match", UB)
    # the Trade Licence fixture has no business_name: the pair is listed as 'field not on document'
    miss = [p for p in pairs_of(rep, "UB-16") if p["right"] == "Trade licence: business name"]
    assert miss and miss[0]["outcome"] == "not_evaluable" and miss[0]["match_kind"] == "field not on document"


def test_pairs_exist_for_contract_skydo_rules(run_fixture):
    rep = run_fixture("contract_clean_pass", CON)
    assert pairs_of(rep, "CON-25")[0]["left"] == "Contract: exporter name"
    assert pairs_of(rep, "CON-26")[0]["right"] == "Skydo: communication address"
    assert not any("pairs" in r for r in rep["results"] if r["rule_id"] in ("CON-01", "CON-19", "CON-22"))


def test_name_and_address_match_kinds():
    assert N.compare_names("Rajesh Kumar", "Kumar Rajesh").how == "same words, different order"
    assert N.compare_names("Swagata Datta", "SWAGATA DUTTA").how == "one word differs by spelling"
    assert N.compare_names("R Kumar", "Rajesh Kumar").how == "same words, some given as initials"
    assert N.compare_names("Neha Shewte", "NEHA RAKESH SHEWTE").how == "all words of the shorter name are in the longer name"
    assert N.compare_names("Ramesh Patel", "Alok Jani").how == "no match"
    assert N.compare_names("टक्कर मा रना", "Takkar Ma Rana").how == "non-Latin script"
    a = "12 Example Soc. Navrangpura Ahmedabad 380009"
    assert N.compare_addresses(a, a).how == "PIN same, locality matches"
    assert N.compare_addresses(a, "Other Heights, Vastrapur, Surat 395007").how == "PIN differs, locality differs"


# ------------------------------------------------------------ matrix privacy
def _leaves(x):
    if isinstance(x, dict):
        for v in x.values():
            yield from _leaves(v)
    elif isinstance(x, list):
        for v in x:
            yield from _leaves(v)
    elif isinstance(x, str):
        yield x


def _forbidden(values):
    """Every string value (>= 4 chars) and every run of >= 4 digits (percentages in the matrix are at most 3 digits) found in the given structures."""
    out = set()
    for s in _leaves(values):
        s = s.strip()
        if len(s) >= 4:
            out.add(s.casefold())
        out.update(re.findall(r"\d{4,}", s))
    return out


def _scan(matrix_json: str, forbidden):
    low = matrix_json.casefold()
    vocab = {w for w in re.findall(r"[a-z]{4,}", low)}  # words the matrix itself uses (labels, categories)
    # a single word counts only as a whole word (e.g. a surname 'Lari' inside 'clarification' is not a leak)
    found = lambda v: (re.search(r"(?<![a-z])" + re.escape(v) + r"(?![a-z])", low) is not None) if v.isalpha() else v in low
    return sorted(v for v in forbidden if found(v) and not (v.isalpha() and v in vocab and len(v.split()) == 1 and v in vocab))


def test_matrix_from_fixtures_contains_no_customer_values():
    entries, held = [], []
    for i, p in enumerate(sorted(FIX.glob("*.json"))):
        d = json.loads(p.read_text())
        dt = CON if p.name.startswith("contract") else UB
        held.append({k: d.get(k) for k in ("values", "skydo", "supporting")})
        rep = run_case("1", dt, from_extraction=str(p), dry_run=True)
        entries.append(X.case_entry(rep, f"Case {i + 1}", "Correct"))
    text = json.dumps({"cases": entries})
    assert any(r.get("pairs") for e in entries for r in e["rules"])  # the scan is not vacuous
    leaked = _scan(text, _forbidden(held))
    assert leaked == [], f"values leaked into the matrix: {leaked[:5]}"
    for needle in ("reason", "exporter_id", "review_date", "inputs"):
        assert needle not in text


def test_matrix_scan_detects_a_leak():
    assert _scan(json.dumps({"x": "Alok Sunil Jani"}), _forbidden([{"n": "Alok Sunil Jani"}]))


def test_generated_matrix_has_no_local_customer_values():
    """When out/crossval_matrix.json exists (real data present) check it against the Skydo cache, supporting
    extractions, cached extractions and ground truth."""
    mp = config.OUT_DIR / "crossval_matrix.json"
    gt = config.ROOT / "data" / "supporting_eval" / "ground_truth.json"
    if not mp.exists():
        pytest.skip("no generated matrix")
    held = []
    for f in (config.CACHE_DIR / "metabase").glob("exporter_*.json"):
        held.append(json.loads(f.read_text()))
    for f in config.SUPPORTING_DIR.glob("*/*.json"):
        d = json.loads(f.read_text())
        d.pop("_meta", None)
        d.pop("document_type_as_shown", None)
        held.append(d)
    if gt.exists():
        held.append(json.loads(gt.read_text()))
    for f in config.CACHE_DIR.glob("*/*.structured.json"):
        d = json.loads(f.read_text())
        held.append(d.get("values", d))
    forbidden = {v for v in _forbidden(held) if v not in ("india", "true", "false", "none", "null", "utility_bill", "contract_agreement")}  # generic words, not customer data
    text = mp.read_text()
    leaked = _scan(text, forbidden)
    assert leaked == [], leaked
    m = json.loads(text)
    for d in m["doc_types"].values():
        assert [c["case"] for c in d["cases"]] == [f"Case {i + 1}" for i in range(len(d["cases"]))]


# ------------------------------------------------------------ bill date: day/month ambiguity
@pytest.mark.parametrize("bill,period,review,expect", [
    ("01.10.2026", "29.08.2026 to 28.09.2026", date(2026, 10, 28), date(2026, 10, 1)),   # period shows dd.mm
    ("07/10/2026", "08/09/2026 to 07/10/2026", date(2026, 12, 2), date(2026, 10, 7)),    # only dd/mm gives a valid period
    ("08-10-2026", "05-09-2026 - 05-10-2026", date(2026, 11, 12), date(2026, 10, 8)),    # mm/dd would be a 1-day period
])
def test_bill_date_settled_by_billing_period(bill, period, review, expect):
    dp = N.resolve_bill_date(bill, period, True, review)
    assert dp.candidates == [expect] and not dp.ambiguous and "billing period" in dp.note


def test_bill_date_future_reading_dropped_and_real_ambiguity_kept():
    dp = N.resolve_bill_date("03/11/2026", None, True, date(2026, 11, 20))  # 11 Mar (past) vs 3 Nov (past): still ambiguous
    assert dp.ambiguous and len(dp.candidates) == 2
    dp = N.resolve_bill_date("03/11/2026", None, True, date(2026, 2, 1))    # both in the future: unchanged
    assert dp.ambiguous
    dp = N.resolve_bill_date("03/11/2026", None, True, date(2026, 8, 1))    # 3 Nov is in the future, 11 Mar is not
    assert dp.candidates == [date(2026, 3, 11)] and "after the review date" in dp.note


def _ub06(bill, period, review):
    ex = Extraction(values={"bill_date": bill, "billing_period": period}, confidence={})
    from ob_pipeline.rules_engine import evaluate_rule, load_rules
    spec = next(r for r in load_rules(UB)["rules"] if r["id"] == "UB-06")
    return evaluate_rule(spec, CaseContext("1", UB, ex, review_date=review))


def test_ub06_uses_period_but_still_fails_a_stale_bill_and_flags_real_ambiguity():
    assert _ub06("01.10.2026", "29.08.2026 to 28.09.2026", date(2026, 10, 28))["outcome"] == "pass"
    assert _ub06("15/10/2025", "24/07/2025 to 25/09/2025", date(2026, 12, 9))["outcome"] == "fail"
    assert _ub06("05/06/2026", None, date(2026, 9, 4))["outcome"] == "needs_review"    # 5 Jun is in range, 6 May is not: a person decides


# ------------------------------------------------------------ UB-07 provider matching
def _ub07(provider):
    ex = Extraction(values={"utility_provider": provider}, confidence={})
    from ob_pipeline.rules_engine import evaluate_rule, load_rules
    spec = next(r for r in load_rules(UB)["rules"] if r["id"] == "UB-07")
    return evaluate_rule(spec, CaseContext("1", UB, ex))["outcome"]


@pytest.mark.parametrize("name,expected", [
    ("T G N P D C L", "pass"), ("TGNPDCL", "pass"), ("Bangalore Electricity Supply Company Limited", "pass"),
    ("Bharti Airtel Limited", "pass"), ("TATA POWER", "pass"), ("airtel", "pass"),
    ("SRI SRINIVASA GAS SERVICE", "needs_review"),   # used to pass because 'vi' (Vi ) is inside 'srinivasa' / 'service'
    ("Ideal Traders", "needs_review"),               # 'Idea' is inside 'Ideal'
    ("KALYANESWARI GAS DISTRIBUTOR", "needs_review"),
])
def test_ub07_matches_whole_words_only(name, expected):
    assert _ub07(name) == expected


# ------------------------------------------------------------ eval review date
def test_review_date_for_rows():
    c = {"group": "Correct", "last_updated": date(2026, 2, 18), "closed_on": date(2026, 10, 13), "last_rejection": None}
    i = {"group": "Incorrect", "last_updated": date(2025, 1, 1), "closed_on": None, "last_rejection": date(2026, 3, 3)}
    assert ev.review_date_for(c) == date(2026, 2, 18) and ev.review_date_for(i) == date(2026, 3, 3)
    assert ev.review_date_for(c, "closed") == date(2026, 10, 13) and ev.review_date_for(i, "closed") == date(2026, 3, 3)
    assert ev.review_date_for(c, "updated") == date(2026, 2, 18) and ev.review_date_for(i, "updated") == date(2025, 1, 1)
    assert ev.review_date_for(c, "today") is None and ev.review_date_for(c, "2026-12-11") == date(2026, 12, 11)
    assert ev.review_date_for({**i, "last_rejection": None}) == date(2025, 1, 1)  # fallbacks
