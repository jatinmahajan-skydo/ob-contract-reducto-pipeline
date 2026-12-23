"""Reducto-led invoice test: prompt filling and answer -> check -> verdict mapping (no Reducto calls)."""
import json
from datetime import date

from ob_pipeline import reducto_led_invoice as RI
from ob_pipeline.skydo_data import SkydoRecord

SK = SkydoRecord(exporter_id="1", business_legal_name="ROHAN MEHTA", proprietor_full_name="Rohan Mehta",
                 communication_address="Flat 2, Lake View Layout, Sholinganallur, Tamil Nadu 600119",
                 business_description="Software development services")

GOOD = {
    "exporter_name": "Rohan Mehta", "exporter_address": "Plot 7, Main Road, Chennai",
    "overseas_buyer_name": "Example Ltd", "overseas_buyer_address": "1 High St, London, UK",
    "invoice_number": "001", "invoice_date_as_printed": "25-11-2026", "invoice_date": "2026-11-25", "invoice_date_ambiguous": False,
    "due_date": None, "service_description": "Backend API development", "total_amount": "$1,000", "currency": "USD",
    "signature": {"present": False, "kind": None}, "markings": "none", "issuing_platform": "none",
    "is_export_invoice": {"document_kind": "invoice", "answer": "yes", "reason": ""},
    "buyer_location": {"in_india": "no", "country": "GB", "reason": ""},
    "exporter_name_match": {"answer": "yes", "matched_on": "issuer_name", "reason": ""},
    "exporter_place": {"pin_code": None, "city": "Chennai", "state": None, "state_of_city": "Tamil Nadu"},
    "service_matches_business": {"answer": "yes", "reason": ""},
}
REF = date(2026, 12, 3)


def run(values, sk=SK, ref=REF, path="x.pdf"):
    res = RI.evaluate(values, sk, path, ref)
    return res, RI.verdict(res)


def with_(**kw):
    v = json.loads(json.dumps(GOOD))
    v.update(kw)
    return v


def test_prompt_placeholders_are_filled():
    txt = json.dumps(RI.render(SK))
    # the Skydo address is not sent: INV-10 compares the PIN, city and state Reducto reads with it in code
    assert "{{" not in txt and "ROHAN MEHTA" in txt and "Software development services" in txt and "Sholinganallur" not in txt


def test_good_invoice_passes_and_city_state_matches():
    res, v = run(GOOD)
    assert v["verdict"] == "PASS", v
    assert res["INV-10"]["outcome"] == "pass" and "Tamil Nadu" in res["INV-10"]["reason"]
    assert res["INV-07"]["outcome"] == "fail" and not res["INV-07"]["required"]


def test_place_match_pin_state_city_and_mismatch():
    addr = "24-b Some Colony, Gorakhpur, Uttar Pradesh 273001"
    assert RI.place_match({"pin_code": "273001"}, addr)[0] == "pass"
    assert RI.place_match({"state": "UP"}, addr)[0] == "pass"
    assert RI.place_match({"city": "Gorakhpur"}, addr)[0] == "pass"
    assert RI.place_match({"city": "Bangalore", "state": "Karnataka", "pin_code": "560083", "state_of_city": "Karnataka"}, addr)[0] == "fail"
    assert RI.place_match({}, addr)[0] == "needs_review"
    assert RI.place_match({"city": "Bengaluru"}, "MG Road, Bangalore, Karnataka 560001")[0] == "pass"


def test_skydo_address_only_india_is_not_compared():
    sk = SkydoRecord(exporter_id="1", business_legal_name="ROHAN MEHTA", communication_address="India",
                     business_description="Software development services")
    res, v = run(GOOD, sk=sk)
    assert res["INV-10"]["outcome"] == "not_evaluable" and v["verdict"] == "PASS"


def test_missing_exporter_place_holds():
    res, v = run(with_(exporter_place={"pin_code": None, "city": None, "state": None, "state_of_city": None}))
    assert res["INV-02"]["outcome"] == "fail" and "INV-02" in v["held_by"]


def test_buyer_without_place_or_in_india_holds():
    res, _ = run(with_(overseas_buyer_address=None, buyer_location={"in_india": "unclear", "country": None, "reason": ""}))
    assert res["INV-04"]["outcome"] == "fail"
    res, _ = run(with_(buyer_location={"in_india": "yes", "country": "IN", "reason": ""}))
    assert res["INV-04"]["outcome"] == "fail"


def test_date_window_calendar_months_and_not_after_upload():
    assert run(with_(invoice_date="2026-09-01"))[0]["INV-08"]["outcome"] == "pass"   # Dec upload -> from 1 Sep
    assert run(with_(invoice_date="2026-08-31"))[0]["INV-08"]["outcome"] == "fail"
    assert run(with_(invoice_date="2026-12-03"))[0]["INV-08"]["outcome"] == "pass"   # same day as upload
    assert run(with_(invoice_date="2026-12-04"))[0]["INV-08"]["outcome"] == "fail"   # after upload


def test_firc_is_accepted_with_only_name_and_file_checked():
    v = {"exporter_name": "Rohan Mehta", "issuing_platform": "none", "markings": "none",
         "is_export_invoice": {"document_kind": "firc", "answer": "yes", "reason": ""},
         "exporter_name_match": {"answer": "yes", "matched_on": "issuer_name", "reason": ""}}
    res, verdict = run(v)
    assert verdict["verdict"] == "PASS", verdict
    assert res["INV-DOC"]["outcome"] == "pass" and res["INV-08"]["outcome"] == "not_evaluable"


def test_transaction_report_and_proforma_are_not_invoices():
    assert run(with_(is_export_invoice={"document_kind": "transaction_report", "answer": "no", "reason": ""}))[0]["INV-DOC"]["outcome"] == "fail"
    assert run(with_(markings="proforma"))[0]["INV-DOC"]["outcome"] == "fail"
    assert run(with_(is_export_invoice={"document_kind": "platform_payment_notice", "answer": "yes", "reason": ""}))[0]["INV-DOC"]["outcome"] == "pass"


def test_toptal_notice_is_exempt_from_address_and_buyer_rules():
    v = with_(issuing_platform="toptal", exporter_address=None, overseas_buyer_name=None, overseas_buyer_address=None,
              exporter_place={"pin_code": None, "city": None, "state": None, "state_of_city": None},
              buyer_location={"in_india": "unclear", "country": None, "reason": ""},
              is_export_invoice={"document_kind": "platform_payment_notice", "answer": "yes", "reason": ""})
    res, verdict = run(v)
    assert verdict["verdict"] == "PASS", verdict
    assert res["INV-02"]["outcome"] == "not_evaluable" and res["INV-03"]["outcome"] == "pass" and res["INV-04"]["outcome"] == "pass"
    # the name must still match
    res, verdict = run({**v, "exporter_name": "Someone Else", "exporter_name_match": {"answer": "no", "matched_on": None, "reason": ""}})
    assert "INV-09" in verdict["held_by"]
    # a generic platform line item is not held on INV-11 (ops 22 Dec 2026)
    res, verdict = run({**v, "service_matches_business": {"answer": "no", "reason": "generic extra talent payment"}})
    assert res["INV-11"]["outcome"] == "not_evaluable" and verdict["verdict"] == "PASS", verdict


def test_vague_service_is_held_and_word_file_is_held():
    assert "INV-11" in run(with_(service_matches_business={"answer": "unclear", "reason": ""}))[1]["held_by"]
    assert "INV-FILE" in run(GOOD, path="x.docx")[1]["held_by"]


def test_safety_net_same_name_words_in_other_order_pass():
    v = with_(exporter_name="Mehta Rohan", exporter_name_match={"answer": "no", "matched_on": None, "reason": "no match"})
    res, vd = run(v)
    assert res["INV-09"]["outcome"] == "pass" and vd["verdict"] == "PASS"
    v = with_(exporter_name="Someone Else", exporter_name_match={"answer": "no", "matched_on": None, "reason": "no match"})
    assert run(v)[0]["INV-09"]["outcome"] == "fail"


def test_safety_net_self_billing_counts_as_invoice():
    v = with_(is_export_invoice={"document_kind": "invoice_issued_to_exporter", "answer": "no",
                                 "reason": "Invoice issued by the customer (self-billing) to the supplier."})
    assert run(v)[0]["INV-DOC"]["outcome"] == "pass"
    v = with_(is_export_invoice={"document_kind": "invoice_issued_to_exporter", "answer": "no", "reason": "Platform fee invoice."})
    assert run(v)[0]["INV-DOC"]["outcome"] == "fail"
