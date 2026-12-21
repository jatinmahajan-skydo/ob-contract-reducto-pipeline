"""Reducto-led contract test (Dec 2026): Reducto reads the contract AND makes each rule's judgement.

Separate from the rule-based pipeline (rules_engine / comparators): its own prompt (schemas/contract_reducto_led.json),
its own cache files (cache tag CONTRACT_RL_<run>), its own results. The rules are the ones finalised with ops on
17-18 Dec 2026 (see rules/CHANGELOG.md); the only difference in policy is CON-20 (DRAFT/SAMPLE marking), which is
required here.

Per contract: fill the prompt's placeholders with Skydo data -> one Reducto extract call -> map each answer
('yes' / 'no' / 'unclear', or a value read) to a rule outcome -> verdict. Code does no matching of its own; the only
non-Reducto input is the PDF digital-signature object for CON-19 (a file property, read with pypdf).
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from . import config
from .extract import extract_file

TEMPLATE = config.ROOT / "schemas" / "contract_reducto_led.json"
DOC_TYPE = "CONTRACT_AGREEMENT"

# id, what it checks (plain words), required?
RULES = [
    ("CON-01", "Exporter name on the contract", True),
    ("CON-02", "Buyer name on the contract", True),
    ("CON-03", "Buyer address, or a place for the buyer, on the contract", True),
    ("CON-04", "Contract date on the contract", True),
    ("CON-05", "Term or end date stated", False),
    ("CON-06", "Scope of work described", True),
    ("CON-07", "Payment currency stated", False),
    ("CON-08", "Payment amount stated", False),
    ("CON-09", "Payment frequency stated", False),
    ("CON-10", "Payment terms stated", False),
    ("CON-11", "Invoice frequency stated", False),
    ("CON-13", "Exporter has signed, with printed name", False),
    ("CON-14", "Buyer signature block complete (name, title, date, signature)", False),
    ("CON-15", "Exporter address on the contract", False),
    ("CON-17", "Scope of work is specific", False),
    ("CON-18", "Two different people sign (names and signatures)", True),
    ("CON-19", "E-signature backed by a digital signature or an audit trail", True),
    ("CON-20", "No DRAFT or SAMPLE marking", True),
    ("CON-21", "Every page signed, not only the last", False),
    ("CON-22", "PDF not created just before upload", False),
    ("CON-23", "Contract in force on the review date", False),
    ("CON-24", "Buyer is outside India", True),
    ("CON-25", "Exporter name matches Skydo", True),
    ("CON-26", "Exporter address matches Skydo", False),
    ("CON-27", "Work fits the declared business activity", False),
    ("CON-28", "Buyer exists in a company registry", False),
    ("CON-SIG", "Both parties have signed", True),   # added by ops 18 Dec 2026, see rules/CHANGELOG.md
    ("CON-FILE", "File is a PDF or an image, not a Word or other editable file", True),  # added by ops 21 Dec 2026
]
# CON-FILE: ops accept PDFs and images (scans, photos); Word and other editable files are held.
ACCEPTED_FILE_TYPES = {".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".heic", ".webp"}
REQUIRED = {r for r, _, m in RULES if m}
WHAT = {r: w for r, w, _ in RULES}


def _names_on_record(sk) -> list[str]:
    out = []
    for f in ("business_legal_name", "proprietor_registered_name", "proprietor_full_name", "proprietor_name"):
        v = (getattr(sk, f, None) or "").strip() if sk else ""
        if v and v.lower() not in [x.lower() for x in out]:
            out.append(v)
    return out


def render(sk, review_date: date | None) -> dict:
    """The prompt for one exporter: placeholders filled with its Skydo data and the review date."""
    text = TEMPLATE.read_text()
    names = _names_on_record(sk)
    fill = {
        "{{KNOWN_NAMES}}": "; ".join(f"'{n}'" for n in names) if names else "(no names on record)",
        "{{SKYDO_ADDRESS}}": f"'{sk.communication_address}'" if sk and sk.communication_address else "(no address on record)",
        "{{BUSINESS_DESCRIPTION}}": (sk.business_description if sk and sk.business_description else "(no declared activity on record)"),
        "{{REVIEW_DATE}}": (review_date or date.today()).isoformat(),
    }
    for k, v in fill.items():
        text = text.replace(k, json.dumps(str(v), ensure_ascii=False)[1:-1])
    return json.loads(text)["instructions"]


def extract(path, sk, review_date, run: str = "r1", force: bool = False):
    return extract_file(path, DOC_TYPE, instructions=render(sk, review_date), cache_tag=f"CONTRACT_RL_{run}", force=force)


def _has_pdf_signature(path) -> bool | None:
    from .resolvers import pdf_metadata
    r = pdf_metadata(SimpleNamespace(file_path=str(path) if path else None), {})
    return None if r.unavailable else bool(r.values[0][1]["has_digital_signature"])


def _ynu(ans, yes="pass", no="fail"):
    return {"yes": yes, "no": no}.get(ans, "needs_review")


def evaluate(values: dict, sk, path=None) -> dict:
    """Rule outcomes from Reducto's answers. Outcomes: pass / fail / needs_review / not_evaluable."""
    v = values or {}
    res = {}

    def put(rid, outcome, reason):
        res[rid] = {"rule_id": rid, "what": WHAT[rid], "required": rid in REQUIRED, "outcome": outcome, "reason": reason}

    def present(rid, *fields):
        ok = any(_filled(v.get(f)) for f in fields)
        put(rid, "pass" if ok else "fail", "found on the contract" if ok else "not found on the contract")

    present("CON-01", "exporter_name")
    present("CON-02", "overseas_buyer_name")
    present("CON-04", "contract_date")
    present("CON-05", "term_duration", "end_date")
    present("CON-06", "scope_of_work")
    present("CON-07", "compensation_currency")
    present("CON-08", "compensation_amount")
    present("CON-09", "compensation_frequency")
    present("CON-10", "payment_terms")
    present("CON-11", "invoice_cadence")
    present("CON-15", "exporter_address")

    bl = dict(v.get("buyer_location") or {})
    # Prompt v3: a place for the buyer must come with the quoted clause it was taken from (address, registration,
    # governing law / courts, team or clients, data-protection law). No quote, or a quote that is an email / web address,
    # means the place is not established (ops decision 18 Dec 2026: an email domain never gives a location).
    if "quote" in bl and bl.get("in_india") == "no":
        q = str(bl.get("quote") or "")
        if not _filled(q) or re.search(r"@|https?://|www\.|\.(com|net|org|io|ai|au|uk|ae)\b", q, re.I):
            bl.update(in_india="unclear", source="none", place=None,
                      reason="the place given for the buyer is not backed by an address, registration, governing-law or team/clients clause")
    has_place = bl.get("source") not in (None, "none") and _filled(bl.get("place"))
    if _filled(v.get("overseas_buyer_address")):
        put("CON-03", "pass", "buyer address found on the contract")
    elif has_place:
        put("CON-03", "pass", f"no buyer address, but a place is named for the buyer ({bl.get('source')})")
    else:
        put("CON-03", "fail", "no buyer address and no place named for the buyer")
    put("CON-24", _ynu(bl.get("in_india"), yes="fail", no="pass"),
        {"yes": "buyer is in India", "no": f"buyer is outside India ({bl.get('source') or 'place named'})"}.get(
            bl.get("in_india"), "cannot tell where the buyer is") + (f": {bl.get('reason')}" if bl.get("reason") else ""))

    eb, bb = v.get("exporter_signature_block") or {}, v.get("buyer_signature_block") or {}
    miss = [k for k, ok in (("printed name", _filled(eb.get("signatory_name"))), ("signature", eb.get("signature_present") is True)) if not ok]
    put("CON-13", "fail" if miss else "pass", ("missing: " + ", ".join(miss)) if miss else "signature and printed name present")
    miss = [k for k, ok in (("printed name", _filled(bb.get("signatory_name"))), ("title", _filled(bb.get("title"))),
                            ("date", _filled(bb.get("date"))), ("signature", bb.get("signature_present") is True)) if not ok]
    put("CON-14", "fail" if miss else "pass", ("missing: " + ", ".join(miss)) if miss else "all parts present")

    unsigned = [p for p, b in (("exporter", eb), ("buyer", bb)) if b.get("signature_present") is not True]
    put("CON-SIG", "fail" if unsigned else "pass", ("no signature from the " + " and the ".join(unsigned)) if unsigned else "both parties have signed")

    sc = v.get("scope_specific") or {}
    put("CON-17", _ynu(sc.get("answer")), sc.get("reason") or "")
    ss = v.get("same_signatory") or {}
    put("CON-18", _ynu(ss.get("answer"), yes="fail", no="pass"), ss.get("reason") or "")

    es = v.get("e_signature") or {}
    claimed = es.get("claimed_electronic") is True or "electronic_platform" in (eb.get("signature_type"), bb.get("signature_type"))
    if not claimed:
        put("CON-19", "not_evaluable", "not applicable: no e-signature claimed")
    else:
        sig = _has_pdf_signature(path)
        if sig:
            put("CON-19", "pass", "the PDF holds a digital signature")
        elif es.get("certificate_present") is True:
            put("CON-19", "pass", "e-sign audit trail or signing certificate on the contract" + (f" ({es.get('evidence')})" if es.get("evidence") else ""))
        elif es.get("signing_record") is True:
            put("CON-19", "pass", "e-signed: each signer's block shows the signing time and email or IP (platform signing record)")
        else:
            put("CON-19", "needs_review", "e-signature claimed, but no digital signature in the PDF, no audit trail or certificate, and no signing time with email or IP for each signer")

    dm = v.get("draft_or_sample_marking")
    put("CON-20", "fail" if dm is True else "pass", "DRAFT or SAMPLE marking found" if dm is True else "no DRAFT or SAMPLE marking")
    ps = v.get("pages_signed")
    put("CON-21", {"all_pages": "pass", "signature_page_only": "fail"}.get(ps, "needs_review"),
        {"all_pages": "every page signed", "signature_page_only": "only the signature page is signed"}.get(ps, "could not tell which pages are signed"))
    put("CON-22", "not_evaluable", "not applicable: upload time not available in the test set")
    ci = v.get("contract_in_force") or {}
    put("CON-23", _ynu(ci.get("answer")), ci.get("reason") or "")

    nm = v.get("exporter_name_match") or {}
    if not _names_on_record(sk):
        put("CON-25", "not_evaluable", "no name on file in Skydo to compare with")
    else:
        put("CON-25", _ynu(nm.get("answer")), (f"matched through the {'signatory / Represented by' if nm.get('match_type') == 'signatory_or_represented_by' else 'exporter'} name: " if nm.get("answer") == "yes" else "") + (nm.get("reason") or ""))
    am = v.get("exporter_address_match") or {}
    if not (sk and sk.communication_address):
        put("CON-26", "not_evaluable", "no address on file in Skydo to compare with")
    else:
        put("CON-26", _ynu(am.get("answer")), am.get("reason") or "")
    bm = v.get("scope_matches_business") or {}
    if not (sk and sk.business_description):
        if _filled(v.get("scope_of_work")):
            put("CON-27", "not_evaluable", "not applicable: no declared business description on file, and the contract states the services")
        else:
            put("CON-27", "needs_review", "no declared business description on file and no scope on the contract")
    else:
        put("CON-27", _ynu(bm.get("answer")), bm.get("reason") or "")
    put("CON-28", "not_evaluable", "not built: needs a company registry lookup")
    if path is None:
        put("CON-FILE", "not_evaluable", "not applicable: no file given")
    else:
        ext = Path(str(path)).suffix.lower()
        ok = ext in ACCEPTED_FILE_TYPES
        put("CON-FILE", "pass" if ok else "fail",
            f"{ext or 'no extension'} file accepted" if ok else f"{ext or 'no extension'} file: only PDFs and images are accepted")
    return res


def verdict(res: dict) -> dict:
    """Approve only if every required rule passed or does not apply; otherwise a person reviews it."""
    held = [r for r, x in res.items() if x["required"] and (x["outcome"] in ("fail", "needs_review") or (
        x["outcome"] == "not_evaluable" and not x["reason"].startswith("not applicable")))]
    warn = [r for r, x in res.items() if not x["required"] and x["outcome"] in ("fail", "needs_review")]
    return {"verdict": "MANUAL_REVIEW" if held else "PASS", "held_by": held, "warnings": warn}


def _filled(x) -> bool:
    return x is not None and str(x).strip() not in ("", "null", "None")

