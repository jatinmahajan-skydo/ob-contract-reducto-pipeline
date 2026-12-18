"""Stage 3: normalisers for names, addresses, dates, PIN codes, amounts. Pure functions."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime

from dateutil import parser as dtparser
from rapidfuzz import fuzz
from .places import PLACES

# ----------------------------------------------------------------- names
TITLES = {"mr", "mrs", "ms", "miss", "shri", "shree", "sri", "smt", "shrimati", "dr", "kumari", "late",
          "messrs", "sh", "er", "adv", "prof", "mx", "kum", "mister", "madam"}
COMPANY_SUFFIXES = {"pvt", "ltd", "private", "limited", "llp", "inc", "llc", "co", "company", "corp",
                    "corporation", "and", "the", "of"}
REL_RE = re.compile(r"\b(s/o|d/o|w/o|c/o|h/o|son of|daughter of|wife of|husband of|care of)\b", re.I)


def script_of(text: str) -> str:
    """'latin' | 'non_latin' | 'mixed' | 'none' by alphabetic characters."""
    lat = non = 0
    for ch in text:
        if ch.isalpha():
            if unicodedata.name(ch, "").startswith("LATIN"):
                lat += 1
            else:
                non += 1
    if lat and non:
        return "mixed"
    return "latin" if lat else ("non_latin" if non else "none")


@dataclass
class NameInfo:
    raw: str
    tokens: list[str]
    script: str
    needs_review: bool = False
    relation: str | None = None  # text after S/O, D/O, W/O, C/O
    notes: list[str] = field(default_factory=list)


def _tokens(s: str) -> list[str]:
    s = unicodedata.normalize("NFKC", s).casefold()
    s = re.sub(r"\bm\s*/\s*s\b", " ", s)
    toks = [t for t in re.split(r"[^\w]+", s) if t and not t.isdigit()]
    toks = [t.replace("_", "") for t in toks]
    return [t for t in toks if t and t not in TITLES and t not in COMPANY_SUFFIXES]


def normalize_name(raw: str | None) -> NameInfo:
    raw = (raw or "").strip()
    script = script_of(raw)
    relation = None
    main = raw
    m = REL_RE.search(raw)
    if m:
        main, relation = raw[: m.start()], raw[m.end():]
    info = NameInfo(raw=raw, tokens=_tokens(main), script=script, relation=relation)
    if relation:
        info.notes.append("relationship marker in name")
    if script in ("non_latin", "mixed"):
        info.needs_review = True
        info.notes.append("non-Latin script: no transliteration performed, needs human/vision review")
    return info


def _tok_kind(a: str, b: str) -> str | None:
    """How two name words match: 'eq', 'initial', 'spelling' or None."""
    if a == b:
        return "eq"
    if (len(a) == 1 and b.startswith(a)) or (len(b) == 1 and a.startswith(b)):
        return "initial"
    if len(a) >= 4 and len(b) >= 4 and fuzz.ratio(a, b) >= 85:
        return "spelling"
    # one-letter transliteration variants of longer name words (Dutta / Datta)
    if len(a) >= 5 and len(b) >= 5 and fuzz.ratio(a, b) >= 80:
        return "spelling"
    return None


def _tok_match(a: str, b: str) -> bool:
    return _tok_kind(a, b) is not None


@dataclass
class NameMatch:
    kind: str  # exact | subset | partial | none | needs_review
    score: float
    matched: int
    detail: str = ""
    how: str = ""  # category for dashboards, never contains the names themselves


def compare_names(a: str | None, b: str | None) -> NameMatch:
    ia, ib = normalize_name(a), normalize_name(b)
    if ia.needs_review or ib.needs_review:
        return NameMatch("needs_review", 0.0, 0, "non-Latin script", "non-Latin script")
    ta, tb = ia.tokens, ib.tokens
    if not ta or not tb:
        return NameMatch("needs_review", 0.0, 0, "empty name after normalisation", "name empty after normalisation")
    if ta == tb or "".join(ta) == "".join(tb):
        return NameMatch("exact", 1.0, len(ta), "", "exact")
    if "".join(sorted(ta)) == "".join(sorted(tb)):
        return NameMatch("exact", 1.0, len(ta), "", "same words, different order")
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    pool = list(long_)
    m, kinds = 0, []
    for t in short:
        for i, u in enumerate(pool):
            k = _tok_kind(t, u)
            if k:
                pool.pop(i)
                m += 1
                kinds.append(k)
                break
    if m == len(short) == len(long_):
        if kinds.count("spelling") == 1 and "initial" not in kinds:
            how = "one word differs by spelling"
        elif kinds.count("initial") and "spelling" not in kinds:
            how = "same words, some given as initials"
        else:
            how = "same words, several differ by spelling or initials"
        return NameMatch("exact", 1.0 if short == long_ else 0.95, m, "word order/initials/typos ignored", how)
    if m == len(short) and len(short) >= 2:
        return NameMatch("subset", 0.9, m, "shorter name fully contained in longer (e.g. missing middle name)",
                         "all words of the shorter name are in the longer name")
    if m >= 1:
        only_initial = all(k == "initial" for k in kinds)
        return NameMatch("partial", round(2 * m / (len(ta) + len(tb)), 2), m, "some name parts match",
                         "only an initial matches" if only_initial else "some words match")
    return NameMatch("none", 0.0, 0, "", "no match")


# ------------------------------------------------------------- addresses
PIN_RE = re.compile(r"(?<!\d)([1-9]\d{2}\s?\d{3})(?!\d)")
ABBREV = {"rd": "road", "st": "street", "nr": "near", "opp": "opposite", "apt": "apartment", "flr": "floor",
          "bldg": "building", "cmplx": "complex", "soc": "society", "dist": "district", "ste": "suite",
          "blk": "block", "ext": "extension", "col": "colony", "mkt": "market"}
GENERIC = {"road", "street", "lane", "near", "opposite", "behind", "floor", "building", "apartment", "flat",
           "house", "plot", "no", "door", "society", "complex", "india", "district", "tehsil", "taluka", "post",
           "office", "ward", "main", "cross", "the", "and", "of", "at", "po", "ps", "dist", "tal", "block",
           "suite", "extension", "opp", "nr", "behind", "ground", "first", "second", "third", "wing"}


MIN_LOCALITY_WORDS = 2


def extract_pins(text: str | None) -> list[str]:
    return [re.sub(r"\s", "", p) for p in PIN_RE.findall(text or "")]


def address_tokens(text: str | None) -> list[str]:
    s = unicodedata.normalize("NFKC", text or "").casefold()
    s = PIN_RE.sub(" ", s)
    toks = [ABBREV.get(t, t) for t in re.split(r"[^\w]+", s) if t]
    out, seen = [], set()
    for t in toks:
        if len(t) < 2 or any(c.isdigit() for c in t) or t in GENERIC or t in seen:
            continue
        seen.add(t)
        out.append(t)
    return out


@dataclass
class AddressMatch:
    outcome: str  # pass | fail | needs_review
    coverage: float
    pin_status: str  # equal | differ | unknown
    detail: str
    how: str = ""    # category for dashboards, never contains address text


def _address_how(m: "AddressMatch") -> str:
    d = m.detail
    if d.startswith("non-Latin"):
        return "non-Latin script"
    if d.startswith("no comparable"):
        return "no comparable locality words"
    if d.startswith("too little"):
        return "too little address text to compare"
    if m.pin_status == "differ":
        return "PIN differs, locality words match (possible typo)" if m.outcome == "needs_review" else "PIN differs, locality differs"
    if m.pin_status == "equal":
        return "PIN same, locality matches" if m.outcome == "pass" else "PIN same, little locality overlap"
    return {"pass": "PIN missing on one side, locality matches", "fail": "PIN missing on one side, locality differs"}.get(
        m.outcome, "PIN missing on one side, partial locality overlap")


def compare_addresses(a: str | None, b: str | None, min_cov: float = 0.5) -> AddressMatch:
    m = _compare_addresses(a, b, min_cov)
    m.how = _address_how(m)
    return m


def _compare_addresses(a: str | None, b: str | None, min_cov: float = 0.5) -> AddressMatch:
    if script_of(a or "") in ("non_latin", "mixed") or script_of(b or "") in ("non_latin", "mixed"):
        return AddressMatch("needs_review", 0.0, "unknown", "non-Latin script in address")
    pa, pb = extract_pins(a), extract_pins(b)
    ta, tb = address_tokens(a), address_tokens(b)
    if not ta or not tb:
        return AddressMatch("needs_review", 0.0, "unknown", "no comparable locality/city words")
    small, big = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if (len(small) < 2 or max(len(t) for t in small) < 3) and not (extract_pins(a) and extract_pins(b)):
        return AddressMatch("needs_review", 0.0, "unknown", "too little address text to compare (masked or country-only?)")
    hit = sum(1 for t in small if any(t == u or (len(t) >= 4 and len(u) >= 4 and fuzz.ratio(t, u) >= 85) for u in big))
    cov = round(hit / len(small), 2)
    if pa and pb:
        pin = "equal" if set(pa) & set(pb) else "differ"
    else:
        pin = "unknown"
    if pin == "differ":
        if cov >= 0.8:
            return AddressMatch("needs_review", cov, pin, f"PIN differs ({pa} vs {pb}) but locality words match: possible typo")
        return AddressMatch("fail", cov, pin, f"PIN differs ({pa} vs {pb}); locality overlap {cov:.0%}")
    if pin == "equal":
        if cov >= min_cov:
            return AddressMatch("pass", cov, pin, f"PIN equal; locality/city overlap {cov:.0%}")
        # Same PIN but a low overlap share (a long bill address vs a short registered one): accept when at
        # least MIN_LOCALITY_WORDS shared words are locality/area words, not just city or state words.
        shared = [t for t in small if any(t == u or (len(t) >= 4 and len(u) >= 4 and fuzz.ratio(t, u) >= 85) for u in big)]
        locality = [t for t in shared if t not in PLACES]
        if len(locality) >= MIN_LOCALITY_WORDS:
            return AddressMatch("pass", cov, pin, f"PIN equal; {len(locality)} locality/area words match (city and state words not counted)")
        return AddressMatch("needs_review", cov, pin, f"PIN equal but locality/city overlap only {cov:.0%}")
    if cov >= 0.75:
        return AddressMatch("pass", cov, pin, f"PIN missing on one side; locality/city overlap {cov:.0%}")
    if cov < 0.25:
        return AddressMatch("fail", cov, pin, f"PIN missing on one side; locality/city overlap only {cov:.0%}")
    return AddressMatch("needs_review", cov, pin, f"PIN missing on one side; overlap {cov:.0%}")


# ----------------------------------------------------------------- dates
@dataclass
class DateParse:
    raw: str | None
    candidates: list[date] = field(default_factory=list)  # preferred interpretation first
    ambiguous: bool = False
    error: str | None = None
    note: str | None = None  # how an ambiguous reading was settled, if it was

    @property
    def ok(self):
        return bool(self.candidates)


_NUM = re.compile(r"^(\d{1,4})[/\-.](\d{1,2})[/\-.](\d{1,4})$")


def parse_date(text: str | None, dayfirst: bool = True) -> DateParse:
    if text is None or not str(text).strip():
        return DateParse(text, error="empty")
    s = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", str(text).strip(), flags=re.I)
    s = re.sub(r"\s+", " ", s)
    m = _NUM.match(s)
    try:
        if m:
            a, b, c = m.groups()
            if len(a) == 4:  # ISO-like yyyy-mm-dd
                return DateParse(text, [date(int(a), int(b), int(c))])
            y = int(c) + (2000 if len(c) == 2 else 0)
            x, z = int(a), int(b)
            cands = []
            if x > 12 and z <= 12:
                cands = [date(y, z, x)]
            elif z > 12 and x <= 12:
                cands = [date(y, x, z)]
            elif x <= 12 and z <= 12:
                d_first, m_first = date(y, z, x), date(y, x, z)
                cands = [d_first, m_first] if dayfirst else [m_first, d_first]
                if x == z:
                    return DateParse(text, [d_first])
                return DateParse(text, cands, ambiguous=True)
            else:
                return DateParse(text, error="invalid day/month")
            return DateParse(text, cands)
        dt = dtparser.parse(s, dayfirst=dayfirst, default=datetime(1900, 1, 1))
        if dt.year == 1900:
            return DateParse(text, error="no year in date")
        return DateParse(text, [dt.date()])
    except (ValueError, OverflowError) as e:
        return DateParse(text, error=f"unparseable: {e}")


_RANGE_SPLIT = re.compile(r"\s+(?:to|till|until|through|thru)\s+|\s+[-–—]\s+|\s*–\s*|\s*—\s*", re.I)


def parse_date_range(text: str | None, dayfirst: bool = True) -> tuple[DateParse, DateParse]:
    if not text:
        e = DateParse(text, error="empty")
        return e, e
    parts = [p for p in _RANGE_SPLIT.split(text.strip()) if p.strip()]
    if len(parts) == 2:
        return parse_date(parts[0], dayfirst), parse_date(parts[1], dayfirst)
    found = re.findall(r"\d{1,2}[-/ ][A-Za-z]{3,9}[-/ ,]*\d{2,4}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}", text)
    if len(found) >= 2:
        return parse_date(found[0], dayfirst), parse_date(found[-1], dayfirst)
    e = DateParse(text, error="not a date range")
    return e, e


MAX_PERIOD_DAYS = 100      # longest plausible billing period (bi-monthly gas / water bills)
BILL_AFTER_PERIOD_DAYS = (-7, 75)  # a bill is issued shortly after its period ends


def resolve_bill_date(bill_text: str | None, period_text: str | None, dayfirst: bool = True,
                      review_date: date | None = None) -> DateParse:
    """parse_date() for a bill date, settling a day/month ambiguity (e.g. 07/10/2026) from the rest of the document.
    1. billing period on the same bill: keep the readings under which the period is a plausible span (start before end,
       <= MAX_PERIOD_DAYS) and the bill is issued shortly after it ends (the same convention is used for both dates);
    2. a bill cannot be dated after the review date: drop readings in the future when another reading is not.
    If the evidence still leaves several readings, the ambiguity is kept (the caller sends it to review)."""
    dp = parse_date(bill_text, dayfirst)
    if not dp.ok or len(dp.candidates) < 2:
        return dp
    cands, note = list(dp.candidates), None
    if period_text:
        ps, pe = parse_date_range(period_text, dayfirst)
        if ps.ok and pe.ok:
            keep = []
            for bi, b in enumerate(cands):
                for pi in range(max(len(ps.candidates), len(pe.candidates))):
                    if len(ps.candidates) > 1 and len(pe.candidates) > 1 and bi != pi:
                        continue  # same day/month convention across the document
                    s = ps.candidates[min(pi, len(ps.candidates) - 1)]
                    e = pe.candidates[min(pi, len(pe.candidates) - 1)]
                    if 0 < (e - s).days <= MAX_PERIOD_DAYS and BILL_AFTER_PERIOD_DAYS[0] <= (b - e).days <= BILL_AFTER_PERIOD_DAYS[1]:
                        keep.append(b)
                        break
            if keep and len(keep) < len(cands):
                cands, note = keep, "day/month order settled by the billing period on the same bill"
    if len(cands) > 1 and review_date is not None:
        past = [c for c in cands if c <= review_date]
        if past and len(past) < len(cands):
            cands, note = past, "day/month order settled: the other reading is after the review date"
    if len(cands) == 1:
        return DateParse(bill_text, cands, ambiguous=False, note=note)
    return dp


# ------------------------------------------------------------ amounts
CURRENCY_SYMBOLS = {"$": "USD", "us$": "USD", "usd": "USD", "₹": "INR", "rs": "INR", "rs.": "INR", "inr": "INR",
                    "€": "EUR", "eur": "EUR", "£": "GBP", "gbp": "GBP", "aud": "AUD", "cad": "CAD",
                    "sgd": "SGD", "aed": "AED"}


def parse_amount(text: str | None) -> tuple[float | None, str | None]:
    if not text:
        return None, None
    s = str(text)
    cur = None
    m = re.search(r"(US\$|\$|₹|€|£|Rs\.?|[A-Za-z]{3})", s)
    if m:
        cur = CURRENCY_SYMBOLS.get(m.group(1).lower())
    n = re.search(r"\d[\d,]*(?:\.\d+)?", s)
    if not n:
        return None, cur
    return float(n.group(0).replace(",", "")), cur


def normalize_currency(text: str | None) -> str | None:
    if not text:
        return None
    t = text.strip().lower()
    return CURRENCY_SYMBOLS.get(t) or (t.upper() if re.fullmatch(r"[a-z]{3}", t) else None)
