"""Generate rules/contract.yaml and rules/utility_bill.yaml from the rules workbook ("Field rules" tab).

The workbook stays the source of truth for: id, document, check type, compare-with, rule text, applies-when,
mandatory flag and failure action. The engine mapping (fields, comparator, params, status) lives in RULE_MAP
below. After generation the YAML files are hand-editable; re-running this script overwrites them
(use --out to write elsewhere and diff).
"""
from __future__ import annotations

import argparse
import hashlib
from datetime import date
from pathlib import Path

import openpyxl
import yaml

from . import config

FAIL_MAP = {"hard fail": "HARD_FAIL", "escalate to skydo compliance": "ESCALATE", "seek clarification": "SEEK_CLARIFICATION",
            "seek fresh document": "SEEK_FRESH_DOCUMENT", "manual check": "MANUAL_CHECK"}

PROVIDERS = ["KSEB", "KSEBL", "Kerala State Electricity Board", "BSNL", "MTNL", "Reliance Jio", "Jio", "Airtel", "Bharti Airtel", "Vodafone", "Vi ", "Idea",
             "ACT Fibernet", "Excitel", "Hathway", "Tikona", "Spectra", "You Broadband", "Tata Power", "Tata Play",
             "BESCOM", "HESCOM", "GESCOM", "MESCOM", "CESC", "MSEDCL", "MAHADISCOM", "Adani Electricity", "BSES", "TPDDL",
             "NDPL", "Torrent Power", "TANGEDCO", "TNEB", "TNPDCL", "UPPCL", "PVVNL", "MVVNL", "DVVNL", "PuVVNL", "PSPCL",
             "HPSEBL", "UHBVN", "DHBVN", "MGVCL", "DGVCL", "PGVCL", "UGVCL", "GUVNL", "JBVNL", "NBPDCL", "SBPDCL",
             "WBSEDCL", "APSPDCL", "APEPDCL", "TSSPDCL", "TSNPDCL", "TGSPDCL", "CSPDCL", "MPPKVVCL", "MPMKVVCL", "MPPGCL",
             "JVVNL", "AVVNL", "JdVVNL", "BRPL", "BYPL", "APDCL", "OPTCL", "TPCODL", "TPSODL", "TPNODL", "TPWODL",
             "Mahanagar Gas", "Indraprastha Gas", "IGL", "Adani Total Gas", "Gujarat Gas", "Bharat Gas", "HP Gas",
             "Indane", "BWSSB", "Delhi Jal Board", "Hyderabad Metropolitan Water", "HMWSSB", "Municipal Corporation",
             # full names / variants of providers that already count as recognised (added 2026-12-15, see rules/CHANGELOG.md)
             "TGNPDCL", "Telangana Northern Power Distribution", "Telangana Southern Power Distribution",
             "Bangalore Electricity Supply", "Hubli Electricity Supply", "Gulbarga Electricity Supply", "Mangalore Electricity Supply",
             "Chamundeshwari Electricity Supply", "Maharashtra State Electricity Distribution", "Tata Power Delhi Distribution",
             "Bharat Petroleum", "Hindustan Petroleum", "Indian Oil", "IndianOil"]

SUPPORT_DOCS = ["TRADE_LICENSE", "SHOP_ESTABLISHMENT", "GUMASTA_REGISTRATION", "CERTIFICATE_OF_PRACTICE", "UDYAM_CERTIFICATE"]


def ex(*fields, mode="any"):
    return dict(comparator="exists", left={"fields": list(fields)}, params={"mode": mode} if mode != "any" else {})


FIELD_MSG = "The {what} could not be read on the document. Please upload a clear, complete copy."

RULE_MAP: dict[str, dict] = {
    # ---------------- utility bill
    "UB-01": ex("account_holder_name") | {"customer_message": FIELD_MSG.format(what="account holder name")},
    "UB-02": ex("service_address") | {"customer_message": FIELD_MSG.format(what="service address")},
    "UB-03": ex("bill_date", "billing_period") | {"customer_message": "The bill date could not be read. Please upload a bill that clearly shows the issue date."},
    "UB-04": ex("utility_provider") | {"customer_message": FIELD_MSG.format(what="utility provider")},
    "UB-06": dict(comparator="date_within_months", left={"fields": ["bill_date", "billing_period"]}, params={"months": 3},
                  on_missing="not_evaluable",
                  customer_message="The Utility Bill provided is not dated within the last 3 months. Please upload a utility bill (e.g., electricity, water, gas) issued in the most recent three months."),
    "UB-07": dict(comparator="one_of", left={"fields": ["utility_provider"]},
                  params={"values": PROVIDERS, "match": "words", "unknown_outcome": "needs_review"},
                  customer_message="The document uploaded does not appear to be a valid utility bill. Please upload a recognized utility bill (e.g., electricity, water, piped gas) clearly showing the address and issue date."),
    "UB-08": dict(comparator="consumer_number_format", left={"fields": ["utility_provider", "consumer_numbers"]},
                  params={"patterns": {}}, on_missing="not_evaluable",
                  data_note="patterns: {provider substring: [regex]} is empty; fill from real bills, otherwise not_evaluable",
                  customer_message="The consumer number on the bill does not match the provider's usual format. Please confirm or upload a fresh copy."),
    "UB-09": dict(status="external_stub", comparator="date_not_past", left={"source": "supporting", "doc_types": ["TRADE_LICENSE"], "fields": ["valid_until"]},
                  customer_message="The Trade Licence on file has expired. Please upload a currently valid Trade Licence."),
    "UB-10": dict(status="external_stub", comparator="date_not_past", left={"source": "supporting", "doc_types": ["SHOP_ESTABLISHMENT"], "fields": ["valid_until"]},
                  customer_message="The Shop and Establishment Certificate on file is not valid on the review date. Please upload a current certificate."),
    "UB-11": dict(status="external_stub", comparator="date_not_past", left={"source": "supporting", "doc_types": ["GUMASTA_REGISTRATION"], "fields": ["valid_until"]},
                  customer_message="The Gumasta certificate on file has expired. Please upload a current certificate."),
    "UB-12": dict(comparator="one_of", left={"fields": ["utility_type"]},
                  params={"values": ["gas", "electricity", "water", "internet", "postpaid_mobile"]}, on_missing="needs_review",
                  customer_message="The document uploaded does not appear to be a valid utility bill. Please upload a recognized utility bill (electricity, gas, water, internet / wifi or postpaid mobile)."),
    "UB-13": dict(comparator="fuzzy_name_relationship", left={"fields": ["account_holder_name"]},
                  right={"source": "skydo", "fields": ["business_legal_name", "proprietor_registered_name", "proprietor_full_name", "proprietor_name"]},
                  customer_message="The Utility Bill provided is not in the proprietor's name. Please provide a bill in the proprietor's name or supporting documents linking the address to the proprietor."),
    "UB-14": dict(comparator="address_match", left={"fields": ["service_address", "service_pin_code"]},
                  right={"source": "skydo", "fields": ["communication_address"]},
                  customer_message="The address on the Utility Bill does not match the business address registered with Skydo. Please provide a Utility Bill for the registered address or update address details."),
    "UB-15": dict(status="external_stub", comparator="address_match", left={"fields": ["service_address", "service_pin_code"]},
                  right={"source": "external", "resolver": "gst_record"},
                  customer_message="The address on the Utility Bill does not match the address registered in the GST certificate. Please provide a Utility Bill for the GST-registered address or update address details."),
    "UB-16": dict(status="external_stub", comparator="fuzzy_name_relationship", left={"fields": ["account_holder_name"]},
                  right={"source": "supporting", "doc_types": SUPPORT_DOCS, "fields": ["holder_name", "business_name"]},
                  customer_message="The name on the Utility Bill does not match the name on your supporting business document. Please provide a bill in the owner's or business name, or documents linking the account holder to the owner."),
    "UB-17": dict(status="external_stub", comparator="address_match", left={"fields": ["service_address", "service_pin_code"]},
                  right={"source": "supporting", "doc_types": SUPPORT_DOCS, "fields": ["address"]},
                  customer_message="The address on the Utility Bill does not match the address on your supporting business document. Please provide a matching bill or update address details."),
    # ---------------- contract
    "CON-01": ex("exporter_name"), "CON-02": ex("overseas_buyer_name"),
    "CON-03": dict(comparator="buyer_address_or_place", left={"fields": ["overseas_buyer_address"]},
                   data_note="ops decision 17 Dec 2026: passes without an address if the contract names a place for the buyer "
                             "(registration state, governing law, where its team or clients are): Reducto field overseas_buyer_place_mentions"),
    "CON-04": ex("effective_date", "contract_date"), "CON-05": ex("term_duration", "end_date"), "CON-06": ex("scope_of_work"),
    "CON-07": ex("compensation_currency"), "CON-08": ex("compensation_amount"), "CON-09": ex("compensation_frequency"),
    "CON-10": ex("payment_terms"), "CON-11": ex("invoice_cadence"),
    "CON-13": dict(comparator="signature_block_complete", left={"fields": ["exporter_signature_block"]}),
    "CON-14": dict(comparator="signature_block_complete", left={"fields": ["buyer_signature_block"]}),
    "CON-15": ex("exporter_address"),
    "CON-17": dict(comparator="specific_text", left={"fields": ["scope_of_work"]}, params={"min_words": 5},
                   data_note="heuristic only (length / generic phrasing); a semantic judge would be better"),
    "CON-18": dict(comparator="signatories_differ", left={"fields": ["exporter_signature_block", "buyer_signature_block"]},
                   data_note="printed-name version: same signatory name on both sides -> needs_review. Identical-looking "
                             "signatures are not compared (no signature images in the frozen schema); see NOTES.md"),
    "CON-19": dict(comparator="pdf_signature_panel", left={"fields": ["exporter_signature_block.signature_type", "buyer_signature_block.signature_type"]},
                   right={"source": "external", "resolver": "pdf_metadata"}, on_missing="not_evaluable",
                   applies={"field_in": {"exporter_signature_block.signature_type": ["electronic_platform"],
                                         "buyer_signature_block.signature_type": ["electronic_platform"]}},
                   data_note="passes on a /Sig form field in the PDF (pypdf, file property; certificate not validated) or, since 17 Dec 2026, "
                             "an e-sign audit trail / signing certificate read by Reducto (e_signature_certificate)"),
    "CON-20": dict(comparator="boolean", left={"fields": ["draft_or_sample_watermark"]}, params={"expected": False},
                   customer_message="The contract carries a DRAFT or SAMPLE marking. Please upload the final signed contract."),
    "CON-21": dict(comparator="one_of", left={"fields": ["pages_signed"]}, params={"values": ["all_pages"]},
                   customer_message="Please upload the contract with signatures or initials on every page."),
    "CON-22": dict(comparator="pdf_metadata_recent", left={"fields": ["effective_date"]}, right={"source": "external", "resolver": "pdf_metadata"},
                   params={"hours": 24, "min_gap_days": 30}, on_missing="not_evaluable",
                   data_note="needs the upload timestamp (case.upload_time); the test set has dates only"),
    "CON-23": dict(comparator="contract_in_force", left={"fields": ["end_date", "term_duration", "effective_date"]},
                   customer_message="The contract appears to have expired. Please upload a contract that is currently in force."),
    "CON-24": dict(comparator="buyer_address_location",
                   left={"fields": ["overseas_buyer_address", "overseas_buyer_city", "overseas_buyer_state",
                                    "overseas_buyer_address_country", "overseas_buyer_country"]},
                   params={"any_part": True, "mentions_elsewhere": True, "literal_parts": False},
                   customer_message="The overseas buyer's address on the contract is missing or is in India. Please upload a contract showing the buyer's overseas address (at least its city, state or country).",
                   data_note="any_part true (ops decision 17 Dec 2026): a city, state or country alone is enough. mentions_elsewhere true: with none in an address, a place named for the buyer anywhere in the contract (Reducto field overseas_buyer_place_mentions) is enough. If any_part is false, literal_parts true: city, state and country must all be written in the address. false: state is only "
                             "needed for US/Canada/Australia, and the country may come from a US state or elsewhere in the contract"),
    "CON-25": dict(comparator="fuzzy_name", left={"fields": ["exporter_name", "exporter_signature_block.signatory_name"]},
                   right={"source": "skydo", "fields": ["business_legal_name"]}, params={"any_left": True, "short_first_name": True},
                   data_note="ops decision 17 Dec 2026: a shortened name word counts (Harsh Patil ~ Harshkumar Rameshbhai Patil: "
                             "at least two words, one identical, the others the start of a word of at least 4 letters). Passes if the exporter name OR the exporter's signatory / 'Represented by' name "
                             "matches Skydo (trade names such as 'Acme Web Studio, represented by Mr. X')",
                   customer_message="The exporter name on the contract does not match your name registered with Skydo. Please upload a contract in your registered name."),
    "CON-26": dict(comparator="address_match", left={"fields": ["exporter_address"]}, right={"source": "skydo", "fields": ["communication_address"]},
                   customer_message="The address on the contract does not match your registered address."),
    "CON-27": dict(comparator="keyword_overlap", left={"fields": ["scope_of_work"]},
                   right={"source": "skydo", "fields": ["business_description"]}, params={"min_shared": 1},
                   customer_message="The services in the contract do not appear to match your declared business activity.",
                   data_note="keyword heuristic; business_description is often 'Not on file'"),
    "CON-28": dict(status="external_stub", comparator="equals", left={"fields": ["overseas_buyer_name"]},
                   right={"source": "external", "resolver": "buyer_registry"},
                   applies={"field_in": {"overseas_buyer_type": ["company"]}}),
}
GENERIC_CONTRACT_MSG = ("The document uploaded as a contract does not appear to be a valid contract between the customer and the overseas buyer. "
                        "Please provide a clear, complete, and valid contract.")


def _yn(v) -> bool:
    return str(v).strip().lower().startswith("y")


def read_sheet(xlsx: Path) -> list[dict]:
    wb = openpyxl.load_workbook(xlsx, data_only=True)
    ws = wb["Field rules"]
    rows = list(ws.iter_rows(values_only=True))
    hdr_i = next(i for i, r in enumerate(rows) if r and r[0] == "Rule ID")
    hdr = [str(c) for c in rows[hdr_i]]
    return [dict(zip(hdr, r)) for r in rows[hdr_i + 1:] if r and r[0]]


def load_overrides() -> dict[str, dict]:
    """Deliberate deviations from the workbook (rules/overrides.yaml, logged in rules/CHANGELOG.md)."""
    f = config.RULES_XLSX.parent / "overrides.yaml"
    return (yaml.safe_load(f.read_text()) or {}) if f.exists() else {}


# Rules ops added that are not rows of the workbook (logged in rules/CHANGELOG.md). Written after the workbook's rules.
ADDED_RULES: dict[str, list[dict]] = {
    "CONTRACT_AGREEMENT": [
        {"id": "CON-SIG", "doc": "CONTRACT_AGREEMENT", "status": "implemented", "field_on_document": "Signatures",
         "check_type": "Presence", "compare_with": None,
         "rule_text": "Both parties have signed (added by ops 18 Dec 2026; title and date stay optional under CON-13/CON-14)",
         "applies_when": "Always", "mandatory": True, "on_fail": "MANUAL_CHECK", "on_missing": "needs_review",
         "comparator": "signature_present_both_parties",
         "left": {"fields": ["exporter_signature_block", "buyer_signature_block"]},
         "customer_message": "The contract has not been signed by all parties. Please upload a copy signed by both you and the overseas buyer."},
    ],
}


def build(xlsx: Path | None = None) -> dict[str, dict]:
    overrides = load_overrides()
    out = {}
    for doc_type, meta in config.DOC_TYPES.items():
        src = Path(xlsx or meta.get("rules_xlsx") or config.RULES_XLSX)
        rows = read_sheet(src)
        sel = [r for r in rows if str(r["Rule ID"]).startswith(meta["prefix"] + "-")]
        digest = hashlib.sha1(repr(sel).encode()).hexdigest()[:8]
        rules = []
        for r in sel:
            rid = r["Rule ID"]
            m = dict(RULE_MAP.get(rid) or {"status": "not_implemented", "not_implemented_reason": "no engine mapping defined"})
            fail = FAIL_MAP[str(r["If it fails"]).strip().lower()]
            msg = m.pop("customer_message", None)
            if msg is None and meta["prefix"] == "CON":
                msg = GENERIC_CONTRACT_MSG
            spec = {
                "id": rid, "doc": doc_type, "status": m.pop("status", "implemented"),
                "field_on_document": r["Field on document"], "check_type": r["Check"],
                "compare_with": r["Compare with"] if r["Compare with"] != "—" else None,
                "rule_text": r["Rule"], "applies_when": r["Applies when"], "mandatory": _yn(r["Mandatory"]),
                "on_fail": fail, "on_missing": m.pop("on_missing", "needs_review"),
            }
            if m.get("status") == "not_implemented" or spec["status"] == "not_implemented":
                spec["not_implemented_reason"] = m.pop("not_implemented_reason", "")
            spec.update(m)
            if msg:
                spec["customer_message"] = msg
            for k, v in (overrides.get(rid) or {}).items():
                spec[k] = {**(spec.get(k) or {}), **v} if isinstance(v, dict) else v
            rules.append(spec)
        rules += [dict(x) for x in ADDED_RULES.get(doc_type, [])]
        out[doc_type] = {"doc": doc_type, "version": f"{date.today().isoformat()}+{digest}",
                         "source": f"rules/{src.name} (Field rules tab)", "rules": rules}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--xlsx", help="one workbook for every doc type (default: each doc type's own workbook, see config.DOC_TYPES)")
    ap.add_argument("--out-dir", default=str(config.RULES_DIR))
    a = ap.parse_args(argv)
    for doc_type, doc in build(Path(a.xlsx) if a.xlsx else None).items():
        p = Path(a.out_dir) / Path(config.DOC_TYPES[doc_type]["rules"]).name
        p.write_text("# Generated by `python -m ob_pipeline import-rules`; hand-editable (re-running overwrites).\n"
                     + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=120))
        print(f"wrote {p} ({len(doc['rules'])} rules)")


if __name__ == "__main__":
    main()
