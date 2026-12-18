"""Stage 6: aggregate rule results into a case verdict."""
from __future__ import annotations

# Higher number wins when several actions fire.
ACTION_TO_VERDICT = {"HARD_FAIL": "REJECT", "ESCALATE": "ESCALATE_COMPLIANCE", "SEEK_FRESH_DOCUMENT": "SEEK_FRESH_DOCUMENT",
                     "SEEK_CLARIFICATION": "SEEK_CLARIFICATION", "MANUAL_CHECK": "MANUAL_REVIEW"}
RANK = {"REJECT": 5, "ESCALATE_COMPLIANCE": 4, "SEEK_FRESH_DOCUMENT": 3, "SEEK_CLARIFICATION": 2, "MANUAL_REVIEW": 1, "PASS": 0}
VERDICTS = list(RANK)


def aggregate(results: list[dict]) -> dict:
    mand_fail = [r for r in results if r["mandatory"] and r["outcome"] == "fail"]
    mand_review = [r for r in results if r["mandatory"] and r["outcome"] == "needs_review"]
    warnings = [r for r in results if not r["mandatory"] and r["outcome"] in ("fail", "needs_review")]
    unevaluated = [r for r in results if r["mandatory"] and r["outcome"] == "not_evaluable"
                   and not r["reason"].startswith("not applicable")]
    verdict = "PASS"
    for r in mand_fail:
        v = ACTION_TO_VERDICT[r["on_fail"]]
        if RANK[v] > RANK[verdict]:
            verdict = v
    if (mand_review or unevaluated) and RANK["MANUAL_REVIEW"] > RANK[verdict]:
        # Decision 8 (2026-12-15): a mandatory check that could not run is never silently skipped.
        verdict = "MANUAL_REVIEW"
    drivers = [r for r in mand_fail if ACTION_TO_VERDICT[r["on_fail"]] == verdict] if mand_fail and verdict != "MANUAL_REVIEW" else mand_fail + mand_review
    if verdict == "MANUAL_REVIEW":
        drivers = mand_fail + mand_review + unevaluated
    msgs, seen = [], set()
    for r in drivers:
        m = r.get("customer_message")
        if m and m not in seen:
            seen.add(m)
            msgs.append(m)
    counts = {o: sum(1 for r in results if r["outcome"] == o) for o in ("pass", "fail", "needs_review", "not_evaluable")}
    return {
        "verdict": verdict,
        "driving_rules": [r["rule_id"] for r in drivers],
        "mandatory_failures": [r["rule_id"] for r in mand_fail],
        "mandatory_needs_review": [r["rule_id"] for r in mand_review],
        "warnings_non_mandatory": [r["rule_id"] for r in warnings],
        "mandatory_not_evaluated": [r["rule_id"] for r in unevaluated],
        "counts": counts,
        "suggested_customer_reason": " ".join(msgs) if msgs else None,
        "note": ("MANUAL_REVIEW because mandatory rules could not be evaluated: " + ", ".join(r["rule_id"] for r in unevaluated)
                 if unevaluated and not mand_fail and not mand_review else None),
    }
