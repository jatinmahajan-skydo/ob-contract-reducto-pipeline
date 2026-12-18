"""Metabase pieces, no network: SQL guard, rate limiter (fake clock), proprietor selection, batching + cache."""
from datetime import date

import pytest

from ob_pipeline.context import CaseContext
from ob_pipeline.extract import Extraction
from ob_pipeline.mb_client import MetabaseClient, RateLimiter, SqlGuardError, assert_single_select
from ob_pipeline.rules_engine import evaluate_rule, load_rules
from ob_pipeline.skydo_data import MetabaseSource, SkydoRecord, build_record, pick_proprietor


# ----------------------------------------------------------------- SQL guard
@pytest.mark.parametrize("sql", ["SELECT 1", "select * from exporter where id in (1,2);", "SELECT 'update' AS w",
                                 "-- c\nSELECT e.id FROM exporter e", "SELECT created_at, preferred_calling_number FROM x"])
def test_guard_accepts_select(sql):
    assert_single_select(sql)


@pytest.mark.parametrize("sql", ["DELETE FROM exporter", "SELECT 1; DROP TABLE exporter", "UPDATE exporter SET a=1",
                                 "WITH x AS (SELECT 1) DELETE FROM y", "SELECT * INTO t FROM exporter", "", "INSERT INTO a VALUES (1)",
                                 "SELECT 1 /* x */; SELECT 2"])
def test_guard_rejects_other(sql):
    with pytest.raises(SqlGuardError):
        assert_single_select(sql)


# ------------------------------------------------------------- rate limiter
class Clock:
    def __init__(self):
        self.t = 0.0
        self.slept = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def test_limiter_burst_then_per_minute_refill():
    c = Clock()
    rl = RateLimiter(burst=3, per_min=6, per_day=100, max_concurrent=2, clock=c.now, sleep=c.sleep)
    for _ in range(3):
        rl.acquire(); rl.release()
    assert c.slept == []                       # burst is free
    rl.acquire(); rl.release()
    assert c.slept and abs(sum(c.slept) - 10.0) < 1e-6  # 6/min = one token per 10s


def test_limiter_daily_cap(tmp_path):
    c = Clock()
    rl = RateLimiter(burst=10, per_min=600, per_day=2, clock=c.now, sleep=c.sleep, usage_file=tmp_path / "u.json")
    rl.acquire(); rl.release(); rl.acquire(); rl.release()
    with pytest.raises(RuntimeError, match="daily"):
        rl.acquire()
    # persisted: a new limiter the same day still sees the spend
    rl2 = RateLimiter(burst=10, per_min=600, per_day=2, clock=c.now, sleep=c.sleep, usage_file=tmp_path / "u.json")
    with pytest.raises(RuntimeError):
        rl2.acquire()
    # next day resets
    rl3 = RateLimiter(burst=10, per_min=600, per_day=2, clock=c.now, sleep=c.sleep, usage_file=tmp_path / "u.json",
                      today=lambda: date(2099, 1, 1))
    rl3.acquire(); rl3.release()


def test_limiter_max_concurrent():
    c = Clock()
    rl = RateLimiter(burst=10, per_min=600, per_day=100, max_concurrent=2, clock=c.now, sleep=c.sleep)
    rl.acquire(); rl.acquire()
    assert rl.sem.acquire(blocking=False) is False  # third would block
    rl.release(); rl.release()


# --------------------------------------------------------- proprietor choice
U = lambda **k: {"exporter_id": 1, "is_deleted": False, "is_ubo": False, **k}


def test_pick_single_ubo():
    u, note = pick_proprietor([U(full_name="A"), U(full_name="B", is_ubo=True)])
    assert u["full_name"] == "B" and note is None


def test_pick_ignores_deleted():
    u, _ = pick_proprietor([U(full_name="A", is_ubo=True, is_deleted=True), U(full_name="B")])
    assert u["full_name"] == "B"  # no UBO left -> the only remaining row


def test_pick_multiple_ubos_uses_primary_pan():
    users = [U(full_name="A", is_ubo=True, pan_number="AAAPA1111A"), U(full_name="B", is_ubo=True, pan_number="BBBPB2222B")]
    ubos = [{"pan": "bbbpb2222b", "is_primary": True}, {"pan": "AAAPA1111A", "is_primary": False}]
    assert pick_proprietor(users, ubos)[0]["full_name"] == "B"


def test_pick_multiple_ubos_tiebreak_created_at_then_id():
    users = [U(id=9, full_name="Late", is_ubo=True, created_at="2026-02-01T00:00:00"),
             U(id=5, full_name="Early", is_ubo=True, created_at="2025-01-01T00:00:00"),
             U(id=4, full_name="NoDate", is_ubo=True, created_at=None)]
    assert pick_proprietor(users, [])[0]["full_name"] == "Early"
    same = [U(id=8, full_name="B", is_ubo=True, created_at="2025-01-01"), U(id=3, full_name="A", is_ubo=True, created_at="2025-01-01")]
    assert pick_proprietor(same)[0]["full_name"] == "A"          # equal created_at -> lowest id
    # primary PAN match still wins over created_at
    users = [U(id=1, full_name="First", is_ubo=True, created_at="2024-01-01", pan_number="AAAPA1111A"),
             U(id=2, full_name="Primary", is_ubo=True, created_at="2025-01-01", pan_number="BBBPB2222B")]
    assert pick_proprietor(users, [{"pan": "BBBPB2222B", "is_primary": True}])[0]["full_name"] == "Primary"


def test_pick_unresolved_cases():
    assert pick_proprietor([U(full_name="A"), U(full_name="B")])[0] is None
    assert pick_proprietor([])[0] is None


def test_build_record_names_phone_fallbacks():
    ex = {"exporter_id": 7, "business_legal_name": "  ", "correspondent_name": "Corr Name", "communication_address": "x"}
    users = [U(full_name="Arun Joshi", registered_name=None, phone_number="111", preferred_calling_number="222",
               email_address="a@b.c", is_ubo=True)]
    r = build_record(ex, users)
    assert r.business_legal_name == "Corr Name"            # correspondent_name fallback
    assert r.proprietor_name == "Arun Joshi" and r.proprietor_registered_name is None
    assert r.phone == "222" and r.email == "a@b.c"
    users[0]["registered_name"] = "ARUN VINOD JOSHI"
    assert build_record(ex, users).proprietor_name == "ARUN VINOD JOSHI"
    assert build_record(None, users) is None


# ---------------------------------------------------- client + batching + cache
class Resp:
    def __init__(self, code, rows=None, cols=None, headers=None):
        self.status_code, self.headers = code, headers or {}
        self._b = {"data": {"cols": [{"name": c} for c in (cols or [])], "rows": rows or []}}

    def json(self):
        return self._b


def make_client(handler, **kw):
    c = Clock()
    rl = RateLimiter(burst=100, per_min=6000, per_day=1000, clock=c.now, sleep=c.sleep)
    cl = MetabaseClient(url="http://mb", api_key="k", db_id=6, limiter=rl, post=handler, sleep=c.sleep, **kw)
    cl.clock = c
    return cl


def test_client_backoff_on_429_and_5xx():
    seq = [Resp(429, headers={"Retry-After": "7"}), Resp(503), Resp(202, [[1]], ["ok"])]
    cl = make_client(lambda payload: seq.pop(0))
    assert cl.check() is True
    assert cl.clock.slept[0] == 7 and cl.clock.slept[1] == 2  # Retry-After honoured, then exponential


def test_client_rejects_non_select_before_any_call():
    cl = make_client(lambda p: pytest.fail("must not call"))
    with pytest.raises(SqlGuardError):
        cl.query("DELETE FROM exporter")


def test_client_gives_up_after_retries():
    cl = make_client(lambda p: Resp(500), max_attempts=3)
    with pytest.raises(RuntimeError, match="failed after retries"):
        cl.query("SELECT 1")


def test_source_batches_and_caches(tmp_path):
    seen = []

    def handler(payload):
        sql = payload["native"]["query"]
        seen.append(sql)
        if "FROM exporter e" in sql:
            return Resp(202, [[1, "ONE", None, "x"], [2, "TWO", None, "y"]], ["exporter_id", "business_legal_name", "correspondent_name", "communication_address"])
        if "FROM exporter_user" in sql:
            return Resp(202, [[1, "Pat One", "PAT ONE", True]], ["exporter_id", "full_name", "registered_name", "is_ubo"])
        return Resp(202, [], ["exporter_id", "pan", "is_primary"])

    src = MetabaseSource(client=make_client(handler), cache_dir=tmp_path)
    out = src.get_many(["1.0", "2", "3"])
    assert len(seen) == 4                      # 3 ids -> ONE query per table, not one per exporter
    assert all("IN (1, 2, 3)" in q for q in seen)
    assert out["1"].proprietor_name == "PAT ONE" and out["2"].proprietor_name is None and out["3"] is None
    src.get_many(["1", "2", "3"])              # rerun: zero extra calls (incl. the not-found id)
    assert src.get("1").business_legal_name == "ONE" and len(seen) == 4


# ------------------------------------------------------------------ UB-13
def _ub13(holder, **sk):
    rec = SkydoRecord("1", business_legal_name="ARUN TRADERS", **sk)
    ctx = CaseContext("1", "UTILITY_BILL", Extraction({"account_holder_name": holder}), skydo=rec, review_date=date(2026, 12, 11))
    spec = next(r for r in load_rules("UTILITY_BILL")["rules"] if r["id"] == "UB-13")
    return evaluate_rule(spec, ctx)


def test_ub13_matches_registered_or_full_name_or_business():
    kw = dict(proprietor_registered_name="ARUN VINOD JOSHI", proprietor_full_name="Arun Joshi", proprietor_name="ARUN VINOD JOSHI")
    assert _ub13("Mr Arun Vinod Joshi", **kw)["outcome"] == "pass"
    assert _ub13("Arun Traders", **kw)["outcome"] == "pass"
    assert _ub13("Arun Joshi", proprietor_full_name="Arun Joshi")["outcome"] == "pass"


def test_ub13_mismatch_fail_family_review_unresolved_review():
    kw = dict(proprietor_registered_name="ARUN VINOD JOSHI", proprietor_name="ARUN VINOD JOSHI")
    r = _ub13("Ramesh Patel", **kw)
    assert r["outcome"] == "fail" and r["on_fail"] == "MANUAL_CHECK"
    assert _ub13("Mrs Sunita Joshi", **kw)["outcome"] == "needs_review"
    assert _ub13("Ramesh Patel", proprietor_note="several UBO rows")["outcome"] == "needs_review"  # no proprietor resolved
