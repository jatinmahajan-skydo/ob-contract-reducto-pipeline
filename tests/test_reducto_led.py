"""Reducto-led pipeline: prompt filling and answer -> check -> verdict mapping (no Reducto calls)."""
import json
from datetime import date

from ob_pipeline import reducto_led as RL
from ob_pipeline.skydo_data import SkydoRecord

SK = SkydoRecord(exporter_id="1", business_legal_name="ROHAN MEHTA", proprietor_full_name="Rohan Mehta",
                 communication_address="12 Park Road, Salt Lake, Kolkata 700091", business_description="Web development services")

GOOD = {
    "exporter_name": "Acme Web Studio", "overseas_buyer_name": "Example Pty Ltd", "overseas_buyer_address": "Unit 4, Sunbury VIC 3429, Australia",
    "contract_date": "15 October 2026", "scope_of_work": "Redesign and rebuild the client's website with a booking form",
    "draft_or_sample_marking": False, "pages_signed": "signature_page_only",
    "exporter_signature_block": {"signatory_name": "Mr. Rohan Mehta", "title": None, "date": None, "signature_present": True, "signature_type": "handwritten"},
    "buyer_signature_block": {"signatory_name": "A B", "title": None, "date": None, "signature_present": True, "signature_type": "handwritten"},
    "buyer_location": {"in_india": "no", "country": "AU", "place": "Australia", "quote": "Address: Unit 4, … Sunbury VIC 3429, Australia", "source": "address", "reason": "address in Australia"},
    "same_signatory": {"both_names_present": True, "answer": "no", "reason": "different people"},
    "e_signature": {"claimed_electronic": False, "signing_record": False, "certificate_present": False, "evidence": None},
    "scope_specific": {"answer": "yes", "reason": ""}, "contract_in_force": {"answer": "yes", "reason": ""},
    "exporter_name_match": {"answer": "yes", "matched_name": "Mr. Rohan Mehta", "match_type": "signatory_or_represented_by", "reason": ""},
    "exporter_address_match": {"answer": "unclear", "reason": ""}, "scope_matches_business": {"answer": "yes", "reason": ""},
}


def test_prompt_placeholders_are_filled():
    ins = RL.render(SK, date(2026, 12, 18))
    txt = json.dumps(ins)
    assert "{{" not in txt and "ROHAN MEHTA" in txt and "2026-12-18" in txt


def test_good_contract_is_approved():
    v = RL.verdict(RL.evaluate(GOOD, SK))
    assert v["verdict"] == "PASS" and v["held_by"] == []


def test_missing_buyer_signature_holds():
    bad = json.loads(json.dumps(GOOD)); bad["buyer_signature_block"]["signature_present"] = False
    assert "CON-SIG" in RL.verdict(RL.evaluate(bad, SK))["held_by"]


def test_place_from_an_email_is_not_a_place():
    bad = json.loads(json.dumps(GOOD)); bad["overseas_buyer_address"] = None
    bad["buyer_location"].update(quote="contact the client via someone@example.com.au", source="address")
    held = RL.verdict(RL.evaluate(bad, SK))["held_by"]
    assert "CON-24" in held and "CON-03" in held


def test_e_signature_needs_proof_only_when_claimed():
    claimed = json.loads(json.dumps(GOOD)); claimed["e_signature"]["claimed_electronic"] = True
    assert "CON-19" in RL.verdict(RL.evaluate(claimed, SK))["held_by"]
    claimed["e_signature"]["signing_record"] = True
    assert RL.verdict(RL.evaluate(claimed, SK))["verdict"] == "PASS"


def test_word_file_is_held_but_pdf_and_images_are_not():
    # CON-FILE (ops, 21 Dec 2026): Word and other editable files are held; PDFs and images are accepted.
    assert "CON-FILE" in RL.verdict(RL.evaluate(GOOD, SK, "contract.docx"))["held_by"]
    for name in ("contract.pdf", "contract.PDF", "scan.jpg", "photo.png"):
        assert RL.evaluate(GOOD, SK, name)["CON-FILE"]["outcome"] == "pass"
