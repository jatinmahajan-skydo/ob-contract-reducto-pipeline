# OB contract and invoice verification: Reducto-led pipeline

Checks an exporter's contract (and, since 22 Dec 2026, invoice) with an overseas buyer for Skydo onboarding. Reducto reads the whole contract **and** makes every rule's judgement in one call; code only fills in the exporter's Skydo data before the call and turns the answers into check results after it.

```
contract file ─► ingest (fingerprint) ─► build prompt (v3 template + Skydo data) ─► Reducto extract (reads + judges)
                                                                                         │ answers + reasons
                                       verdict: approve / send to a person ◄─ 28 checks ◄┘
                                       (PDF digital-signature object read from the file: e-signature check only)
```

## Setup

Requires [uv](https://docs.astral.sh/uv/).

```
uv sync
cp .env.example .env        # fill in REDUCTO_API_KEY and the read-only METABASE_* values
uv run pytest               # offline; no Reducto or Metabase calls
```

Nothing customer-related is in this repo: no contracts, no test set, no Reducto output, no `.env`. Put contracts in `docs/contract/<exporter_id>_*.pdf` (gitignored).

## Run

One contract:

```
uv run python scripts/check_contract.py --file docs/contract/100001_contract.pdf --exporter 100001 --review-date 2026-12-18
```

Prints the verdict and each check with its result and Reducto's reason (`--json` for everything, including Reducto's raw answers).

Backtest on a labelled test set (contracts in `docs/contract/`):

```
uv run python scripts/run_reducto_led.py --xlsx data/test_set.xlsx --run r1
uv run python scripts/run_reducto_led.py --xlsx data/test_set.xlsx --run r2   # second run: run-to-run stability
```

Reducto results are cached by file and prompt (`data/cache/<sha256>/CONTRACT_RL_<run>.<hash>.*.json`), so repeating a run costs nothing; a new `--run` name calls Reducto again.

## The prompt

`schemas/contract_reducto_led.json` (prompt v3): a system prompt and a JSON schema. Reading fields copy values as written; judgement fields answer `yes` / `no` / `unclear` with a one-line reason. Before each call, `src/ob_pipeline/reducto_led.py` fills four placeholders from Skydo:

| Placeholder | Filled with |
|---|---|
| `{{KNOWN_NAMES}}` | the exporter's business and proprietor names on record |
| `{{SKYDO_ADDRESS}}` | the exporter's communication address on record |
| `{{BUSINESS_DESCRIPTION}}` | the declared business activity |
| `{{REVIEW_DATE}}` | the date the contract is checked as of |

To use the prompt directly in Reducto, replace the placeholders and paste `instructions.system_prompt` and `instructions.schema`.

## Checks and decision

A required check that fails or is unclear sends the contract to a person. Optional checks only show as warnings. Approve only when every required check passed or did not apply.

**Required**

| Check | Passes when |
|---|---|
| CON-01 Exporter named | the Indian party providing the services is named (not just "the Contractor" / "the Trader") |
| CON-02 Buyer named | the overseas client is named |
| CON-03 Buyer address or place | the buyer's address is written, or a place is tied to the buyer (see CON-24) |
| CON-04 Contract date | an effective/start date, else the date made, else a date next to a signature |
| CON-06 Scope of work | the services are described (not IP or other boilerplate, not only a reference to a separate schedule) |
| CON-18 Different signatories | both printed names present, different, and the signatures don't look alike |
| CON-SIG Both parties signed | a signature in both the exporter's and the buyer's block |
| CON-19 E-signature proof | only if the contract says it was e-signed or shows platform marks: a PDF digital signature, an e-sign certificate / audit trail, or each signer's name with signing time and email or IP |
| CON-20 No DRAFT / SAMPLE | no such marking |
| CON-24 Buyer outside India | a place outside India tied to the buyer by its address, registration, governing law or courts, where its team or clients are, or a data-protection law it follows. Never from email/web domains, currencies, IP or statute clauses, or places that are part of the work |
| CON-FILE PDF or image | the file is a PDF or an image; a Word or other editable file is held (checked from the file name, no Reducto call) |
| CON-25 Exporter matches Skydo | the exporter name or the exporter's signatory / "Represented by" name matches a name on record (word order, missing middle name or initial, small spelling differences, shortened first name, trade name with a matching signatory all count) |

**Optional (warning only)**: term or end date (CON-05), payment currency, amount, frequency, terms and invoice frequency (CON-07–11), exporter signature block (CON-13), buyer signature block complete (CON-14), exporter address present (CON-15), scope is specific (CON-17), every page signed (CON-21), PDF not created just before upload (CON-22, needs upload time), contract in force on the review date (CON-23), exporter address matches Skydo (CON-26), work fits declared business (CON-27), buyer in a company registry (CON-28, not built).

## Results so far (prompt v3, 100 labelled contracts, 21 Dec 2026)

Labels as corrected by ops on 21 Dec (two contracts moved from bad to good): 52 good, 48 bad.

- 41 of 52 good contracts were approved automatically; the other 11 each miss something a required check asks for.
- 44 of 48 bad contracts were caught. Ops checked the 4 that pass and confirmed they meet the rules (they were rejected for reasons no rule covers, e.g. "not a real contract").
- Two runs gave the same answer on every check.

Known open points: a contract that only says "services as defined in Schedule 1" (schedule not attached) is sometimes accepted as a scope; whether a one-word signatory name (e.g. 'Ramesh' for 'Rameshwaran') counts as a match varies between prompt versions.

## Invoices (prompt v3, 21-22 Dec 2026)

The same approach for invoices: one Reducto call per invoice reads it and judges every rule
(`src/ob_pipeline/reducto_led_invoice.py`, prompt `schemas/invoice_reducto_led.json`). Two checks are computed in code
from what Reducto reads: the invoice date window (INV-08) and the lookup of the exporter's PIN, city and state in the
Skydo address (INV-10).

| Check | What | Required |
|---|---|---|
| INV-01 | Exporter name on the invoice | yes |
| INV-02 | Exporter address: a city, state or PIN is enough | yes |
| INV-03 | Overseas buyer name | yes |
| INV-04 | Buyer place (city, state or country) showing the buyer is outside India | yes |
| INV-05 | Invoice date on the invoice | yes |
| INV-06 | Description of the services or goods | yes |
| INV-07 | Signed or stamped | no |
| INV-08 | Dated from the 1st of the month 3 months before upload, not after upload | yes |
| INV-09 | Exporter name matches Skydo (issuer, signatory or payee account name) | yes |
| INV-10 | Exporter PIN, city or state (any one) matches the Skydo address | yes |
| INV-11 | Services fit the declared business activity | yes |
| INV-DOC | Document is an invoice (incl. platform invoices, paid and self-billing invoices, platform notices of payment, FIRCs) | yes |
| INV-FILE | PDF or image, not a Word or other editable file | yes |

Ops decisions (21-22 Dec): a FIRC is always accepted (only the beneficiary name and file type are checked); Toptal and
Deel documents are exempt from the exporter-address rules and the services check (INV-11), and the platform counts as
the buyer; transaction reports,
payment screenshots, proformas and quotes are not invoices; a generic service label ('Professional fees', a month) is
held for a person. See `rules/CHANGELOG.md`.

Results on 100 labelled invoices (50 good, 50 bad), one run:

- 25 of 50 good invoices approved automatically. Ops confirmed all 25 held are correctly held under the rules
  (mostly no exporter or buyer address, a vague service line, or a date outside the window).
- Two safety nets in code (22 Dec): an exporter name with the same words as a name on record in any order matches
  (INV-09), and an invoice Reducto calls self-billing is accepted (INV-DOC). They cover two Reducto misreads.
- 46 of 50 bad invoices caught. Ops confirmed the 4 that pass meet the rules (a FIRC, two complete invoices and a
  Toptal notice of payment).

## Results and dashboards

Aggregate results, the onboarding rule tiers (mandatory, manual review, ignored) and links to both dashboards are in
[`results/`](results/README.md).

## Code

| Path | What |
|---|---|
| `src/ob_pipeline/reducto_led.py` | fills the prompt, calls Reducto, maps answers to checks, decides |
| `src/ob_pipeline/extract.py` | Reducto calls and caching |
| `src/ob_pipeline/skydo_data.py`, `mb_client.py` | Skydo data from Metabase (read-only, rate limited) |
| `src/ob_pipeline/resolvers.py` | PDF file properties (digital-signature object, creation date) |
| `scripts/check_contract.py`, `scripts/run_reducto_led.py` | run one contract / backtest |
| `schemas/contract_reducto_led.json` | the contract prompt (v3) |
| `src/ob_pipeline/reducto_led_invoice.py`, `schemas/invoice_reducto_led.json` | the invoice pipeline and prompt (v3) |
| `rules/CHANGELOG.md` | ops decisions for the Reducto-led tests |

The package also holds the earlier rule-based pipeline (`rules_engine.py`, `comparators.py`, `rules/*.yaml`, `python -m ob_pipeline run …`), kept for comparison. Its rules are generated from internal workbooks that are not in this repo.
