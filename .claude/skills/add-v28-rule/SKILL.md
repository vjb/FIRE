---
name: add-v28-rule
description: Add a deterministic clinical diagnosis rule to FIRE's 3-stage reviewer backed by the official 2026 CMS-HCC V28 CNA tables, M.E.A.T. evidence checks, and offline regression tests.
---

# Add a Diagnosis Rule From the Official CMS-HCC V28 Tables

Work from the repository root. Never invent HCC numbers or weights, and never hand-edit `src/data/cms_v28.json`.

## 1. Confirm the ICD-10-CM code in the official 2026 V28 `CNA` table

`LESSONS.md` #1: CMS V28 renumbered and reweighted V24 categories (e.g., `E11.9` and `E11.40` both carry `0.166` in V28 `CNA`, and `F32.9` / `F33.0` map to no payment HCC). Before writing a rule, verify the target ICD-10-CM code against `src/data/cms_v28.json`:

```sh
python scripts/build_cms_v28_tables.py --verify
python -c "from src.hcc_engine import lookup_icd10_hccs, get_hcc_info; hccs = lookup_icd10_hccs('I50.22'); print(hccs, [get_hcc_info(h) for h in hccs])"
```

If `lookup_icd10_hccs` returns `[]`, the code is not a 2026 V28 payment HCC and must not be added as a gap rule.

## 2. Add a `ClinicalConceptRule` in `src/reviewer.py`

Append a `ClinicalConceptRule` entry to `CONCEPT_RULES` in `src/reviewer.py`:
- `icd10`: formatted ICD-10-CM code confirmed in Step 1 (e.g. `"I50.22"`).
- `description`: official diagnosis title.
- `phrases`: specific clinical note phrases (lowercase) that identify the condition unambiguously.
- `med_keywords` and `lab_keywords`: therapies, specialist referrals, or diagnostic measurements that satisfy active M.E.A.T. (Monitor, Evaluate, Assess, Treat) support beyond a bare problem-list mention.

## 3. Respect Stage 2 & Stage 3 safety boundaries (`LESSONS.md` #2, #4)

- **Deterministic eligibility only:** Stage 2 (`src/reviewer.py`) requires V28 membership, affirmative (non-negated, non-resolved/historical) note spans, and active M.E.A.T. evidence. Stage 3 (`ReviewerModel`) is strictly veto-only — an AI `APPROVE` must never override a failed Stage 2 check.
- **Hierarchy-adjusted RAF delta:** always compute deltas via `compute_marginal_raf_delta(existing_codes, candidate_code)` (`src/hcc_engine.py`), which applies `V28_HCC_Hierarchies` before and after adding the code (never `new_weight - current_raf`).
- **No dollar forecasts or silent sample fallbacks:** report V28 `CNA` RAF weights only.

## 4. Prove with a failing-first offline test

1. Add tests in `tests/test_reviewer.py` using `_make_chart(...)` and `review_patient_chart(...)` (inspecting `suspected_icd10`, `suspected_hccs`, and `raf_delta` on `eligible_candidates` / `refused_candidates`) covering:
   - affirmative note span + M.E.A.T. support -> `ELIGIBLE` with the exact V28 `CNA` marginal RAF delta;
   - negated, historical, or problem-list-only mention -> `REFUSED`;
   - baseline chart already carrying a higher-ranked V28 parent HCC -> `0.0` marginal delta.
2. Run offline verification (zero network calls):
   ```sh
   python scripts/build_cms_v28_tables.py --verify
   python -m src.cli --sample-fixtures
   pytest -m "not live" -v
   ```
