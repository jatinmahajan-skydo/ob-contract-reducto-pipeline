"""Rules engine + verdict on synthetic fixtures (tests/fixtures/*.json; none is a real customer document)."""
import json
from datetime import date

import pytest
import yaml

from conftest import FIX, outcome
from ob_pipeline import config
from ob_pipeline.context import CaseContext, ResolverResult, SupportingStore
from ob_pipeline.extract import Extraction
from ob_pipeline.rules_engine import evaluate_rule, load_rules, run_rules
from ob_pipeline.verdict import aggregate

CON, UB = "CONTRACT_AGREEMENT", "UTILITY_BILL"


def test_fixtures_are_marked_synthetic():
    for p in FIX.glob("*.json"):
        assert json.loads(p.read_text())["_synthetic"] is True


# ----------------------------------------------------------------- contract
def test_contract_clean_pass(run_fixture):
    rep = run_fixture("contract_clean_pass", CON)
    assert rep["verdict"]["verdict"] == "MANUAL_REVIEW"
    assert outcome(rep, "CON-28") == "not_evaluable" and outcome(rep, "CON-18") == "pass"  # printed-name version


def test_contract_name_mismatch(run_fixture):
    rep = run_fixture("contract_name_mismatch", CON)
    assert outcome(rep, "CON-25") == "fail"
    assert rep["verdict"]["verdict"] == "MANUAL_REVIEW"


def test_contract_missing_buyer_signature(run_fixture):
    rep = run_fixture("contract_missing_buyer_signature", CON)
    assert outcome(rep, "CON-14") == "fail" and outcome(rep, "CON-13") == "pass"
    assert "CON-14" in rep["verdict"]["warnings_non_mandatory"]  # not mandatory since the 2026-12-16 workbook


def test_contract_expired(run_fixture):
    assert outcome(run_fixture("contract_expired", CON), "CON-23") == "fail"


def test_contract_signature_page_only_and_draft(run_fixture):
    rep = run_fixture("contract_signature_page_only_draft", CON)
    assert outcome(rep, "CON-21") == "fail" and outcome(rep, "CON-20") == "fail"
    assert "CON-20" in rep["verdict"]["warnings_non_mandatory"]  # non-mandatory: warning only
    assert "CON-20" not in rep["verdict"]["driving_rules"]


def test_contract_hindi_name_needs_review(run_fixture):
    rep = run_fixture("contract_hindi_name", CON)
    assert outcome(rep, "CON-25") == "needs_review"
    assert rep["verdict"]["verdict"] == "MANUAL_REVIEW"


def test_contract_not_a_contract(run_fixture):
    rep = run_fixture("contract_not_a_contract", CON)
    assert rep["verdict"]["verdict"] == "MANUAL_REVIEW"
    assert "CON-01" in rep["verdict"]["mandatory_failures"] and {"CON-13", "CON-14"} <= set(rep["verdict"]["warnings_non_mandatory"])
    assert rep["verdict"]["suggested_customer_reason"]


# ------------------------------------------------------------ utility bill
def test_ub_clean_pass(run_fixture):
    rep = run_fixture("utility_bill_clean_pass", UB)
    assert outcome(rep, "UB-06") == "pass" and outcome(rep, "UB-13") == "pass" and outcome(rep, "UB-14") == "pass"
    assert outcome(rep, "UB-15") == "not_evaluable"  # no GST registration on file: not applicable, not faked


def test_ub_stale_bill(run_fixture):
    rep = run_fixture("utility_bill_stale_bill", UB)
    assert outcome(rep, "UB-06") == "fail" and rep["verdict"]["verdict"] == "SEEK_FRESH_DOCUMENT"


def test_ub_review_date_is_a_parameter(run_fixture):
    assert outcome(run_fixture("utility_bill_clean_pass", UB, review_date=date(2026, 10, 20)), "UB-06") == "pass"
    assert outcome(run_fixture("utility_bill_clean_pass", UB, review_date=date(2027, 3, 1)), "UB-06") == "fail"


def test_ub_family_member_is_review_not_fail(run_fixture):
    rep = run_fixture("utility_bill_family_member", UB)
    assert outcome(rep, "UB-13") == "needs_review" and rep["verdict"]["verdict"] == "MANUAL_REVIEW"


def test_ub_son_of_marker(run_fixture):
    assert outcome(run_fixture("utility_bill_son_of_marker", UB), "UB-13") == "needs_review"


def test_ub_hindi_name(run_fixture):
    assert outcome(run_fixture("utility_bill_hindi_name", UB), "UB-13") == "needs_review"


def test_ub_name_mismatch_known_proprietor(run_fixture):
    rep = run_fixture("utility_bill_name_mismatch_known_proprietor", UB)
    assert outcome(rep, "UB-13") == "fail" and rep["verdict"]["verdict"] == "MANUAL_REVIEW"  # sheet: Manual check


def test_ub_address_pin_mismatch(run_fixture):
    rep = run_fixture("utility_bill_address_pin_mismatch", UB)
    assert outcome(rep, "UB-14") == "fail" and rep["verdict"]["verdict"] == "SEEK_CLARIFICATION"


def test_ub_supporting_docs_run_when_available(run_fixture):
    rep = run_fixture("utility_bill_with_supporting_docs_match", UB)
    assert outcome(rep, "UB-16") == "pass" and outcome(rep, "UB-17") == "pass"
    assert outcome(rep, "UB-09") == "pass"  # trade licence valid until 2027
    assert outcome(rep, "UB-10") == "not_evaluable"  # no S&E certificate: not applicable


def test_ub_expired_trade_licence(run_fixture):
    rep = run_fixture("utility_bill_supporting_trade_licence_expired", UB)
    assert outcome(rep, "UB-09") == "fail" and rep["verdict"]["verdict"] == "SEEK_CLARIFICATION"


def test_ub_not_a_bill(run_fixture):
    rep = run_fixture("utility_bill_not_a_bill", UB)
    assert rep["verdict"]["verdict"] == "SEEK_FRESH_DOCUMENT"
    assert {"UB-01", "UB-04", "UB-12"} <= set(rep["verdict"]["mandatory_failures"])


# ------------------------------------------------------------------ engine
def _ctx(values, conf=None, **kw):
    return CaseContext("1", UB, Extraction(values, conf or {}), review_date=date(2026, 12, 11), **kw)


def _spec(doc=UB, rid="UB-12"):
    return next(r for r in load_rules(doc)["rules"] if r["id"] == rid)


def test_low_confidence_never_fails():
    spec = _spec(rid="UB-12")
    c = _ctx({"utility_type": "landline"}, {"utility_type": "low"})
    assert evaluate_rule(spec, c)["outcome"] == "needs_review"
    assert evaluate_rule(spec, _ctx({"utility_type": "landline"}, {"utility_type": 0.95}))["outcome"] == "fail"
    assert evaluate_rule(spec, _ctx({"utility_type": "landline"}, {"utility_type": 0.3}))["outcome"] == "needs_review"


def test_missing_value_on_non_exists_rule_is_not_fail():
    r = evaluate_rule(_spec(rid="UB-12"), _ctx({"utility_type": None}))
    assert r["outcome"] == "needs_review"


def test_no_extraction_is_not_evaluable():
    c = CaseContext("1", UB, None)
    assert all(r["outcome"] == "not_evaluable" for r in run_rules(load_rules(UB), c))


def test_missing_skydo_counterpart_is_not_evaluable():
    c = _ctx({"account_holder_name": "A B", "service_address": "x"}, skydo=None)
    assert evaluate_rule(_spec(rid="UB-13"), c)["outcome"] == "not_evaluable"


def test_results_are_never_bool_and_record_version_and_inputs(run_fixture):
    rep = run_fixture("utility_bill_clean_pass", UB)
    for r in rep["results"]:
        assert r["outcome"] in ("pass", "fail", "needs_review", "not_evaluable") and isinstance(r["reason"], str)
        assert r["rule_version"].startswith(rep["rules_version"] + "/")
    r13 = next(r for r in rep["results"] if r["rule_id"] == "UB-13")
    assert r13["inputs"]["left"]["account_holder_name"]["value"] and r13["inputs"]["right"]
    assert r13["inputs"]["review_date"] == rep["review_date"]


def test_ub15_compares_with_gst_address_from_skydo_data():
    from ob_pipeline.skydo_data import SkydoRecord
    spec = _spec(rid="UB-15")
    vals = {"service_address": "12 Example Society Navrangpura Ahmedabad", "service_pin_code": "380009"}
    gst = SkydoRecord(exporter_id="1", gst_address="12 Example Society, Navrangpura, Ahmedabad 380009")
    assert evaluate_rule(spec, _ctx(vals, skydo=gst))["outcome"] == "pass"
    none = evaluate_rule(spec, _ctx(vals, skydo=SkydoRecord(exporter_id="1")))
    assert none["outcome"] == "not_evaluable" and none["reason"].startswith("not applicable")  # not GST-registered: nothing to compare


def test_ub14_skipped_when_skydo_address_is_country_only():
    from ob_pipeline.skydo_data import SkydoRecord
    r = evaluate_rule(_spec(rid="UB-14"), _ctx({"service_address": "12 Example Society Navrangpura Ahmedabad", "service_pin_code": "380009"},
                                              skydo=SkydoRecord(exporter_id="1", communication_address="India")))
    assert r["outcome"] == "not_evaluable" and r["reason"].startswith("not applicable")


def test_unevaluated_mandatory_rule_sends_case_to_manual_review():
    res = [{"rule_id": "A", "mandatory": True, "outcome": "not_evaluable", "on_fail": "MANUAL_CHECK", "reason": "not_implemented: x", "customer_message": None},
           {"rule_id": "B", "mandatory": True, "outcome": "not_evaluable", "on_fail": "MANUAL_CHECK", "reason": "not applicable: y", "customer_message": None}]
    v = aggregate(res)
    assert v["verdict"] == "MANUAL_REVIEW" and v["driving_rules"] == ["A"]  # "not applicable" never blocks


def test_supporting_store_interface():
    sup = SupportingStore(data={"TRADE_LICENSE": {"holder_name": "Arun Joshi", "address": "Navrangpura Ahmedabad 380009"}})
    c = _ctx({"account_holder_name": "Arun Joshi"}, supporting=sup)
    assert evaluate_rule(_spec(rid="UB-16"), c)["outcome"] == "pass"


def test_pdf_signature_rule_not_applicable_without_electronic_signature(run_fixture):
    rep = run_fixture("contract_clean_pass", CON)
    # fixture has electronic_platform but no PDF supplied -> not_evaluable with a clear reason
    r = next(r for r in rep["results"] if r["rule_id"] == "CON-19")
    assert r["outcome"] == "not_evaluable" and "PDF" in r["reason"]


# ---------------------------------------------------------------- verdict
def _res(outcome_, on_fail, mandatory=True, rid="X"):
    return {"rule_id": rid, "mandatory": mandatory, "outcome": outcome_, "on_fail": on_fail, "reason": "", "customer_message": f"m-{rid}"}


def test_verdict_aggregation():
    assert aggregate([_res("pass", "MANUAL_CHECK")])["verdict"] == "PASS"
    assert aggregate([_res("fail", "HARD_FAIL"), _res("fail", "SEEK_CLARIFICATION", rid="Y")])["verdict"] == "REJECT"
    assert aggregate([_res("fail", "SEEK_CLARIFICATION"), _res("fail", "SEEK_FRESH_DOCUMENT", rid="Y")])["verdict"] == "SEEK_FRESH_DOCUMENT"
    assert aggregate([_res("fail", "ESCALATE")])["verdict"] == "ESCALATE_COMPLIANCE"
    assert aggregate([_res("fail", "MANUAL_CHECK")])["verdict"] == "MANUAL_REVIEW"
    assert aggregate([_res("needs_review", "SEEK_CLARIFICATION")])["verdict"] == "MANUAL_REVIEW"
    assert aggregate([_res("fail", "SEEK_CLARIFICATION", mandatory=False)])["verdict"] == "PASS"
    assert aggregate([_res("not_evaluable", "MANUAL_CHECK")])["mandatory_not_evaluated"] == ["X"]


# -------------------------------------------------------------- rules config
@pytest.mark.parametrize("doc,prefix,n", [(CON, "CON-", 26), (UB, "UB-", 16)])
@pytest.mark.skipif(not config.CONTRACT_RULES_XLSX.exists() or not config.RULES_XLSX.exists(), reason="rules workbooks are not in the repo")
def test_rules_yaml_matches_workbook(doc, prefix, n):
    import openpyxl
    wb = openpyxl.load_workbook(config.DOC_TYPES[doc].get("rules_xlsx") or config.RULES_XLSX, data_only=True)
    ids = {r[0]: r for r in wb["Field rules"].iter_rows(values_only=True) if r[0] and str(r[0]).startswith(prefix)}
    from ob_pipeline.import_rules import load_overrides, ADDED_RULES
    added = {x["id"] for x in ADDED_RULES.get(doc, [])}
    rules = [r for r in load_rules(doc)["rules"] if r["id"] not in added]
    assert len(rules) == len(ids) == n
    assert {r["id"] for r in load_rules(doc)["rules"]} >= added
    ov = load_overrides()
    for r in rules:
        expected = ov.get(r["id"], {}).get("mandatory", str(ids[r["id"]][9]).lower().startswith("y"))
        assert r["mandatory"] == expected


@pytest.mark.skipif(not config.CONTRACT_RULES_XLSX.exists() or not config.RULES_XLSX.exists(), reason="rules workbooks are not in the repo")
def test_import_rules_is_reproducible(tmp_path):
    from ob_pipeline.import_rules import build
    built = build()
    for doc in (CON, UB):
        on_disk = yaml.safe_load(config.DOC_TYPES[doc]["rules"].read_text())
        assert [r["id"] for r in on_disk["rules"]] == [r["id"] for r in built[doc]["rules"]]


def test_nearby_spelling_is_same_name_word():
    from ob_pipeline import normalize as N
    assert N.compare_names("Ananya Datta", "ANANYA DUTTA").kind in ("exact", "subset")
    assert N.compare_names("Rahul Sharma", "Rohit Verma").kind in ("none", "partial")


def test_same_pin_needs_two_locality_words_not_just_city_and_state():
    from ob_pipeline import normalize as N
    bill = "Flat 4B, Green Park Apartments, Near City Mall, Lake View Colony, Sector 14, Gurgaon, Haryana 122001"
    # two locality words (sector, colony/lake...) shared, low overlap share -> pass
    reg = "Sector 14, Lake View Colony, Gurgaon 122001, Ashok Vihar, Metro Station Road, Shivaji Chowk, Old Market"
    assert N.compare_addresses(bill, reg).outcome == "pass"
    # same PIN, only city and state words shared -> not enough evidence
    other = "Plot 9, Sunrise Estate, Hill Top Enclave, Orchid Garden, Maple Heights, Gurgaon, Haryana 122001"
    m = N.compare_addresses(bill, other)
    assert m.outcome == "needs_review" and m.pin_status == "equal"
    # different PIN is unchanged
    assert N.compare_addresses(bill, other.replace("122001", "400001")).outcome in ("fail", "needs_review")


def test_con18_printed_names_of_the_two_parties():
    spec = _spec(CON, "CON-18")
    def run(exp, buy):
        c = CaseContext("1", CON, Extraction({"exporter_signature_block": {"signatory_name": exp, "signature_present": True},
                                              "buyer_signature_block": {"signatory_name": buy, "signature_present": True}}, {}),
                        review_date=date(2026, 12, 11))
        return evaluate_rule(spec, c)["outcome"]
    assert run("Priya Sharma", "John Miller") == "pass"
    assert run("Priya Sharma", "PRIYA SHARMA") == "needs_review"   # same signatory on both sides
    assert run("Priya Sharma", None) == "needs_review"             # a name is missing


def test_con27_skips_when_only_the_description_is_missing_but_reviews_when_both_are():
    from ob_pipeline.skydo_data import SkydoRecord
    spec = _spec(CON, "CON-27")
    def run(scope, desc):
        c = CaseContext("1", CON, Extraction({"scope_of_work": scope}, {}), review_date=date(2026, 12, 11),
                        skydo=SkydoRecord(exporter_id="1", business_description=desc))
        return evaluate_rule(spec, c)
    r = run("Software development services", None)
    assert r["outcome"] == "not_evaluable" and r["reason"].startswith("not applicable")
    assert run(None, None)["outcome"] == "needs_review"                                  # both missing
    assert run("Software development services", "We build software for clients")["outcome"] == "pass"


def test_ub10_no_expiry_date_uses_the_state_table():
    spec = _spec(rid="UB-10")
    def run(doc):
        return evaluate_rule(spec, _ctx({}, supporting=SupportingStore(data={"SHOP_ESTABLISHMENT": {"holder_name": "X", "valid_until": None, **doc}})))
    r = run({"issuing_state": "Government of Delhi"})
    assert r["outcome"] == "pass" and "Delhi" in r["reason"]                       # perpetual, high confidence
    assert run({"issuing_state": "Telangana"})["outcome"] == "needs_review"        # renewal required
    assert run({"issuing_state": "Maharashtra"})["outcome"] == "needs_review"      # varies, low confidence
    assert run({"issuing_state": "Uttar Pradesh"})["outcome"] == "needs_review"    # perpetual but only low confidence
    assert run({})["outcome"] == "needs_review"                                    # state missing
    assert run({"validity_statement": "Valid for lifetime"})["outcome"] == "pass"  # says so itself
    assert run({"issuing_state": "Delhi", "valid_until": "31/03/2020"})["outcome"] == "fail"   # a printed date always wins over the table


@pytest.mark.parametrize("addr,city,state,country,doc_country,want,literal,anypart", [
    ("1 Main St, Austin, TX 78701", "Austin", "TX", None, None, "pass", "needs_review", "pass"),
    ("1 Main St, Austin, TX, USA", "Austin", "TX", "USA", None, "pass", "pass", "pass"),
    ("5 High St, London, UK", "London", None, "UK", None, "pass", "needs_review", "pass"),
    ("5 High St, London", "London", None, None, None, "needs_review", "needs_review", "pass"),
    ("1 King St, Toronto, Canada", "Toronto", None, "Canada", None, "needs_review", "needs_review", "pass"),
    ("Germany", None, None, "Germany", None, "needs_review", "needs_review", "pass"),
    ("Suite 5, 100 Main Street", None, None, None, "United States", "needs_review", "needs_review", "pass"),   # country named elsewhere
    ("MG Road, Bengaluru, Karnataka, India", "Bengaluru", "Karnataka", "India", None, "fail", "fail", "fail"),
    ("MG Road, Bengaluru 560001 India", "Bengaluru", None, None, "United States", "fail", "fail", "fail"),
    ("MG Road, Bengaluru 560001", "Bengaluru", None, None, "United States", "needs_review", "needs_review", "needs_review"),
    ("1 A St, Indianapolis, IN", "Indianapolis", "IN", None, None, "pass", "needs_review", "pass"),
    ("1 Delhi St, Salem, Oregon", "Salem", "Oregon", None, None, "pass", "needs_review", "pass"),
    (None, None, None, None, "United States", "needs_review", "needs_review", "pass"),
    (None, None, None, None, None, "needs_review", "needs_review", "needs_review"),
])
def test_con24_buyer_address_outside_india(addr, city, state, country, doc_country, want, literal, anypart):
    spec = _spec(CON, "CON-24")
    assert spec["params"]["any_part"] is True
    c = CaseContext("1", CON, Extraction({"overseas_buyer_address": addr, "overseas_buyer_city": city, "overseas_buyer_state": state,
                                          "overseas_buyer_address_country": country, "overseas_buyer_country": doc_country}, {}),
                    review_date=date(2026, 12, 11))
    assert evaluate_rule(spec, c)["outcome"] == anypart
    assert evaluate_rule({**spec, "params": {"literal_parts": False}}, c)["outcome"] == want
    assert evaluate_rule({**spec, "params": {"literal_parts": True}}, c)["outcome"] == literal


def test_con04_accepts_any_contract_date():
    spec = _spec(CON, "CON-04")
    run = lambda v: evaluate_rule(spec, CaseContext("1", CON, Extraction(v, {}), review_date=date(2026, 12, 11)))["outcome"]
    assert run({"effective_date": None, "contract_date": "1 May 2026"}) == "pass"
    assert run({"effective_date": None, "contract_date": None}) == "fail"


@pytest.mark.parametrize("mentions,doc_country,want", [
    (["Delaware"], None, "pass"),                      # registration state
    (["Wyoming"], None, "pass"),                       # governing law
    (["UK"], None, "pass"),                            # UK GDPR
    (["US"], None, "pass"),                            # US-based clients
    ([], "New York", "pass"),                          # Reducto's buyer country
    (["US dollars", "17 U.S.C."], None, "fail"),       # not places
    (["India", "Pune, India"], None, "fail"),
    ([], None, "fail"),
    (None, None, "fail"),
])
def test_con03_con24_accept_a_place_named_anywhere(mentions, doc_country, want):
    c = CaseContext("1", CON, Extraction({"overseas_buyer_address": None, "overseas_buyer_country": doc_country,
                                          "overseas_buyer_place_mentions": mentions}, {}), review_date=date(2026, 12, 11))
    assert evaluate_rule(_spec(CON, "CON-03"), c)["outcome"] == want
    assert evaluate_rule(_spec(CON, "CON-24"), c)["outcome"] == ("pass" if want == "pass" else "needs_review")


def test_con24_india_address_still_fails_even_with_a_foreign_mention():
    c = CaseContext("1", CON, Extraction({"overseas_buyer_address": "MG Road, Bengaluru, India", "overseas_buyer_address_country": "India",
                                          "overseas_buyer_place_mentions": ["Delaware"]}, {}), review_date=date(2026, 12, 11))
    assert evaluate_rule(_spec(CON, "CON-24"), c)["outcome"] == "fail"


@pytest.mark.parametrize("name,signatory,want", [
    ("Acme Web Studio", "Mr. Rohan Mehta", "pass"),        # trade name, represented by the Skydo person
    ("Rohan Mehta", None, "pass"),
    (None, "Rohan Mehta", "pass"),                       # no exporter name read, signatory matches
    ("Acme Web Studio", "Someone Else", "fail"),
    ("Acme Web Studio", None, "fail"),
    (None, None, "needs_review"),
])
def test_con25_accepts_signatory_name(name, signatory, want):
    from ob_pipeline.skydo_data import SkydoRecord as SkydoProfile
    spec = _spec(CON, "CON-25")
    sk = SkydoProfile(exporter_id="1", business_legal_name="ROHAN MEHTA", proprietor_full_name="Rohan Mehta")
    c = CaseContext("1", CON, Extraction({"exporter_name": name, "exporter_signature_block": {"signatory_name": signatory}}, {}),
                    skydo=sk, review_date=date(2026, 12, 11))
    assert evaluate_rule(spec, c)["outcome"] == want


@pytest.mark.parametrize("name,want", [
    ("Harsh Patil", "pass"),                 # short form of the first name, surname identical
    ("Harshkumar Patil", "pass"),            # missing middle name (already a subset match)
    ("Har Patil", "needs_review"),             # under 4 letters: too short to count as a short form
    ("Harsh Shah", "fail"),                  # surname differs, no word identical
    ("Harsh", "fail"),                       # one word only
])
def test_con25_short_first_name(name, want):
    from ob_pipeline.skydo_data import SkydoRecord
    sk = SkydoRecord(exporter_id="1", business_legal_name="HARSHKUMAR RAMESHBHAI PATIL")
    c = CaseContext("1", CON, Extraction({"exporter_name": name}, {}), skydo=sk, review_date=date(2026, 12, 11))
    assert evaluate_rule(_spec(CON, "CON-25"), c)["outcome"] == want


@pytest.mark.parametrize("cert,want", [
    ({"present": True, "evidence": "Audit trail"}, "pass"),
    ({"present": True, "evidence": None}, "pass"),
    ({"present": False, "evidence": None}, "needs_review"),
    (None, "needs_review"),
])
def test_con19_accepts_esign_audit_trail(cert, want):
    spec = _spec(CON, "CON-19")
    c = CaseContext("1", CON, Extraction({"exporter_signature_block": {"signature_type": "electronic_platform"},
                                          "e_signature_certificate": cert}, {}),
                    review_date=date(2026, 12, 11), file_path="x.pdf",
                    resolvers={"pdf_metadata": lambda ctx, s: ResolverResult(values=[("pdf_metadata", {"has_digital_signature": False, "creation_date": None})])})
    assert evaluate_rule(spec, c)["outcome"] == want


@pytest.mark.parametrize("exp_signed,buyer_signed,want", [(True, True, "pass"), (True, False, "fail"), (False, True, "fail"), (None, None, "fail")])
def test_con_sig_both_parties_signed(exp_signed, buyer_signed, want):
    blk = lambda s: None if s is None else {"signatory_name": "A B", "signature_present": s}
    c = CaseContext("1", CON, Extraction({"exporter_signature_block": blk(exp_signed), "buyer_signature_block": blk(buyer_signed)}, {}),
                    review_date=date(2026, 12, 11))
    r = evaluate_rule(_spec(CON, "CON-SIG"), c)
    assert r["outcome"] == want and r["mandatory"] is True
