"""Reducto-led invoice test (21 Dec 2026): Reducto reads the invoice AND makes each rule's judgement.

Built the same way as the Reducto-led contract test (reducto_led.py) and kept apart from it and from the rule-based
pipeline: its own prompt (schemas/invoice_reducto_led.json), its own cache files (cache tag INVOICE_RL_<run>), its own
results. Rules INV-01..INV-11 are the rulebook's (rules/cross_validation_rules_contract_20261216.xlsx, Field rules),
with its required flags. Three checks apply the rulebook's definition of the document ("Invoice to overseas buyers")
and the 21 Dec 2026 ops decision on file types; they are marked as such in RULES.

Code does no judging of its own. Two checks are computed: INV-10 (the PIN, city and state Reducto read, looked up in
the Skydo address; ops 21 Dec 2026) and INV-08 (dated from the 1st of the month 3 months before upload, not after upload),
from the issue date Reducto reads; the reference date is when the document was uploaded.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from dateutil.relativedelta import relativedelta

from . import config
from .extract import extract_file
from .reducto_led import ACCEPTED_FILE_TYPES, _filled, _names_on_record, _ynu

TEMPLATE = config.ROOT / "schemas" / "invoice_reducto_led.json"
DOC_TYPE = "INVOICE"
MAX_AGE_MONTHS = 3  # rulebook INV-08 "within the last 3 months", counted in calendar months (ops 21 Dec 2026)

# id, what it checks (plain words), required?  (required flags as in the rulebook)
RULES = [
    ("INV-01", "Exporter name on the invoice", True),
    ("INV-02", "Exporter address on the invoice (city, state or PIN is enough)", True),  # ops 21 Dec 2026
    ("INV-03", "Overseas buyer name on the invoice", True),
    ("INV-04", "Overseas buyer address: a city, state or country outside India", True),  # ops 21 Dec 2026
    ("INV-05", "Invoice date on the invoice", True),
    ("INV-06", "Description of the services or goods", True),
    ("INV-07", "Invoice is signed or stamped", False),
    ("INV-08", "Invoice dated from the 1st of the month 3 months before upload, and not after upload", True),  # ops 21 Dec 2026
    ("INV-09", "Exporter name matches Skydo", True),
    ("INV-10", "Exporter address matches Skydo (PIN, city or state)", True),  # ops 21 Dec 2026: any one part
    ("INV-11", "Services fit the declared business activity", True),
    # Not separate rows in the rulebook: they apply its definition of the document, "Invoice to overseas buyers".
    ("INV-DOC", "Document is an invoice issued by the exporter (not a proforma, quote, receipt, contract or screenshot)", True),
    ("INV-FILE", "File is a PDF or an image, not a Word or other editable file", True),  # ops 21 Dec 2026, as CON-FILE
]
REQUIRED = {r for r, _, m in RULES if m}

# INV-10 (ops 21 Dec 2026): the exporter's PIN, city or state on the invoice - any one - must match the Skydo address.
# Reducto reads the three parts from the exporter's own block; the comparison below is a plain lookup.
_STATE_ALIASES = {"up": "uttar pradesh", "mp": "madhya pradesh", "hp": "himachal pradesh", "ap": "andhra pradesh",
                  "tn": "tamil nadu", "wb": "west bengal", "uk": "uttarakhand", "j&k": "jammu and kashmir", "nct of delhi": "delhi",
                  "orissa": "odisha", "uttaranchal": "uttarakhand", "pondicherry": "puducherry"}
_CITY_VARIANTS = [{"bangalore", "bengaluru"}, {"gurgaon", "gurugram"}, {"bombay", "mumbai"}, {"calcutta", "kolkata"},
                  {"madras", "chennai"}, {"trivandrum", "thiruvananthapuram"}, {"pondicherry", "puducherry"},
                  {"allahabad", "prayagraj"}, {"baroda", "vadodara"}, {"mysore", "mysuru"}, {"mangalore", "mangaluru"},
                  {"cochin", "kochi"}, {"calicut", "kozhikode"}, {"vizag", "visakhapatnam"}, {"belgaum", "belagavi"},
                  {"orissa", "odisha"}, {"budgam", "badgam"}, {"new delhi", "delhi"}]


def _norm(t) -> str:
    return re.sub(r"[^a-z0-9& ]+", " ", str(t or "").lower()).strip()


def _has(hay: str, needle: str) -> bool:
    needle = re.sub(r"\s+", " ", needle).strip()
    return bool(needle) and re.search(r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])", re.sub(r"\s+", " ", hay)) is not None


_NAME_SKIP = {"mr", "mrs", "ms", "shri", "smt", "dr", "m s", "pvt", "private", "ltd", "limited", "llp", "inc", "llc", "co", "corp"}


def _name_words(n) -> frozenset:
    return frozenset(w for w in re.findall(r"[a-z]+", str(n or "").lower()) if w not in _NAME_SKIP)


def same_name_words(name, names_on_record) -> bool:
    """Safety net for INV-09 (22 Dec 2026): the exporter name on the invoice has exactly the same words as a name on
    record, in any order (e.g. 'Deepika Mani' and 'MANI DEEPIKA'). The prompt already counts this as a match; Reducto
    sometimes answers otherwise."""
    w = _name_words(name)
    return bool(w) and any(w == _name_words(n) for n in names_on_record)


def place_match(place: dict, skydo_address: str | None) -> tuple[str, str]:
    """('pass' | 'fail' | 'needs_review', reason). Any one of PIN, city or state matching passes."""
    pl = place or {}
    pin = re.sub(r"\D", "", str(pl.get("pin_code") or ""))
    pin = pin if len(pin) == 6 else ""
    city, state = _norm(pl.get("city")), _norm(pl.get("state"))
    state = _STATE_ALIASES.get(state, state)
    # ops 21 Dec 2026: the state a written city is in counts as the invoice's state (Reducto names it, e.g. Chennai -> Tamil Nadu)
    via_city = _norm(pl.get("state_of_city"))
    via_city = _STATE_ALIASES.get(via_city, via_city)
    if not (pin or city or state):
        return "needs_review", "no exporter PIN, city or state on the invoice to compare"
    sk = _norm(skydo_address)
    if pin and pin in re.findall(r"(?<!\d)\d{6}(?!\d)", re.sub(r"(\d{3})\s(\d{3})", r"\1\2", str(skydo_address or ""))):
        return "pass", "matched on PIN code"
    if state and (_has(sk, state) or any(_has(sk, a) for a, b in _STATE_ALIASES.items() if b == state and len(a) > 3)):
        return "pass", "matched on state"
    if via_city and via_city != state and (_has(sk, via_city) or any(_has(sk, x) for x, y in _STATE_ALIASES.items() if y == via_city and len(x) > 3)):
        return "pass", f"matched on state (the invoice's city is in {pl.get('state_of_city')})"
    if city:
        names = {city} | next((v for v in _CITY_VARIANTS if city in v), set())
        if any(_has(sk, n) for n in names):
            return "pass", "matched on city or district"
    given = ", ".join(x for x, ok in (("PIN", pin), ("city", city), ("state", state)) if ok)
    return "fail", f"the {given} on the invoice do not match the Skydo address"

WHAT = {r: w for r, w, _ in RULES}
NOT_IN_RULEBOOK = {"INV-DOC", "INV-FILE"}


def render(sk) -> dict:
    text = TEMPLATE.read_text()
    names = _names_on_record(sk)
    fill = {
        "{{KNOWN_NAMES}}": "; ".join(f"'{n}'" for n in names) if names else "(no names on record)",
        "{{SKYDO_ADDRESS}}": f"'{sk.communication_address}'" if sk and sk.communication_address else "(no address on record)",
        "{{BUSINESS_DESCRIPTION}}": (sk.business_description if sk and sk.business_description else "(no declared activity on record)"),
    }
    for k, v in fill.items():
        text = text.replace(k, json.dumps(str(v), ensure_ascii=False)[1:-1])
    return json.loads(text)["instructions"]


def extract(path, sk, run: str = "r1", force: bool = False):
    return extract_file(path, DOC_TYPE, instructions=render(sk), cache_tag=f"INVOICE_RL_{run}", force=force)


def _iso(x) -> date | None:
    try:
        return date.fromisoformat(str(x).strip()[:10])
    except (TypeError, ValueError):
        return None


def evaluate(values: dict, sk, path=None, reference_date: date | None = None, max_age_months: int = MAX_AGE_MONTHS) -> dict:
    """Rule outcomes from Reducto's answers. Outcomes: pass / fail / needs_review / not_evaluable."""
    v = values or {}
    res = {}

    def put(rid, outcome, reason):
        res[rid] = {"rule_id": rid, "what": WHAT[rid], "required": rid in REQUIRED, "outcome": outcome, "reason": reason}

    def present(rid, field):
        ok = _filled(v.get(field))
        put(rid, "pass" if ok else "fail", "found on the invoice" if ok else "not found on the invoice")

    present("INV-01", "exporter_name")
    pl = v.get("exporter_place") or {}
    has_place = any(_filled(pl.get(f)) for f in ("pin_code", "city", "state"))
    put("INV-02", "pass" if has_place else "fail",
        "exporter " + ", ".join(n for f, n in (("pin_code", "PIN"), ("city", "city"), ("state", "state")) if _filled(pl.get(f))) + " on the invoice"
        if has_place else "no exporter city, state or PIN on the invoice")
    present("INV-03", "overseas_buyer_name")
    present("INV-05", "invoice_date_as_printed")
    present("INV-06", "service_description")

    sg = v.get("signature") or {}
    put("INV-07", "pass" if sg.get("present") is True else "fail",
        f"signed or stamped ({sg.get('kind') or 'kind not given'})" if sg.get("present") is True else "no signature or stamp")

    # INV-08: computed from the issue date Reducto read, against the reference date (upload date).
    # ops 21 Dec 2026: calendar months counted from the upload (case creation) date, e.g. uploaded in December ->
    # dated 1 September or later; and not dated after the upload date.
    d, ref = _iso(v.get("invoice_date")), reference_date or date.today()
    lo = (ref - relativedelta(months=max_age_months)).replace(day=1)
    if d is None:
        put("INV-08", "fail", "no readable issue date")
    elif d > ref:
        put("INV-08", "fail", f"dated {d}, after the upload date {ref}")
    elif d < lo:
        put("INV-08", "fail", f"dated {d}, before {lo} (uploaded {ref}; accepted from the 1st of the month {max_age_months} months earlier)")
    elif v.get("invoice_date_ambiguous") is True:
        # the other reading (day and month swapped) may fall outside the window
        try:
            alt = date(d.year, d.day, d.month)
        except ValueError:
            alt = None
        if alt and not (lo <= alt <= ref):
            put("INV-08", "needs_review", f"dated {d} if day-month, {alt} if month-day; only one reading is within {max_age_months} months")
        else:
            put("INV-08", "pass", f"dated {d} (day and month order unclear, but both readings are within {max_age_months} months)")
    else:
        put("INV-08", "pass", f"dated {d}, between {lo} and the upload date {ref}")

    nm = v.get("exporter_name_match") or {}
    if not _names_on_record(sk):
        put("INV-09", "not_evaluable", "no name on file in Skydo to compare with")
    else:
        lab = {"issuer_name": "the issuer's name", "signatory_or_stamp": "the signature or stamp", "payee_account_name": "the payee account name"}
        if nm.get("answer") != "yes" and same_name_words(v.get("exporter_name"), _names_on_record(sk)):
            put("INV-09", "pass", "the exporter name on the invoice has the same words as a name on record, in another order (code check)")
        else:
            put("INV-09", _ynu(nm.get("answer")),
                (f"matched on {lab.get(nm.get('matched_on'), 'a name')}: " if nm.get("answer") == "yes" else "") + (nm.get("reason") or ""))

    if not (sk and sk.communication_address) or not re.sub(r"\b(india|x)\b", "", _norm(sk.communication_address)).strip():
        put("INV-10", "not_evaluable", "not applicable: the Skydo address on file is empty or only 'India', so there is nothing to compare")
    else:
        put("INV-10", *place_match(pl, sk.communication_address))

    bm = v.get("service_matches_business") or {}
    if not (sk and sk.business_description):
        put("INV-11", "not_evaluable" if _filled(v.get("service_description")) else "needs_review",
            "not applicable: no declared business description on file" if _filled(v.get("service_description"))
            else "no declared business description on file and no description on the invoice")
    else:
        put("INV-11", _ynu(bm.get("answer")), bm.get("reason") or "")

    di = v.get("is_export_invoice") or {}
    mk = v.get("markings")
    if mk in ("draft", "sample", "proforma", "quotation_or_estimate"):
        put("INV-DOC", "fail", f"marked {mk.replace('_', ' ')}")
    else:
        # accepted kinds (ops 21 Dec 2026): an invoice (incl. platform, paid, self-billing), a platform notice of payment, a FIRC
        kind = di.get("document_kind")
        # Safety net (22 Dec 2026): a self-billing invoice (issued by the customer, the exporter as supplier) is accepted;
        # Reducto sometimes files it as an invoice issued to the exporter while saying in its reason that it is self-billing.
        if kind == "invoice_issued_to_exporter" and re.search(r"self[- ]?bill", str(di.get("reason") or ""), re.I):
            kind = "invoice"
            di = {**di, "reason": (di.get("reason") or "") + " Self-billing invoices are accepted (code check)."}
        out = ("needs_review" if di.get("answer") == "unclear" or not kind
               else "pass" if kind in ("invoice", "platform_payment_notice", "firc") else "fail")
        put("INV-DOC", out,
            f"{(di.get('document_kind') or 'unknown').replace('_', ' ')}: {di.get('reason') or ''}".strip(": "))

    # INV-04 (ops 21 Dec 2026): the buyer's block must name a city, state or country that places the buyer outside India.
    bl = v.get("buyer_location") or {}
    if not _filled(v.get("overseas_buyer_address")) and bl.get("in_india") != "no":
        put("INV-04", "fail", "the buyer's block names no place")
    else:
        put("INV-04", _ynu(bl.get("in_india"), yes="fail", no="pass"),
            {"yes": "buyer is in India", "no": f"buyer is outside India ({bl.get('country') or 'country not given'})"}.get(
                bl.get("in_india"), "the place given does not show the buyer's country") + (f": {bl.get('reason')}" if bl.get("reason") else ""))

    # Ops 21 Dec 2026: a FIRC (bank inward remittance certificate) is always acceptable in place of an invoice; the invoice
    # field checks do not apply to it. The exporter (beneficiary) name and the file type are still checked.
    if (di.get("document_kind") == "firc") and mk not in ("draft", "sample", "proforma", "quotation_or_estimate"):
        put("INV-DOC", "pass", "FIRC (bank inward remittance certificate): accepted in place of an invoice")
        for rid in ("INV-02", "INV-03", "INV-04", "INV-05", "INV-06", "INV-07", "INV-08", "INV-10", "INV-11"):
            put(rid, "not_evaluable", "not applicable: the document is a FIRC")

    # Ops 21 Dec 2026: Toptal and Deel documents (invoices and notices of payment) never print the exporter's address and
    # are issued by the platform, which pays the exporter. So for them a missing exporter address is not held, and the
    # platform counts as the overseas buyer. The exporter's name must still match Skydo; the other checks still apply.
    plat = v.get("issuing_platform")
    if plat in ("toptal", "deel") and res.get("INV-DOC", {}).get("outcome") == "pass":
        P = {"toptal": "Toptal", "deel": "Deel"}[plat]
        if res["INV-02"]["outcome"] != "pass":
            put("INV-02", "not_evaluable", f"not applicable: {P} documents do not print the exporter's address (ops 21 Dec 2026)")
            if res.get("INV-10", {}).get("outcome") in ("fail", "needs_review"):
                put("INV-10", "not_evaluable", f"not applicable: no exporter address on a {P} document")
        for rid in ("INV-03", "INV-04"):
            if res[rid]["outcome"] != "pass":
                put(rid, "pass", f"{P} document: the platform counts as the overseas buyer (ops 21 Dec 2026)")
        # Ops 22 Dec 2026 (272697): the platform writes its own generic line items ("extra talent payment"), so the
        # services-vs-business check is not held on a Toptal or Deel document.
        if res.get("INV-11", {}).get("outcome") in ("fail", "needs_review"):
            put("INV-11", "not_evaluable", f"not applicable: {P} writes its own generic line items (ops 22 Dec 2026)")

    if path is None:
        put("INV-FILE", "not_evaluable", "not applicable: no file given")
    else:
        ext = Path(str(path)).suffix.lower()
        ok = ext in ACCEPTED_FILE_TYPES
        put("INV-FILE", "pass" if ok else "fail",
            f"{ext or 'no extension'} file accepted" if ok else f"{ext or 'no extension'} file: only PDFs and images are accepted")
    return res


def verdict(res: dict, only: set | None = None) -> dict:
    """Approve only if every required rule passed or does not apply; otherwise a person reviews it.
    only: restrict to these rule ids (e.g. the rulebook rows alone)."""
    items = {r: x for r, x in res.items() if only is None or r in only}
    held = [r for r, x in items.items() if x["required"] and (x["outcome"] in ("fail", "needs_review") or (
        x["outcome"] == "not_evaluable" and not x["reason"].startswith("not applicable")))]
    warn = [r for r, x in items.items() if not x["required"] and x["outcome"] in ("fail", "needs_review")]
    return {"verdict": "MANUAL_REVIEW" if held else "PASS", "held_by": held, "warnings": warn}
