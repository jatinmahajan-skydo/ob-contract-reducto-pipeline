"""Build out/supporting_schema_results.json (masked: no names, PAN/phone/email/registration numbers, addresses or full PINs).
Inputs (local, gitignored): data/supporting_eval/{ground_truth,extractions_vN,ub_before,ub_after}.json, eval_before.json, data/supporting/mistyped.json."""
import json, re
from pathlib import Path
from ob_pipeline import config, supporting_eval as SE

R = config.ROOT; EV = R / "data" / "supporting_eval"
IMPROVEMENTS = {
 "UDYAM_CERTIFICATE": {
  "v2": "v1 failures: enterprise_name took the 'Name of Unit(s)' entry on a Hindi certificate; QR missed on page 2 of a 2-page print; QR 'no' invented on a non-document photo. Changed: enterprise_name tied to the 'Name of Enterprise' label (incl. Hindi label) and not the unit table; QR instruction says check every page and footer; mismatch gate in system prompt (non-Udyam docs -> only document_type_as_shown); enum gained aadhaar_card, photograph_of_person, iata_registration.",
  "v3": "v2 failure: owner_name returned a unit-table entry on a certificate that has no owner field. Changed: owner_name only from an owner label (Hindi too), null when the certificate has none; type_of_organisation must not be Micro/Small/Medium or major activity; IEC enum text broadened."},
 "SHOP_ESTABLISHMENT": {
  "v2": "v1 failures: fields filled from non-S&E documents (Udyam, DGFT IEC print, Aadhaar photo); issuing_authority returned the signing official; validity_statement returned fee/penalty boilerplate; Maharashtra intimation receipt classed 'other' and its application ID missed. Changed: mismatch gate; S&E enum text includes intimation receipts; registration_number may be the application ID when only that is shown; issuing_authority = body not official; validity_statement excludes fee/penalty notes.",
  "v3": "v2 failures: a second Udyam certificate in the S&E slot was still extracted into S&E fields; DGFT IEC print typed 'other'. Changed: explicit sibling-document gate (Udyam/IEC/GST/ID -> null except document_type_as_shown); IEC enum text covers IEC application prints."},
 "TRADE_LICENSE": {
  "v2": "v1: all genuine documents already correct; failures were fields extracted from a non-licence (electricity bill) and the IATA portal page typed 'other'. Changed: mismatch gate (IATA registration page explicitly accepted), enum iata_registration, licence_number covers IATA code and excludes QR verification numbers."},
 "CERTIFICATE_OF_PRACTICE": {
  "v2": "v1: both files are not CoPs (invoice, GST certificate) and v1 copied name/address/dates from the GST certificate and invented photo_present. Changed: mismatch gate; photo_present null unless the document is a CoP. NOTE: no genuine CoP is in the test set, so CoP field extraction is unverified."}}
FINAL = {"UDYAM_CERTIFICATE": "v3", "SHOP_ESTABLISHMENT": "v3", "TRADE_LICENSE": "v2", "CERTIFICATE_OF_PRACTICE": "v2"}

def initials(s):
    return ".".join(w[0].upper() for w in re.findall(r"\w+", s or "") if not re.fullmatch(r"(mr|mrs|ms|shri|smt|dr|ca|cs)", w, re.I)) if s else None
def mask_reason(s):
    return re.sub(r"'[^']*'|\[[^\]]*\]", "<..>", str(s or ""))[:160]

gt = SE.load_gt()
ex = {v: json.loads((EV / f"extractions_{v}.json").read_text()) for v in ("v1", "v2", "v3")}
mist = {(m["declared_type"], m["file"]): m for m in json.loads((config.SUPPORTING_DIR / "mistyped.json").read_text())}
out = {"generated_for": "dashboard", "masking": "no names/PAN/phone/email/registration numbers; PIN prefix (3 digits) only; city omitted; exporter ids are internal ids",
       "cap": "max 2 improvements per document type (v1 -> v2 -> v3)", "doc_types": {}}
for dt in gt:
    vers = {}
    prev = None
    for v in ("v1", "v2", "v3"):
        p = config.supporting_schema_path(dt, v)
        if not p.exists():
            continue
        r = SE.score(dt, ex[v], gt)
        n_fields = len(json.loads(p.read_text())["instructions"]["schema"]["properties"])
        vers[v] = {"schema_path": str(p.relative_to(R)), "n_fields": n_fields, "score": r["score"], "tally": r["tally"],
                   "rule_field_score": r["rule_field_score"], "genuine_docs_score": r["genuine_docs_score"],
                   "improvement": IMPROVEMENTS[dt].get(v), "score_before": prev, "kept": prev is None or r["score"] >= prev,
                   "files": {f: {"actual_type": d["actual_type"], "extracted_type": d["extracted_type"], "fields": d["outcomes"]} for f, d in r["files"].items()}}
        prev = r["score"]
    fin = FINAL[dt]
    vals = ex[fin]
    present = {}
    for f in gt[dt]:
        v = (vals.get(f) or {}).get("values") or {}
        pin = v.get("pin_code")
        o = {k: bool(x) for k, x in v.items() if k not in ("document_type_as_shown",)}
        holder = v.get("owner_name") or v.get("holder_name")
        present[f] = {"presence": o, "holder_initials": initials(holder), "pin_prefix": (str(pin)[:3] + "***") if pin else None,
                      "valid_until_present": bool(v.get("valid_until"))}
    out["doc_types"][dt] = {"n_files": len(gt[dt]), "versions": vers, "final_version": fin, "final_schema_path": f"schemas/supporting/{dt.lower()}.json",
        "final_score": vers[fin]["score"], "satisfactory": vers[fin]["tally"]["wrong"] + vers[fin]["tally"]["missing"] + vers[fin]["tally"]["hallucinated"] == 0,
        "mistyped_files": [{"file": f, "declared": m["declared_type"], "shown": m["shown_type"]} for (d, f), m in mist.items() if d == dt],
        "final_extraction_summary": present}
    if dt == "CERTIFICATE_OF_PRACTICE":
        out["doc_types"][dt]["caveat"] = "No genuine certificate of practice in the test set: only document-type detection and null-discipline are verified."
def ub(tag):
    return json.loads((EV / f"ub_{tag}.json").read_text())
before = json.loads(Path("/private/tmp/claude-502/s/810556404080/scratchpad/eval_before.json").read_text()) if False else None
out["utility_bill_rerun"] = {"rules": ["UB-09", "UB-10", "UB-11", "UB-16", "UB-17"], "per_exporter": [
    {"exporter_id": o["exporter_id"], "label": o["group"], "verdict_after": o["verdict"],
     "rules": {k: {"outcome": o["rules"][k]["outcome"], "reason": mask_reason(o["rules"][k].get("reason"))} for k in ("UB-09", "UB-10", "UB-11", "UB-16", "UB-17") if k in o["rules"]}}
    for o in ub("after")]}
bf = json.loads((EV / "eval_before.json").read_text())
vb = {r["exporter_id"]: r for r in bf["records"]}
for e in out["utility_bill_rerun"]["per_exporter"]:
    e["verdict_before"] = vb[e["exporter_id"]]["verdict"]
def cm(verdicts):
    c = {"Incorrect": {"flagged": 0, "pass": 0}, "Correct": {"flagged": 0, "pass": 0}}
    for lab, v in verdicts: c[lab]["pass" if v == "PASS" else "flagged"] += 1
    return c
out["utility_bill_rerun"]["confusion_before"] = cm([(e["label"], e["verdict_before"]) for e in out["utility_bill_rerun"]["per_exporter"]])
out["utility_bill_rerun"]["confusion_after"] = cm([(e["label"], e["verdict_after"]) for e in out["utility_bill_rerun"]["per_exporter"]])
(R / "out").mkdir(exist_ok=True)
(R / "out" / "supporting_schema_results.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
for dt, d in out["doc_types"].items():
    print(dt, {v: x["score"] for v, x in d["versions"].items()}, "final", d["final_version"], "satisfactory", d["satisfactory"])
print(out["utility_bill_rerun"]["confusion_before"], out["utility_bill_rerun"]["confusion_after"])
