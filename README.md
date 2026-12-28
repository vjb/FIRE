# FIRE

FIRE audits FHIR R4 patient charts against official CMS-HCC V28 risk-adjustment tables and deterministic clinical evidence checks to surface uncoded diagnoses and refuse unsupported ones.

**Research prototype for Medicare Advantage coding-completeness auditing — not for clinical use, medical advice, or billing submission.**

## Try it

Run the offline CLI against three synthetic sample FHIR R4 patient fixtures (no API keys or network calls required; runs in under 1 second after install):

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate  |  macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
python -m src.cli --sample-fixtures
```

You will see three patient chart audits scored with the 2026 CMS-HCC V28 Community NonDual Aged (`CNA`) model:

1. **Tamara Williams** (`E11.9` coded, active V28 HCC 38 at `0.166`): `E11.40` (diabetic peripheral neuropathy, HCC 37 at `0.166`) passes active exam and medication checks, HCC 37 trumps HCC 38, and the marginal RAF delta is `+0.000`.
2. **Maria Gonzalez** (`E11.9` coded, baseline `0.166`): uncoded `N18.4` (Stage 4 chronic kidney disease, HCC 327 at `0.514`) is backed by an `eGFR 22 mL/min/1.73m2` observation and treatment plan, yielding `+0.514` marginal RAF delta (`0.166` to `0.680`).
3. **Richard Chen** (`J44.9` coded, baseline `0.319`): `I50.32` (ruled out in assessment) and `E66.01` (problem-list-only mention without active management) are both marked `REFUSED` with `+0.000` delta.

To run the FastAPI REST and MCP SSE server locally on `127.0.0.1:8000`:

```bash
python scripts/seed_db.py
python -m src.server
```

## How it works

```mermaid
flowchart LR
    A["FHIR R4 Record"] --> B["Evidence Extractor"]
    B --> C["Deterministic CMS V28 & MEAT Gate"]
    C --> D["Veto-Only Reviewer"]
    D --> E["Audit Report with Refusals & RAF Delta"]
```

1. **Evidence Extractor (`src/reviewer.py`)**: Parses active FHIR R4 `Condition` codes, base64 or plain-text `DocumentReference` clinical notes, `Encounter` reasons, `Observation` values, and active `MedicationRequest` entries with resource IDs and section-tagged sentence spans.
2. **Deterministic CMS V28 & MEAT Gate (`src/hcc_engine.py`, `src/reviewer.py`)**: Checks every candidate ICD-10-CM code against the 2026 CMS-HCC V28 crosswalk (7,982 `CNA` mappings across 115 payment HCCs), rejects negated or resolved phrases and bare problem-list mentions lacking active M.E.A.T. (Monitor, Evaluate, Assess, Treat) support, and computes exact post-hierarchy marginal RAF deltas. Failed candidates are marked `REFUSED` immediately.
3. **Veto-Only Reviewer (`ReviewerModel` protocol)**: Accepts an optional model adapter that can `REFUSE` an eligible candidate on clinical ambiguity, but can never override a failed deterministic check into an approval.
4. **Why CMS V28 matters**: Under CMS's earlier V24 model, upgrading uncomplicated type 2 diabetes (`E11.9`) to diabetic neuropathy (`E11.40`) increased disease weight. Under official CMS-HCC V28 (`CNA`), diabetes categories HCC 36, HCC 37, and HCC 38 all carry weight `0.166`, and HCC 37 trumps HCC 38 (`+0.000` delta), while mild or unspecified depression (`F32.9`, `F33.0`) no longer maps to a payment HCC at all. Genuine coding-completeness gaps under V28 come from clinically active, uncoded conditions such as Stage 4 CKD (`N18.4`, HCC 327, `+0.514`) or acute COPD exacerbation (`J44.1`, HCC 280, `+0.319`).
5. **Transport & Security (`src/server.py`, `src/security.py`)**: Exposes `POST /tools/audit_hcc_opportunities` and MCP tools (`audit_hcc_opportunities`, `audit_v28_cohort`) over `/mcp/sse`. Outbound FHIR requests enforce `https://`, an explicit `FIRE_ALLOWED_FHIR_HOSTS` allowlist (default `hapi.fhir.org`), private/loopback/metadata IP blocking, non-forwarding of caller bearer tokens to public FHIR sandboxes, MCP DNS-rebinding protection, and explicit 404 responses on unknown patient IDs.

## What's real and what's simulated

FHIR R4 resource parsing, the complete 2026 Midyear/Final CMS-HCC V28 `CNA` crosswalk, relative factors, and disease hierarchies extracted from `cms.gov` (`src/data/cms_v28.json`), the deterministic evidence and M.E.A.T. gate, the FastAPI endpoints, and the MCP SSE server are real and run locally. The three offline patient charts (`src/fixtures.py` and `scripts/seed_db.py`) are synthetic sample fixtures labelled `source: "sample_fixture"`, and the optional Stage 3 AI veto adapter defaults to `not_run` unless an adapter is injected.

## Tests

```bash
pytest -m "not live"
```

## Limits

- Not for clinical decision-making, medical advice, or healthcare billing submission.
- Does not implement SMART-on-FHIR OAuth token acquisition or EHR write-back; callers supply read-only FHIR R4 endpoints in `FIRE_ALLOWED_FHIR_HOSTS`.
- Deterministic note extraction matches a targeted chronic-condition lexicon and inline ICD-10-CM codes rather than acting as a certified clinical NLP coder.
- Reported RAF scores represent the CMS-HCC V28 `CNA` disease-hierarchy component; beneficiary age/sex demographic baselines, Medicaid status, and disease-interaction add-ons are stored in `src/data/cms_v28.json` but excluded from single-condition marginal deltas.
- Optional live HAPI FHIR R4 smoke tests (`pytest -m live`) depend on the public `hapi.fhir.org` sandbox.

## More

See [docs/PROOF.md](docs/PROOF.md) for source hashes and verification evidence, [LESSONS.md](LESSONS.md) for engineering lessons from building this project, and [AGENTS.md](AGENTS.md) for contributor rules.

## Credits and licence

CMS-HCC V28 mappings, hierarchies, and relative factors are public-domain data published by the Centers for Medicare & Medicaid Services (`cms.gov`). FHIR R4 resource validation uses `fhir.resources` and public sandbox testing targets HAPI FHIR (`hapi.fhir.org`). Released under the [MIT License](LICENSE).
