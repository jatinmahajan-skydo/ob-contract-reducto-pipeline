# Supporting schema change history

Scoring: per file x field against hand-verified ground truth (data/supporting_eval/ground_truth.json, local only).
Outcomes: correct / wrong / missing / hallucinated (value where the document has none). Score = correct / all scored cells
(19 files; non-matching documents are scored too: every field except `document_type_as_shown` must be null).
Cap: max 2 improvements per document type. Reducto is not fully deterministic, so a version re-run can move by a cell or two.

## UDYAM_CERTIFICATE (9 files; 1 is a photograph) -- final v3
- v1: 0.9744 (114 ok, 2 wrong, 1 hallucinated). Failures: enterprise_name took the 'Name of Unit(s)' entry on a Hindi certificate; QR reported absent on a certificate whose QR is in the footer of page 2; QR 'no' invented for a non-document photo.
- v2 (improvement 1): enterprise_name tied to the 'Name of Enterprise' label (and Hindi label), not the unit table; QR: check every page/footer; mismatch gate; enum + aadhaar_card, photograph_of_person, iata_registration. Score 0.9915 (1 hallucinated: owner_name = a unit-table entry on a certificate that has no owner field).
- v3 (improvement 2): owner_name only from an owner label, null if none; type_of_organisation must not be Micro/Small/Medium or major activity; IEC enum text broadened. Score 1.0 (117/117).

## SHOP_ESTABLISHMENT (5 files; 4 mis-typed: Udyam, DGFT IEC print, Aadhaar photo; 1 Maharashtra intimation receipt) -- final v3
- v1: 0.70 (42 ok, 2 wrong, 1 missing, 15 hallucinated). Failures: fields copied from non-S&E documents; issuing_authority = signing official; validity_statement = fee/penalty boilerplate; intimation receipt typed 'other' and its application ID not returned.
- v2 (improvement 1): mismatch gate; S&E enum text includes intimation receipts; registration_number may be the application ID; issuing_authority = body not official; validity_statement excludes fee/penalty notes. Score 0.8667 (7 hallucinated on a second Udyam certificate in the S&E slot; IEC print typed 'other').
- v3 (improvement 2): explicit sibling-document gate (Udyam/IEC/GST/ID -> null except document_type_as_shown); IEC enum text covers IEC application prints. Score 1.0 (60/60).

## TRADE_LICENSE (3 files: 1 West Bengal certificate of enlistment, 1 IATA portal screenshot, 1 electricity bill) -- final v2
- v1: 0.8611 (5 hallucinated, all on the electricity bill). Both genuine documents were already 1.0. IATA page typed 'other' (accepted for v1 scoring).
- v2 (improvement 1): mismatch gate with the IATA registration page as an accepted variant; enum iata_registration; licence_number covers the IATA code and excludes QR verification numbers. Score 1.0 (36/36).

## CERTIFICATE_OF_PRACTICE (2 files, BOTH mis-typed: an invoice and a GST certificate) -- final v2
- v1: 0.6154 (10 hallucinated: name/number/address/dates copied from the GST certificate; photo_present invented).
- v2 (improvement 1): mismatch gate; photo_present null unless the document is a CoP. Score 1.0 (26/26).
- UNVERIFIED: there is no genuine CoP in the test set, so extraction of CoP fields from a real certificate was never tested.
