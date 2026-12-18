"""Mapper tests use SYNTHETIC values only (no customer data)."""
import json

import pytest

from ob_pipeline import config, extract, supporting as S, supporting_eval as SE
from ob_pipeline.context import SupportingStore


def test_udyam_maps_owner_and_enterprise_no_expiry():
    v = {"document_type_as_shown": "udyam_registration_certificate", "owner_name": " A B Test ", "enterprise_name": "Test Co",
         "official_address": "1 Road, Town", "pin_code": "123456", "udyam_registration_number": "UDYAM-XX-00-0000000"}
    m = S.map_extraction("UDYAM_CERTIFICATE", v)
    assert m == {"holder_name": "A B Test", "business_name": "Test Co", "address": "1 Road, Town", "pin_code": "123456", "valid_until": None}


def test_udyam_without_owner_gives_null_holder():
    m = S.map_extraction("UDYAM_CERTIFICATE", {"enterprise_name": "Test Co", "owner_name": None})
    assert m["holder_name"] is None and m["business_name"] == "Test Co"


def test_shop_est_and_trade_licence_fields():
    se = S.map_extraction("SHOP_ESTABLISHMENT", {"owner_name": "O", "establishment_name": "E", "establishment_address": "Addr",
                                                  "pin_code": None, "valid_until": "31/03/2027"})
    assert se == {"holder_name": "O", "business_name": "E", "address": "Addr", "pin_code": None, "valid_until": "31/03/2027",
                  "issuing_state": None, "validity_statement": None}  # state + statement feed UB-10's no-expiry lookup
    tl = S.map_extraction("TRADE_LICENSE", {"holder_name": "H", "business_name": "B", "business_address": "Addr", "pin_code": "560001",
                                            "valid_until": "08-Oct-2026"})
    assert tl["address"] == "Addr" and tl["valid_until"] == "08-Oct-2026" and tl["holder_name"] == "H"


def test_cop_has_no_business_name_and_blank_strings_become_null():
    m = S.map_extraction("CERTIFICATE_OF_PRACTICE", {"holder_name": "CA X", "address": "  ", "valid_until": ""})
    assert m["business_name"] is None and m["address"] is None and m["valid_until"] is None and m["holder_name"] == "CA X"


def test_unknown_type_raises():
    with pytest.raises(ValueError):
        S.map_extraction("GUMASTA_REGISTRATION", {})


@pytest.mark.parametrize("dt,shown,ok", [
    ("UDYAM_CERTIFICATE", "udyam_registration_certificate", True),
    ("UDYAM_CERTIFICATE", "photograph_of_person", False),
    ("SHOP_ESTABLISHMENT", "iec_certificate", False),
    ("SHOP_ESTABLISHMENT", "shop_and_establishment_certificate", True),
    ("TRADE_LICENSE", "iata_registration", True),
    ("TRADE_LICENSE", "utility_bill", False),
    ("CERTIFICATE_OF_PRACTICE", "invoice", False),
    ("CERTIFICATE_OF_PRACTICE", None, False),
])
def test_check_type(dt, shown, ok):
    assert S.check_type(dt, {"document_type_as_shown": shown})[0] is ok


def test_write_skips_mistyped_and_engine_reads_file(tmp_path):
    good = {"document_type_as_shown": "trade_licence", "holder_name": "H", "business_name": "B", "business_address": "Addr 560001",
            "pin_code": "560001", "valid_until": "08-Oct-2026"}
    p = S.write_supporting("42.0", "TRADE_LICENSE", good, tmp_path, {"file": "x"})
    assert p == tmp_path / "42" / "TRADE_LICENSE.json"
    assert S.write_supporting("42", "SHOP_ESTABLISHMENT", {"document_type_as_shown": "iec_certificate", "owner_name": "x"}, tmp_path) is None
    assert not (tmp_path / "42" / "SHOP_ESTABLISHMENT.json").exists()
    d = SupportingStore(root=tmp_path).get("42", "TRADE_LICENSE")
    assert d["holder_name"] == "H" and d["valid_until"] == "08-Oct-2026" and d["_meta"] == {"file": "x"}


def test_parse_name():
    from pathlib import Path
    assert S.parse_name(Path("123_supporting_TRADE_LICENSE.pdf")) == ("123", "TRADE_LICENSE")
    assert S.parse_name(Path("123_supporting_GUMASTA_REGISTRATION.pdf")) is None
    assert S.parse_name(Path("123_utility.pdf")) is None


def test_schema_versions_and_frozen_paths():
    assert extract.schema_file("CONTRACT_AGREEMENT") == config.DOC_TYPES["CONTRACT_AGREEMENT"]["schema"]
    assert extract.schema_file("UTILITY_BILL", "v9") == config.DOC_TYPES["UTILITY_BILL"]["schema"]  # version ignored for frozen types
    assert extract.schema_file("TRADE_LICENSE", "v1").name == "trade_license.v1.json"
    assert extract.schema_file("TRADE_LICENSE").name == "trade_license.json"
    with pytest.raises(ValueError):
        extract.schema_file("GUMASTA_REGISTRATION")


def test_schema_version_changes_settings_hash_so_cache_reruns():
    s = {"citations": {"enabled": True}}
    h1 = extract.schema_hash(extract.load_schema("UDYAM_CERTIFICATE", "v1"), s)
    h3 = extract.schema_hash(extract.load_schema("UDYAM_CERTIFICATE", "v3"), s)
    assert h1 != h3


@pytest.mark.parametrize("dt", config.SUPPORTING_EXTRACT_TYPES)
def test_final_schemas_follow_style(dt):
    sch = extract.load_schema(dt)["schema"]
    props = sch["properties"]
    assert "document_type_as_shown" in props and set(sch["required"]) == set(props)
    for k, p in props.items():
        t = p["type"]
        assert "null" in t, k
        assert p.get("description")
    assert None in props["document_type_as_shown"]["enum"]
    assert 10 <= len(props) <= 18


def test_scoring_outcomes():
    assert SE.outcome("owner_name", None, None) == "correct"
    assert SE.outcome("owner_name", "X", None) == "hallucinated"
    assert SE.outcome("owner_name", None, "X") == "missing"
    assert SE.outcome("owner_name", "SHRI A B C", "A B C") == "correct"
    assert SE.outcome("pin_code", "560002", "560001") == "wrong"
    assert SE.outcome("issuing_authority", "P NAME", {"contains_any": ["labour"]}) == "wrong"
    assert SE.outcome("issuing_state", None, {"contains_any": ["x"], "or_null": True}) == "correct"
    assert SE.outcome("document_type_as_shown", "other", "iata_registration", ["other"]) == "correct"
    assert SE.outcome("nic_codes", [{"nic_code": "62020"}], ["62020"]) == "correct"
    assert SE.outcome("nic_codes", [{"nic_code": "62020"}], ["62020", "73100"]) == "wrong"
