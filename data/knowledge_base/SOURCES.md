# Knowledge base: source list

Everything in this folder was **written for this project and is synthetic**. It is not copied from any clinical
guideline, formulary or insurer, and must not be used for real care. It loosely follows the structure of
public-domain material (five-level emergency triage scales, generic drug-interaction classes, standard adult
dosing ceilings) so that the agents have realistic text to retrieve and cite.

| File | Collection | Used by | Sections | Basis (structure only) |
|---|---|---|---|---|
| `triage_protocol.md` | triage | Triage Agent | 5 | five-level triage scale (immediate to non-urgent), red-flag list, department routing |
| `hospital_faq.md` | faq | Concierge Agent | 11 | visiting hours, parking, reports, pharmacy, payments (fictional CityCare hospital) |
| `insurance_policy.md` | faq | Concierge, Billing and Insurance agents | 3 | generic cashless / reimbursement claim process |
| `tariff_and_claim_rules.md` | billing | Billing and Insurance Agent | 8 | fictional tariff, package and claim pre-check rules (CLM-xxx) |
| `drug_interactions.md` | pharmacy | Pharmacy Safety Agent | 7 | interaction classes (anticoagulant + NSAID or macrolide, etc.), rule ids INT-001 to INT-007 |
| `allergy_cross_reactivity.md` | pharmacy | Pharmacy Safety Agent | 4 | penicillin, sulfonamide, NSAID and cephalosporin cross-reactivity, rule ids ALG-001 to ALG-004 |
| `dosage_reference.md` | pharmacy | Pharmacy Safety Agent | 1 | adult maximum daily dose per drug in the synthetic formulary (DOSE-001) |
| `lab_reference_guidance.md` | lab | Lab Results Agent | 11 | plain-language, non-diagnostic explanation of each synthetic lab test |
| `operations_playbook.md` | operations | Operations Agent | 4 | occupancy, waiting-time, turnaround and stock thresholds (OPS-001 to OPS-004) |

## How it is indexed

- **Local:** `agents/rag` builds a BM25 index per collection when an agent starts; each `## ` section is one
  chunk, and its id (`<file>#<section>`) is the citation the agents return in `sources`.
- **Azure:** `python -m agents.rag.ingest_azure` uploads the same chunks to Azure AI Search (index
  `kb-smarthospital` by default, with a `collection` filter field and vectors from the Azure OpenAI embedding deployment).

## Related synthetic data

`data/generate_synthetic.py` (seed 20261217) produces `data/seed/*.json`: 9 departments, 18 doctors,
40 patients, 20 drugs, 10 lab tests, 5 wards and 11 demo user accounts. Names are random combinations
of common first and last names; phone numbers use the fictional `+91-90000-xxxxx` range; no real person is
represented.
