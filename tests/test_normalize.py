from datetime import date

from ob_pipeline import normalize as N


def test_name_titles_suffixes_order_initials():
    assert N.compare_names("Mr. Rajesh KUMAR", "kumar rajesh").kind == "exact"
    assert N.compare_names("R. Kumar", "Rajesh Kumar").kind == "exact"
    assert N.compare_names("ABC Traders Pvt. Ltd.", "ABC Traders Private Limited").kind == "exact"
    assert N.compare_names("Shri Ramesh Patel", "RAMESH  PATEL").kind == "exact"


def test_name_subset_partial_none():
    assert N.compare_names("Priya Kulkarni", "PRIYA MAHESH KULKARNI").kind == "subset"
    assert N.compare_names("Sunita Joshi", "Arun Vinod Joshi").kind == "partial"
    assert N.compare_names("Ramesh Patel", "Arun Joshi").kind == "none"
    assert N.compare_names("BHUPESH", "BHUPESH KUMAR").kind == "partial"  # single token is not enough


def test_name_typo_tolerated():
    assert N.compare_names("Rajesh Sharma", "Rajesh Sharmaa").kind == "exact"


def test_non_latin_needs_review():
    assert N.normalize_name("रमेश कुमार").needs_review
    assert N.compare_names("रमेश कुमार", "Takkar Ma Rana").kind == "needs_review"
    assert N.script_of("Arun") == "latin"


def test_relationship_marker():
    n = N.normalize_name("Mahesh Mehta S/O Arun Joshi")
    assert n.tokens == ["mahesh", "mehta"] and "arun" in n.relation.casefold()


def test_dates_formats():
    assert N.parse_date("16-Oct-2026").candidates == [date(2026, 10, 16)]
    assert N.parse_date("November 23rd, 2026").candidates == [date(2026, 11, 23)]
    assert N.parse_date("07 Nov,2026").candidates == [date(2026, 11, 7)]
    assert N.parse_date("13/09/2026").candidates == [date(2026, 9, 13)] and not N.parse_date("13/09/2026").ambiguous


def test_dates_day_first_and_ambiguous():
    d = N.parse_date("01/09/2026", dayfirst=True)
    assert d.ambiguous and d.candidates[0] == date(2026, 9, 1) and date(2026, 1, 9) in d.candidates
    assert N.parse_date("01/09/2026", dayfirst=False).candidates[0] == date(2026, 1, 9)
    assert not N.parse_date("05/05/2026").ambiguous


def test_dates_bad():
    assert not N.parse_date("sometime in June").ok
    assert not N.parse_date("").ok


def test_date_range():
    s, e = N.parse_date_range("16-SEP-2026 to 15-OCT-2026")
    assert s.candidates == [date(2026, 9, 16)] and e.candidates == [date(2026, 10, 15)]
    s, e = N.parse_date_range("01/09/2026 - 30/09/2026")
    assert e.candidates == [date(2026, 9, 30)]


def test_pin_and_address():
    assert N.extract_pins("Ahmedabad 380 009, India") == ["380009"]
    assert N.extract_pins("flat 123456789") == []
    a = "12, Example Society, Navrangpura, Ahmedabad, Gujarat 380009"
    assert N.compare_addresses(a, "12 Example Soc. Navrangpura Ahmedabad 380009").outcome == "pass"
    assert N.compare_addresses(a, "Other Heights, Vastrapur, Surat 395007").outcome == "fail"
    assert N.compare_addresses(a, "Navrangpura Ahmedabad Gujarat").outcome == "pass"  # PIN missing, words agree
    assert N.compare_addresses("In*ia", a).outcome == "needs_review"


def test_amounts():
    assert N.parse_amount("USD 1,050") == (1050.0, "USD")
    assert N.parse_amount("$670") == (670.0, "USD")
    assert N.parse_amount("50,000 INR") == (50000.0, "INR")
    assert N.parse_amount("₹ 2,500.50") == (2500.5, "INR")
    assert N.normalize_currency("$") == "USD" and N.normalize_currency("inr") == "INR"
