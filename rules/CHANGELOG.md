# Change log (Reducto-led tests)

Ops decisions for the Reducto-led contract and invoice tests. The rule-based pipeline is unchanged.

## 2026-12-21/22 (Reducto-led invoice test; the rule-based pipeline is unchanged)

Same approach as the Reducto-led contract test: one Reducto call per invoice reads it and makes every rule's judgement
(`src/ob_pipeline/reducto_led_invoice.py`, prompt `schemas/invoice_reducto_led.v3.json`). Rules are the workbook's
INV-01 to INV-11 with its required flags, as clarified by ops below. Decided by: user (Jatin), 21-22 Dec 2026.

- **INV-02 (exporter address):** a city, state or PIN code of the exporter on the invoice is enough.
- **INV-04 (buyer address):** the buyer's block must name a city, state or country that shows with certainty the buyer is outside India (this also covers "buyer outside India").
- **INV-10 (exporter address matches Skydo):** any one of PIN, city or state matching is enough. Reducto reads the exporter's PIN, city and state from the exporter's own block only (never bank or payment details), plus the state its city is in (e.g. Chennai -> Tamil Nadu); code compares them with `exporter.communication_address`. A Skydo address of only 'India' is not compared.
- **INV-08 (date):** from the 1st of the month three months before the upload (case creation) date, e.g. an invoice uploaded in December is accepted from 1 September; not dated after the upload date.
- **INV-DOC (the document is an invoice):** accepted are invoices incl. platform invoices (Toptal, Deel, Upwork, Rise), invoices marked Paid, self-billing invoices, platform notices of payment, and FIRCs. Transaction reports, payment screenshots, proformas and quotes are not.
- **FIRC:** always acceptable; only the exporter (beneficiary) name (INV-09) and the file type are checked on it.
- **Toptal and Deel:** exempt from the exporter-address rules (they never print it), and the platform counts as the overseas buyer. The exporter name must still match. From 22 Dec they are also exempt from INV-11, because the platform writes its own generic line items (ops cleared 272697).
- **INV-11 (service fits the declared business):** judged broadly (tasks that are part of the declared work count); a generic label such as 'Professional fees' or a month name is held for a person.
- **INV-FILE:** Word and other editable files are held; PDFs and images accepted (as CON-FILE).
- **INV-07 (signed):** not required, as in the workbook.

**Result (final prompt v3, one run, 100 invoices: 50 good, 50 bad):** 23 of 50 good approved, 47 of 50 bad caught (the
password-protected file counts as caught). The 3 bad invoices approved (217067, 287413 a FIRC, 288073) were confirmed by
ops to meet the rules. Of the 27 good invoices held, ops confirmed 25 are correctly held under these rules; 174679
(self-billing) and 230173 (name) were held by Reducto misreads that passed in the previous run.

**After the 22 Dec changes** (two safety nets and the Toptal/Deel INV-11 exemption, re-checked on the saved Reducto
answers, no new run): 25 of 50 good approved, 46 of 50 bad caught; ops confirmed the 4 bad invoices that pass meet the rules.

## 2026-12-21 (Reducto-led contract test only; the rule-based pipeline is unchanged)

### CON-FILE (new, required): the file must be a PDF or an image
- **How:** `src/ob_pipeline/reducto_led.py`: `CON-FILE` checks the file extension; `.pdf` and images (`.jpg`, `.jpeg`, `.png`, `.tif`, `.tiff`, `.heic`, `.webp`) pass, anything else (e.g. `.docx`) fails and holds the contract. No Reducto call involved.
- **Why:** Ops decision: Word and other editable files are not accepted; images are not held for being images.
- **Evidence:** 62498 (a `.docx`, rejected by the analysts) was approved before; now held. No other contract changes.
- **Decided by:** user (Jatin).

### Prompt v3 wording (no new rule)
- Governing law or courts of India never place the buyer (CON-03/CON-24); the one-word short first name example in CON-25 fixed ('Ramesh' for 'Rameshwaran').

### Test-set label corrections
- 292073 and 250179 counted as good: ops confirmed the analysts accepted these uploads (an earlier rejected upload's status had carried over).
- 293023, 293211, 292412 and 293218 stay labelled bad but ops confirmed they meet the rules; no rule added (293218 is a preliminary job offer abroad).

