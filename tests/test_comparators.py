from datetime import date

from ob_pipeline import comparators as C
from ob_pipeline.context import CaseContext, Field, Right
from ob_pipeline.extract import Extraction


def ctx(review="2026-12-11", dayfirst=True, **kw):
    return CaseContext("1", "X", Extraction({}), review_date=date.fromisoformat(review), dayfirst=dayfirst, **kw)


def run(name, left, right=None, params=None, **kw):
    left = {k: (v if isinstance(v, Field) else Field(k, v)) for k, v in left.items()}
    return C.COMPARATORS[name](left, right or Right(), params or {}, ctx(**kw))


def test_exists():
    assert run("exists", {"a": "x"}).outcome == "pass"
    assert run("exists", {"a": None}).outcome == "fail"
    assert run("exists", {"a": "  "}).outcome == "fail"
    assert run("exists", {"a": None, "b": "y"}).outcome == "pass"
    assert run("exists", {"a": None, "b": "y"}, params={"mode": "all"}).outcome == "fail"


def test_one_of():
    p = {"values": ["gas", "electricity"]}
    assert run("one_of", {"t": "Electricity"}, params=p).outcome == "pass"
    assert run("one_of", {"t": "landline"}, params=p).outcome == "fail"
    assert run("one_of", {"t": "Foo"}, params={**p, "unknown_outcome": "needs_review"}).outcome == "needs_review"
    assert run("one_of", {"t": "Torrent Power Ltd"}, params={"values": ["Torrent Power"], "match": "substring"}).outcome == "pass"


def test_date_within_months():
    f = lambda v, **k: run("date_within_months", {"bill_date": v}, params={"months": 3}, **k).outcome
    assert f("16-Oct-2026") == "pass"
    assert f("11-Sep-2026") == "pass"          # exactly 3 months back
    assert f("10-Sep-2026") == "fail"
    assert f("20-Dec-2026") == "fail"          # future
    assert f("garbage") == "needs_review"
    # ambiguous 05/10/2026: 5 Oct passes, 10 May fails -> needs_review
    assert f("05/10/2026", review="2026-12-20") == "needs_review"
    # ambiguous but every reading is stale -> definite fail
    assert f("01/03/2026") == "fail"


def test_date_within_months_uses_period_end():
    r = run("date_within_months", {"billing_period": "16-SEP-2026 to 15-OCT-2026"})
    assert r.outcome == "pass"


def test_date_not_future_and_past():
    assert run("date_not_future", {"d": "01-Dec-2026"}).outcome == "pass"
    assert run("date_not_future", {"d": "01-Jan-2027"}).outcome == "fail"
    assert run("date_not_past", {"d": "31-03-2027"}).outcome == "pass"
    assert run("date_not_past", {"d": "31-03-2026"}).outcome == "fail"


def test_fuzzy_name_plain():
    R = Right([("skydo.business_legal_name", "PRIYA MAHESH KULKARNI")])
    assert run("fuzzy_name", {"n": "Priya Kulkarni"}, R).outcome == "pass"
    assert run("fuzzy_name", {"n": "Rahul Verma"}, R).outcome == "fail"
    assert run("fuzzy_name", {"n": "Priya Verma"}, R).outcome == "needs_review"


def test_fuzzy_name_family_variant():
    biz = Right([("skydo.business_legal_name", "ARUN VINOD JOSHI")])
    both = Right([("skydo.business_legal_name", "ARUN VINOD JOSHI"), ("skydo.proprietor_name", "Arun Vinod Joshi")])
    assert run("fuzzy_name_relationship", {"n": "Mrs. Sunita Joshi"}, biz).outcome == "needs_review"
    # unrelated name but only the business name is known -> cannot fail
    assert run("fuzzy_name_relationship", {"n": "Ramesh Patel"}, biz).outcome == "needs_review"
    assert run("fuzzy_name_relationship", {"n": "Ramesh Patel"}, both).outcome == "fail"
    assert run("fuzzy_name_relationship", {"n": "Mahesh Mehta S/O Arun Vinod Joshi"}, both).outcome == "needs_review"
    assert run("fuzzy_name_relationship", {"n": "Mr Arun Joshi"}, both).outcome == "pass"
    assert run("fuzzy_name_relationship", {"n": "रमेश कुमार"}, both).outcome == "needs_review"


def test_name_unavailable_right_is_not_evaluable():
    assert run("fuzzy_name", {"n": "A B"}, Right(unavailable="no")).outcome == "not_evaluable"


def test_address_match_uses_pin_field():
    R = Right([("skydo.communication_address", "12, Example Society, Navrangpura, Ahmedabad, Gujarat, India, 380009")])
    left = {"service_address": "12 Example Society Navrangpura Ahmedabad", "service_pin_code": "380009"}
    assert run("address_match", left, R).outcome == "pass"
    left["service_pin_code"] = "395007"
    assert run("address_match", left, R).outcome in ("fail", "needs_review")


def test_misc_comparators():
    assert run("equals", {"a": "X "}, params={"value": "x"}).outcome == "pass"
    assert run("contains", {"a": "Hello World"}, params={"substring": "world"}).outcome == "pass"
    assert run("boolean", {"a": True}, params={"expected": False}).outcome == "fail"
    assert run("boolean", {"a": False}, params={"expected": False}).outcome == "pass"
    assert run("regex_format", {"a": "AB123"}, params={"pattern": r"[A-Z]{2}\d{3}"}).outcome == "pass"


def test_signature_comparators():
    ok = {"signatory_name": "A", "title": "CEO", "date": "June 1, 2026", "signature_present": True, "signature_type": "handwritten"}
    no = {"signatory_name": "A", "title": None, "date": None, "signature_present": False, "signature_type": None}
    assert run("signature_block_complete", {"b": ok}).outcome == "pass"
    r = run("signature_block_complete", {"b": no})
    assert r.outcome == "fail" and "title" in r.reason and "signature" in r.reason
    assert run("signature_present_both_parties", {"e": ok, "b": ok}).outcome == "pass"
    assert run("signature_present_both_parties", {"e": ok, "b": no}).outcome == "fail"


def test_contract_in_force():
    def f(end=None, term=None, eff=None):
        return run("contract_in_force", {"end_date": end, "term_duration": term, "effective_date": eff}).outcome
    assert f(end="December 31, 2027") == "pass"
    assert f(end="March 31, 2026") == "fail"
    assert f(term="month to month", eff="June 1, 2026") == "pass"
    assert f(term="12 months", eff="June 1, 2025") == "needs_review"  # computed lapse; may auto-renew
    assert f() == "needs_review"


def test_text_heuristics():
    assert run("specific_text", {"s": "Services"}).outcome == "needs_review"
    assert run("specific_text", {"s": "Software development and QA testing for web applications"}).outcome == "pass"
    R = Right([("skydo.business_description", "Freelance software development")])
    assert run("keyword_overlap", {"s": "Software development and QA"}, R).outcome == "pass"
    assert run("keyword_overlap", {"s": "Legal drafting"}, R).outcome == "needs_review"


def test_pdf_comparators_unavailable():
    assert run("pdf_signature_panel", {"a": "electronic_platform"}, Right(unavailable="no pdf")).outcome == "not_evaluable"
    meta = Right([("pdf_metadata", {"has_digital_signature": False, "creation_date": None})])
    assert run("pdf_signature_panel", {"a": "electronic_platform"}, meta).outcome == "needs_review"
