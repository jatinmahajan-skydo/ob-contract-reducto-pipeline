"""Comparators. Each: fn(left: dict[name, Field], right: Right, params: dict, ctx) -> Out.

Outcomes are pass / fail / needs_review / not_evaluable, never a bool. Engine-level rules (not here):
missing left value -> rule.on_missing; low extraction confidence turns fail into needs_review.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Callable

from dateutil.relativedelta import relativedelta

from . import normalize as N
from .context import CaseContext, Field, Out, Right
from .places import CITIES, STATES

COMPARATORS: dict[str, Callable] = {}
HANDLES_MISSING: set[str] = set()
PERSON_SUFFIXES = ("holder_name", "owner_name", "proprietor_name", "proprietor_registered_name", "proprietor_full_name")


def comparator(name: str, handles_missing: bool = False):
    def deco(fn):
        COMPARATORS[name] = fn
        if handles_missing:
            HANDLES_MISSING.add(name)
        return fn
    return deco


def _first(left: dict[str, Field]) -> Field:
    return next(iter(left.values()))


def _first_present(left: dict[str, Field]) -> Field | None:
    return next((f for f in left.values() if f.present), None)


# ------------------------------------------------------------- existence
@comparator("exists", handles_missing=True)
def exists(left, right, params, ctx):
    mode = params.get("mode", "any")
    flags = {k: f.present for k, f in left.items()}
    ok = all(flags.values()) if mode == "all" else any(flags.values())
    if ok:
        return Out("pass", "present", "present and readable", {k: f.value for k, f in left.items() if f.present})
    return Out("fail", "not found on the document (extraction returned null for " + ", ".join(left) + ")",
               "present and readable", None)


@comparator("signature_block_complete", handles_missing=True)
def signature_block_complete(left, right, params, ctx):
    """params.required: subset of signatory_name/title/date/signature that must be present
    (default: all four). Parts not required are reported in the message but never fail."""
    f = _first(left)
    b = f.value if isinstance(f.value, dict) else {}
    need = {"signatory_name": bool(b.get("signatory_name")), "title": bool(b.get("title")),
            "date": bool(b.get("date")), "signature": b.get("signature_present") is True}
    required = list(params.get("required") or need.keys())
    exp = ", ".join(required)
    missing = [k for k in required if not need[k]]
    advisory = [k for k, v in need.items() if k not in required and not v]
    note = ("; not required but absent: " + ", ".join(advisory)) if advisory else ""
    if not missing:
        return Out("pass", exp + " present" + note, exp, b)
    return Out("fail", "missing in signature block: " + ", ".join(missing) + note, exp, b)


@comparator("signatories_differ", handles_missing=True)
def signatories_differ(left, right, params, ctx):
    """CON-18, printed-name version: the two parties must not have the same signatory. The frozen schema has no
    signature images, so identical-looking signatures under different printed names are NOT caught (see NOTES.md)."""
    names = []
    for k, f in left.items():
        b = f.value if isinstance(f.value, dict) else {}
        names.append(b.get("signatory_name"))
    if len(names) != 2 or not all(names):
        return Out("needs_review", "a printed signatory name is missing, so the two parties cannot be compared",
                   "different signatories", None)
    m = N.compare_names(names[0], names[1])
    if m.kind in ("exact", "subset"):
        return Out("needs_review", "the same printed name signs for both parties (" + m.kind + " match): check who signed",
                   "different signatories", "same name on both sides")
    if m.kind == "needs_review":
        return Out("needs_review", f"cannot compare the two signatory names automatically: {m.detail}", "different signatories", None)
    return Out("pass", "different printed signatory names for the two parties", "different signatories", "different names")


@comparator("signature_present_both_parties", handles_missing=True)
def signature_present_both(left, right, params, ctx):
    state = {k: bool(isinstance(f.value, dict) and f.value.get("signature_present") is True) for k, f in left.items()}
    missing = [k for k, v in state.items() if not v]
    if not missing:
        return Out("pass", "both parties have signed", "both signatures present", state)
    return Out("fail", "no signature in: " + ", ".join(missing), "both signatures present", state)


# ---------------------------------------------------------------- values
def _norm(s) -> str:
    return re.sub(r"[\s_\-]+", " ", str(s).strip().lower())


def _word_seq(text) -> list[str]:
    """Lower-case alphanumeric words; runs of single letters are joined ('T G N P D C L' -> 'tgnpdcl')."""
    words = re.findall(r"[a-z0-9]+", str(text).lower())
    out, run = [], []
    for w in words + [""]:
        if len(w) == 1 and w.isalpha():
            run.append(w)
            continue
        if run:
            out.append("".join(run))
            run = []
        if w:
            out.append(w)
    return out


def _contains_words(hay: list[str], needle: list[str]) -> bool:
    n = len(needle)
    return n > 0 and any(hay[i:i + n] == needle for i in range(len(hay) - n + 1))


@comparator("one_of")
def one_of(left, right, params, ctx):
    f = _first_present(left) or _first(left)
    allowed = [_norm(v) for v in params["values"]]
    v = _norm(f.value)
    if params.get("match") == "words":
        # whole-word match of a listed name inside the extracted one; never inside a word,
        # so short names such as 'Vi' or 'Idea' do not match 'service' or 'ideal'
        hv = _word_seq(f.value)
        hit = any(_contains_words(hv, _word_seq(a)) for a in params["values"] if a and hv)
    elif params.get("match") == "substring":
        hit = any(a in v or v in a for a in allowed if a and v)
    else:
        hit = v in allowed
    if hit:
        return Out("pass", f"{f.value!r} is accepted", params["values"], f.value)
    return Out(params.get("unknown_outcome", "fail"),
               f"{f.value!r} is not in the accepted list" + ("; list may be incomplete, verify" if params.get("unknown_outcome") == "needs_review" else ""),
               params["values"], f.value)


@comparator("equals")
def equals(left, right, params, ctx):
    f = _first(left)
    exp = params["value"] if "value" in params else (right.values[0][1] if right.values else None)
    ok = _norm(f.value) == _norm(exp)
    return Out("pass" if ok else "fail", "equal" if ok else "not equal", exp, f.value)


@comparator("contains")
def contains(left, right, params, ctx):
    f = _first(left)
    ok = _norm(params["substring"]) in _norm(f.value)
    return Out("pass" if ok else "fail", "contains substring" if ok else "substring not found", params["substring"], f.value)


@comparator("boolean")
def boolean(left, right, params, ctx):
    f = _first(left)
    exp = params["expected"]
    ok = f.value is exp
    return Out("pass" if ok else "fail", f"value is {f.value}", exp, f.value)


@comparator("regex_format")
def regex_format(left, right, params, ctx):
    f = _first(left)
    ok = re.fullmatch(params["pattern"], str(f.value).strip()) is not None
    return Out("pass" if ok else "fail", "format ok" if ok else "format mismatch", params["pattern"], f.value)


@comparator("consumer_number_format")
def consumer_number_format(left, right, params, ctx):
    prov = _norm(left["utility_provider"].value or "") if "utility_provider" in left else ""
    nums = left.get("consumer_numbers")
    table = {k.lower(): v for k, v in (params.get("patterns") or {}).items()}
    pats = next((v for k, v in table.items() if k in prov), None)
    if not pats:
        return Out("not_evaluable", f"no known consumer-number layout configured for provider {left['utility_provider'].value!r}")
    values = [str(i.get("value", "")) for i in (nums.value or []) if isinstance(i, dict)] if nums else []
    if any(re.fullmatch(p, v) for p in pats for v in values):
        return Out("pass", "a consumer number matches the provider layout", pats, values)
    return Out("fail", "no consumer number matches the provider layout", pats, values)


# ----------------------------------------------------------------- dates
def _periods(f: Field, ctx: CaseContext):
    """bill_date -> candidates; billing_period -> end date candidates."""
    if f.name.endswith("period"):
        _, end = N.parse_date_range(f.value, ctx.dayfirst)
        return end
    return N.parse_date(f.value, ctx.dayfirst)


def _per_candidate(dp, test):
    res = {test(c) for c in dp.candidates}
    return res.pop() if len(res) == 1 else None  # None = interpretations disagree


@comparator("date_within_months")
def date_within_months(left, right, params, ctx):
    f = _first_present(left)
    months = params.get("months", 3)
    if f.name == "bill_date" and "billing_period" in left and left["billing_period"].present:
        dp = N.resolve_bill_date(f.value, left["billing_period"].value, ctx.dayfirst, ctx.review_date)
    elif f.name == "bill_date":
        dp = N.resolve_bill_date(f.value, None, ctx.dayfirst, ctx.review_date)
    else:
        dp = _periods(f, ctx)
    exp = f"on/after {ctx.review_date - relativedelta(months=months)} and not after {ctx.review_date}"
    if not dp.ok:
        return Out("needs_review", f"date {f.value!r} could not be parsed ({dp.error})", exp, f.value)
    lo = ctx.review_date - relativedelta(months=months)

    def verdict(d: date):
        if d > ctx.review_date:
            return "future"
        return "ok" if d >= lo else "stale"

    v = _per_candidate(dp, verdict)
    shown = [str(c) for c in dp.candidates]
    if v is None:
        return Out("needs_review", f"ambiguous date {f.value!r} (readings {shown}) gives different results", exp, f.value)
    why = f" ({dp.note})" if dp.note else ""
    if v == "ok":
        return Out("pass", f"{shown[0]} is within {months} months of review date" + (" (ambiguous format; all readings agree)" if dp.ambiguous else why), exp, shown[0])
    if v == "future":
        return Out("fail", f"{shown[0]} is after the review date{why}", exp, shown[0])
    return Out("fail", f"{shown[0]} is older than {months} months{why}", exp, shown[0])


@comparator("date_not_future")
def date_not_future(left, right, params, ctx):
    f = _first(left)
    dp = N.parse_date(f.value, ctx.dayfirst)
    if not dp.ok:
        return Out("needs_review", f"date {f.value!r} could not be parsed", f"<= {ctx.review_date}", f.value)
    v = _per_candidate(dp, lambda d: d <= ctx.review_date + timedelta(days=params.get("grace_days", 0)))
    if v is None:
        return Out("needs_review", "ambiguous date gives different results", f"<= {ctx.review_date}", f.value)
    return Out("pass" if v else "fail", "not in the future" if v else "date is in the future", f"<= {ctx.review_date}", str(dp.candidates[0]))


@comparator("date_not_past")
def date_not_past(left, right, params, ctx):
    out = _date_not_past(left, right, params, ctx)
    kind = {"pass": "valid on review date", "fail": "validity date has passed"}.get(out.outcome, "validity date unclear or ambiguous")
    out.pairs = [{"right_label": "review_date", "outcome": out.outcome, "match_kind": kind}]
    return out


def _date_not_past(left, right, params, ctx):
    """Validity date must not have passed on the review date."""
    f = _first(left)
    dp = N.parse_date(f.value, ctx.dayfirst)
    exp = f">= {ctx.review_date}"
    if not dp.ok:
        return Out("needs_review", f"validity date {f.value!r} could not be parsed", exp, f.value)
    v = _per_candidate(dp, lambda d: d + timedelta(days=params.get("grace_days", 0)) >= ctx.review_date)
    if v is None:
        return Out("needs_review", "ambiguous validity date gives different results", exp, f.value)
    return Out("pass" if v else "fail", "valid on review date" if v else "validity date has passed", exp, str(dp.candidates[0]))


_DUR = re.compile(r"(\d+)\s*(?:\(\d+\)\s*)?(day|week|month|year)s?", re.I)
_WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "twelve": 12, "eighteen": 18, "twenty-four": 24}


@comparator("contract_in_force", handles_missing=True)
def contract_in_force(left, right, params, ctx):
    end, term, eff = left["end_date"], left["term_duration"], left["effective_date"]
    exp = f"in force on {ctx.review_date}"
    if end.present:
        dp = N.parse_date(end.value, ctx.dayfirst)
        if not dp.ok:
            return Out("needs_review", f"end date {end.value!r} could not be parsed", exp, end.value)
        v = _per_candidate(dp, lambda d: d >= ctx.review_date)
        if v is None:
            return Out("needs_review", "ambiguous end date gives different results", exp, end.value)
        return Out("pass" if v else "fail", "end date not passed" if v else f"agreement ended {dp.candidates[0]}", exp, end.value)
    if term.present:
        t = str(term.value)
        m = _DUR.search(t)
        e = N.parse_date(eff.value, ctx.dayfirst) if eff.present else None
        if not m:
            m2 = re.search(r"\b(" + "|".join(_WORDNUM) + r")\b[\s\-]*(?:\(\d+\)\s*)?(day|week|month|year)s?", t, re.I)
            m = m2
        if m and e and e.ok and not e.ambiguous:
            n = int(m.group(1)) if m.group(1).isdigit() else _WORDNUM[m.group(1).lower()]
            unit = m.group(2).lower() + "s"
            endd = e.candidates[0] + relativedelta(**{unit: n})
            if endd < ctx.review_date:
                return Out("needs_review", f"fixed term {t!r} from {e.candidates[0]} computes to {endd}, before review date; may auto-renew, check", exp, t)
        return Out("pass", "no fixed end date stated; term is open-ended or running", exp, t)
    if eff.present:
        return Out("needs_review", "effective date given but neither term nor end date", exp, eff.value)
    return Out("needs_review", "no term, end date or effective date to judge validity", exp, None)


@comparator("pdf_metadata_recent")
def pdf_metadata_recent(left, right, params, ctx):
    """CON-22: PDF created within `hours` of upload while the contract claims an older effective date."""
    if right.unavailable:
        return Out("not_evaluable", right.unavailable)
    meta = right.values[0][1]
    created = meta.get("creation_date")
    if created is None or ctx.upload_time is None:
        return Out("not_evaluable", "needs both PDF creation date and upload timestamp (upload time not supplied)" if created else "PDF has no creation date metadata")
    eff = N.parse_date(_first(left).value, ctx.dayfirst)
    if not eff.ok:
        return Out("not_evaluable", "effective date unparseable")
    hours = params.get("hours", 24)
    fresh = abs((ctx.upload_time.replace(tzinfo=None) - created.replace(tzinfo=None)).total_seconds()) <= hours * 3600
    older = all(c < created.date() - timedelta(days=params.get("min_gap_days", 30)) for c in eff.candidates)
    if fresh and older:
        return Out("needs_review", f"PDF created {created:%Y-%m-%d %H:%M} within {hours}h of upload but effective date is {eff.candidates[0]}", "creation date consistent with effective date", str(created))
    return Out("pass", "PDF creation date not suspicious", None, str(created))


@comparator("pdf_signature_panel")
def pdf_signature_panel(left, right, params, ctx):
    """CON-19: if a block claims an electronic-platform signature, the PDF should hold a real digital signature."""
    if right.unavailable:
        return Out("not_evaluable", right.unavailable)
    has = right.values[0][1]["has_digital_signature"]
    if has:
        return Out("pass", "PDF contains a digital signature field", "real digital signature", True)
    # Many platforms flatten the PDF and append a signing certificate / audit trail instead of a /Sig field
    # (ops decision 17 Dec 2026: that counts). Read by Reducto: e_signature_certificate.
    cert = ctx.field("e_signature_certificate.present").value if ctx else None
    if cert is True:
        ev = ctx.field("e_signature_certificate.evidence").value
        return Out("pass", "the contract carries an e-signature audit trail / signing certificate" + (f" ({ev})" if ev else ""),
                   "real digital signature or e-sign audit trail", True)
    return Out("needs_review", "signature claimed as electronic platform but PDF has no digital signature field (could be an image overlay): check PDF signature panel / audit trail", "real digital signature", False)


# ------------------------------------------------------------------ text
_GENERIC_SCOPE = re.compile(r"^(the )?services?( as (described|set out|defined))?\b.*$", re.I)


@comparator("specific_text")
def specific_text(left, right, params, ctx):
    f = _first(left)
    words = re.findall(r"\w+", str(f.value))
    mn = params.get("min_words", 5)
    if len(words) < mn or _GENERIC_SCOPE.match(str(f.value).strip()) and len(words) < 2 * mn:
        return Out("needs_review", f"scope is short/generic ({len(words)} words); judge whether specific to the engagement", f"specific to engagement (>= {mn} words)", f.value)
    return Out("pass", "scope describes concrete work (heuristic: length, not boilerplate)", None, f.value)


_STOP = {"with", "that", "this", "from", "have", "will", "services", "service", "work", "provide", "providing",
         "and", "the", "for", "business", "company", "related", "other", "various", "including", "based", "online"}


def _kw(text) -> set[str]:
    out = set()
    for t in re.findall(r"[a-z]{4,}", str(text).lower()):
        if t in _STOP:
            continue
        for suf in ("ing", "ers", "er", "ed", "es", "s", "ment"):
            if t.endswith(suf) and len(t) - len(suf) >= 4:
                t = t[: -len(suf)]
                break
        out.add(t)
    return out


@comparator("keyword_overlap")
def keyword_overlap(left, right, params, ctx):
    out = _keyword_overlap(left, right, params, ctx)
    if right.values:
        out.pairs = [{"right_label": right.values[0][0], "outcome": out.outcome,
                      "match_kind": "shares terms with the declared activity" if out.outcome == "pass" else "no shared terms (heuristic)"}]
    return out


def _keyword_overlap(left, right, params, ctx):
    f = _first(left)
    if not right.values:
        return Out("not_evaluable", right.unavailable or "no declared business activity")
    desc = right.values[0][1]
    shared = _kw(f.value) & _kw(desc)
    if len(shared) >= params.get("min_shared", 1):
        return Out("pass", f"scope and declared activity share terms: {sorted(shared)[:5]}", desc, f.value)
    return Out("needs_review", "no shared terms between scope of work and declared activity (heuristic only; semantic check needed)", desc, f.value)


# ------------------------------------------------------- names / address
def _person(label: str) -> bool:
    return label.endswith(PERSON_SUFFIXES)


_RANK = {"exact": 4, "subset": 3, "partial": 2, "none": 1, "needs_review": 0}


_NAME_PAIR_OUTCOME = {"exact": "pass", "subset": "pass", "partial": "needs_review", "needs_review": "needs_review", "none": "fail"}


def _dedupe(values):
    """Skip comparison values that repeat an earlier one from the same source (e.g. proprietor_name == registered name)."""
    seen, out = set(), []
    for lab, v in values:
        key = (lab.split(".")[0], re.sub(r"\W+", "", str(v).casefold()))
        if v and key not in seen:
            seen.add(key)
            out.append((lab, v))
    return out


@comparator("fuzzy_name")
def fuzzy_name(left, right, params, ctx):
    if params.get("any_left") and len(left) > 1:
        # CON-25 (ops decision 17 Dec 2026): the exporter may be named by a trade name with the person shown as
        # "Represented by" / signatory. Compare every name read and keep the best result.
        order = {"pass": 3, "needs_review": 2, "not_evaluable": 1, "fail": 0}
        tries = [(k, fuzzy_name({k: f}, right, {**params, "any_left": False}, ctx)) for k, f in left.items() if f.present]
        if tries:
            k, best = max(tries, key=lambda t: order[t[1].outcome])
            if k != next(iter(left)):
                best.reason = f"{best.reason} (using the exporter's signatory name; the name given for the exporter did not match)"
            return best
    out = _fuzzy_name(left, right, params, ctx)
    f = _first(left)
    if f.present:
        out.pairs = [{"right_label": lab, "outcome": _NAME_PAIR_OUTCOME[m.kind], "match_kind": m.how}
                     for lab, v in _dedupe(right.values) for m in [N.compare_names(f.value, v)]]
    return out


def _short_form_match(a, b) -> bool:
    """Every word of the shorter name is a word of the longer one or the start of one (at least 4 letters), with at
    least two words and at least one word identical. "Harsh Patil" ~ "Harshkumar Rameshbhai Patil"; a lone
    "Ram" or "Rahul Kumar" ~ "Rahul Sharma" do not match. Ops decision 17 Dec 2026 (CON-25)."""
    ta, tb = N.normalize_name(a).tokens, N.normalize_name(b).tokens
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if len(short) < 2:
        return False
    pool, exact = list(long_), 0
    for t in short:
        i = next((i for i, u in enumerate(pool) if t == u), None)
        if i is not None:
            exact += 1
        else:
            i = next((i for i, u in enumerate(pool) if len(t) >= 4 and u.startswith(t) and len(u) > len(t)), None)
            if i is None:
                return False
        pool.pop(i)
    return exact >= 1


def _fuzzy_name(left, right, params, ctx):
    f = _first(left)
    allow_family = params.get("allow_family", False)
    if not right.values:
        return Out("not_evaluable", right.unavailable or "no name to compare with")
    results = [(lab, v, N.compare_names(f.value, v)) for lab, v in right.values if v]
    if not results:
        return Out("not_evaluable", "no comparison name on file")
    expected = [v for _, v, _ in results]
    best = max(results, key=lambda r: _RANK[r[2].kind])
    lab, v, m = best
    if m.kind in ("exact", "subset"):
        return Out("pass", f"matches {lab} ({m.kind}{', ' + m.detail if m.detail else ''})", expected, f.value)
    if m.kind == "needs_review":
        return Out("needs_review", f"cannot compare automatically: {m.detail}", expected, f.value)
    info = N.normalize_name(f.value)
    if allow_family:
        if info.relation:
            rel = [N.compare_names(info.relation, rv) for _, rv in right.values if rv]
            if any(r.kind in ("exact", "subset", "partial") for r in rel):
                return Out("needs_review", f"name carries relationship marker ({info.relation.strip()!r}) pointing at the owner: establish relationship", expected, f.value)
        if m.kind == "partial":
            return Out("needs_review", f"partial name match with {lab} ({m.detail}): possible father/mother/spouse; establish relationship", expected, f.value)
        if not any(_person(l) for l, _ in right.values) and params.get("business_name_only_is_review", True):
            return Out("needs_review", "differs from the business name; no proprietor/owner name resolved (see skydo.proprietor_note), cannot rule out the owner's own name", expected, f.value)
        return Out("fail", "account holder does not match owner/business name and shares no name part", expected, f.value)
    if params.get("short_first_name") and m.kind in ("partial", "none"):
        for slab, sv in right.values:
            if sv and _short_form_match(f.value, sv):
                return Out("pass", f"matches {slab} (short form of a name, e.g. Harsh for Harshkumar)", expected, f.value)
    if m.kind == "partial":
        return Out("needs_review", f"only part of the name matches {lab}: {m.detail}", expected, f.value)
    return Out("fail", "names do not match", expected, f.value)


@comparator("fuzzy_name_relationship")
def fuzzy_name_relationship(left, right, params, ctx):
    return fuzzy_name(left, right, {**params, "allow_family": True}, ctx)


_NO_LOCALITY = ("non-Latin script", "no comparable locality words", "too little address text to compare")


@comparator("address_match")
def address_match(left, right, params, ctx):
    out = _address_match(left, right, params, ctx)
    f = _first(left)
    if params.get("skip_if_right_too_short") and out.outcome == "needs_review" and f.present and all(
            N.compare_addresses(str(f.value), v, params.get("min_coverage", 0.5)).how in _NO_LOCALITY[1:]
            for _, v in _dedupe(right.values)):
        # Decision 2 (2026-12-15): Skydo holds only a country/too little text, so nothing to compare; UB-17 covers it.
        out = Out("not_evaluable", "not applicable: the address Skydo holds is too short to compare (country only); "
                  "the bill address is checked against the supporting documents by UB-17")
        out.pairs = [{"right_label": lab, "outcome": "not_evaluable", "match_kind": "Skydo address too short (country only)"}
                     for lab, _ in _dedupe(right.values)]
        return out
    if f.present:
        text = str(f.value)
        pin = left.get("service_pin_code")
        if pin is not None and pin.present and not N.extract_pins(text):
            text = f"{text} {pin.value}"
        out.pairs = []
        for lab, v in _dedupe(right.values):
            m = N.compare_addresses(text, v, params.get("min_coverage", 0.5))
            out.pairs.append({"right_label": lab, "outcome": m.outcome, "match_kind": m.how,
                              "pin": {"equal": "same", "differ": "different"}.get(m.pin_status, "unknown"),
                              "locality_overlap_pct": None if m.how in _NO_LOCALITY else int(round(m.coverage * 100))})
    return out


def _address_match(left, right, params, ctx):
    f = _first(left)
    text = str(f.value)
    pin = left.get("service_pin_code")
    if pin is not None and pin.present and not N.extract_pins(text):
        text = f"{text} {pin.value}"
    if not right.values:
        return Out("not_evaluable", right.unavailable or "no address to compare with")
    results = [(lab, v, N.compare_addresses(text, v, params.get("min_coverage", 0.5))) for lab, v in right.values if v]
    if not results:
        return Out("not_evaluable", "no comparison address on file")
    order = {"pass": 2, "needs_review": 1, "fail": 0}
    lab, v, m = max(results, key=lambda r: order[r[2].outcome])
    return Out(m.outcome, f"vs {lab}: {m.detail}", [v for _, v, _ in results], f.value)


# --------------------------------------------------------- buyer location
_US = {"us", "usa", "united states", "united states of america", "america"}
_US_STATES = dict(x.split(":") for x in (
    "al:alabama ak:alaska az:arizona ar:arkansas ca:california co:colorado ct:connecticut de:delaware fl:florida ga:georgia "
    "hi:hawaii id:idaho il:illinois in:indiana ia:iowa ks:kansas ky:kentucky la:louisiana me:maine md:maryland "
    "ma:massachusetts mi:michigan mn:minnesota ms:mississippi mo:missouri mt:montana ne:nebraska nv:nevada nh:new_hampshire "
    "nj:new_jersey nm:new_mexico ny:new_york nc:north_carolina nd:north_dakota oh:ohio ok:oklahoma or:oregon pa:pennsylvania "
    "ri:rhode_island sc:south_carolina sd:south_dakota tn:tennessee tx:texas ut:utah vt:vermont va:virginia wa:washington "
    "wv:west_virginia wi:wisconsin wy:wyoming dc:district_of_columbia").split())
_US_STATE_NAMES = set(_US_STATES) | {v.replace("_", " ") for v in _US_STATES.values()}
_STATE_NEEDED = _US | {"canada", "australia"}


def _place(v) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", str(v or "").lower().replace(".", ""))).strip()


# A place named anywhere in the contract for the buyer counts (ops decision 17 Dec 2026: a registration state such as
# "a Delaware corporation", or an indirect hint such as governing law "State of Wyoming", "UK GDPR", "US-based clients").
# Mentions that do not say where the buyer is: currency, US statutes and federal registers.
_NOT_A_PLACE = re.compile(r"US\$|U\.?S\.? ?dollars?|\bUSD\b|U\.S\.C\b|United States (?:Copyright|Patent)[^.,;]*|Copyright Act", re.I)


def buyer_place_mentions(ctx) -> list[str]:
    """Places outside India that the contract ties to the buyer, as read by Reducto: overseas_buyer_place_mentions
    (registration, address, governing law, venue, where its team or clients are) and overseas_buyer_country."""
    if ctx is None:
        return []
    vals = list(ctx.field("overseas_buyer_place_mentions").value or []) + [ctx.field("overseas_buyer_country").value]
    out = []
    for v in vals:
        v = str(v or "").strip()
        if not v or _NOT_A_PLACE.search(v) or re.search(r"\b(india|bharat)\b", v, re.I) or v in out:
            continue
        out.append(v)
    return out


@comparator("buyer_address_or_place", handles_missing=True)
def buyer_address_or_place(left, right, params, ctx):
    """CON-03: the buyer's address is written, or the contract names where the buyer is (registration state, governing
    law, where its team or clients are). Ops decision 17 Dec 2026."""
    if any(f.present for f in left.values()):
        return Out("pass", "present", "buyer address, or a place for the buyer", {k: f.value for k, f in left.items() if f.present})
    m = buyer_place_mentions(ctx)
    if m:
        return Out("pass", "no buyer address written, but the contract names a place for the buyer: " + ", ".join(m[:3]),
                   "buyer address, or a place for the buyer", m[:3])
    return Out("fail", "not found on the document: no buyer address and no place named for the buyer",
               "buyer address, or a place for the buyer", None)


@comparator("buyer_address_location", handles_missing=True)
def buyer_address_location(left, right, params, ctx):
    """CON-24: the buyer's address must not be in India, and city, state and country should be present.
    India written as the country -> fail. Only an Indian state/city name without a country -> needs_review (Punjab,
    Salem, Delhi also exist elsewhere). A missing part -> needs_review. See params.literal_parts in the rule.
    params.any_part (default since 17 Dec 2026, Skydo ops decision): a city, a state or a country on its own is enough;
    only an address with none of them is held. The India checks above still apply.
    params.mentions_elsewhere (17 Dec 2026): with no place in an address, a place named anywhere in the contract for the
    buyer (registration state, governing law, where its team or clients are) also passes."""
    addr = left["overseas_buyer_address"].value
    city, state, in_addr = (_place(left[k].value) for k in ("overseas_buyer_city", "overseas_buyer_state", "overseas_buyer_address_country"))
    exp = "address outside India with a city, state or country" if params.get("any_part", False) else "address outside India with city, state and country"
    if in_addr in ("india", "bharat", "republic of india") or re.search(r"\bindia\b\W*(\d{6})?\W*$", str(addr), re.I):
        return Out("fail", "the buyer's address is in India", exp, addr)
    literal = params.get("literal_parts", False)
    country = in_addr
    if not country and not literal:
        country = "usa" if state in _US_STATE_NAMES else _place(left["overseas_buyer_country"].value)
    if not in_addr and state not in _US_STATE_NAMES and ((set(state.split()) & STATES) or (set(city.split()) & CITIES)):
        return Out("needs_review", "the buyer's address names an Indian state or city and no country: check it is not in India", exp, addr)
    if params.get("any_part", False):
        if city or state or in_addr:
            return Out("pass", "buyer address is outside India and names a city, state or country", exp, addr)
        if params.get("mentions_elsewhere", False):
            m = buyer_place_mentions(ctx)
            if m:
                return Out("pass", "no city, state or country in a buyer address, but the contract names a place for the buyer: "
                           + ", ".join(m[:3]), exp, m[:3])
        return Out("needs_review", "no city, state or country for the buyer, in an address or anywhere in the contract", exp, addr)
    missing = [] if city else ["city"]
    if not state and (literal or not country or country in _STATE_NEEDED):
        missing.append("state")
    if not country:
        missing.append("country")
    # city-states: the country is the city
    if not literal and "city" in missing and country in ("singapore", "hong kong", "monaco"):
        missing.remove("city")
    if missing:
        return Out("needs_review", "buyer address does not show: " + ", ".join(missing), exp, addr)
    return Out("pass", "buyer address is outside India; city, state and country are identified", exp, addr)
