# Results

Aggregate results of the Reducto-led tests and the onboarding rule tiers agreed with ops (22 Dec 2026). No customer
documents, exporter IDs or per-document results are kept here.

## Dashboards

- **Reducto-led test, contracts and invoices** (everything: impact, results, rule by rule, check by check, the prompts):
  https://claude.ai/artifact/3kQMJCixxQ89QT5HWRrNSB
- **Onboarding document rules** (contracts, invoices and platform screenshots: which rules reject, which go to manual
  review, which are ignored): https://claude.ai/artifact/G9WAWAzrm8bLB1dmyC1Afn

Both dashboards are private to their owner until shared on claude.ai.

## `reducto_led/`

| File | What it holds |
| --- | --- |
| `contract_summary.csv` | Good contracts approved and bad contracts caught, prompt v3, both runs |
| `contract_rules.csv` | Per contract rule: good and bad contracts it held and fired on |
| `invoice_summary.csv` | Good invoices approved and bad invoices caught, final prompt v3 |
| `invoice_rules.csv` | Per invoice rule: good and bad invoices it held and fired on |
| `impact.csv` | Of the documents the analysts approved and rejected, how many the system approves or sends to a person |
| `impact_rules.csv` | Agreement with the rules as decided with ops |

## `onboarding_rules/`

| File | What it holds |
| --- | --- |
| `tiers.csv` | Per document type and analyst decision: approved automatically, manual review, rejected |
| `rules.csv` | Every rule with its tier (mandatory, manual review, ignored); for mandatory rules, good and bad test documents rejected |
| `decisions.csv` | Decisions agreed with ops |
| `notes.csv` | Notes shown beside each document type's results |

Platform screenshot figures come from a coworker's test and are recorded as given.
