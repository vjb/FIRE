# Proof and Verification

Every factual claim in `README.md` maps below to its implementation, automated test, official CMS source digest, and raw command output.

## 1. Official CMS-HCC V28 Source & SHA-256 Digests

- **Publisher:** Centers for Medicare & Medicaid Services (CMS)
- **Landing page:** `https://www.cms.gov/medicare/payment/medicare-advantage-rates-statistics/risk-adjustment/2026-model-software/icd-10-mappings`
- **Official archive URL:** `https://www.cms.gov/files/zip/2026-midyear-final-model-software-python.zip`
- **Release & model year:** CY 2026 Midyear/Final Risk Adjustment Model Software (Python), CMS-HCC V28
- **Scored segment:** `CNA` (`COMMUNITY_NA` — Community, NonDual, Aged)
- **Outer ZIP SHA-256 (`2026-midyear-final-model-software-python.zip`):**
  `b47ed086d8a1cae0bf860526168ecffee07cb8d46766825a72fc21d57dbd47be`
- **Inner V28 package SHA-256 (`CMS_HCC_v28_2026_T_package_v3.zip`):**
  `e550cc734f960e01c4b67c6cd3e98e872424c6d847c9f909b1c8ad856851f9a3`
- **Inner CMS CSV SHA-256 digests (`software/CMS_HCC_v28/data/input/internal/`):**
  - `ICD10_CC_mappings_CMS_HCC_2026_v28.csv`: `93307f974301b2a5d406ec6b095246e08601b54e346a4ad5fa5d82db59e1522e`
  - `V28_CE_Relative_Factors.csv`: `ed8b9fe9de9d743372821657f657da059bc91d9d42cfe1e47954680737d03049`
  - `V28_HCC_Hierarchies.csv`: `e572d4de6317aee0374e618e1dd4f56cb4114a8295ee0102a48b77e2b04121a3`
  - `V28_Diagnosis_Categories.csv`: `fc5b1ccb905e7a0aab19f56b6f0079a8627a8b0b3aef98c1bbc6413ce272d36a`
  - `V28_Interactions.csv`: `9187340bdd7352bff0c3fb19839f7141e722bd084c76487cf9a0e51576820147`

Two verification modes are provided in `scripts/build_cms_v28_tables.py`:

- **Live download + SHA-256 verification (`python scripts/build_cms_v28_tables.py`)**: downloads `2026-midyear-final-model-software-python.zip` over HTTPS directly from `cms.gov`, verifies the outer ZIP SHA-256, inner V28 package SHA-256, and all five internal CSV SHA-256 digests against the pinned constants, and regenerates `src/data/cms_v28.json`.
- **Offline stored-table check (`python scripts/build_cms_v28_tables.py --verify`)**: checks the committed `src/data/cms_v28.json` file only (schema, recorded metadata digests, 115 payment HCCs, 7,982 `CNA` mappings, and V28 hierarchy invariants) so CI runs without network access to `cms.gov`.

## 2. Claim-to-Code Traceability

| Claim | Code evidence | Automated test | How to check |
|---|---|---|---|
| Loads 115 V28 payment HCCs, hierarchies, and 7,982 `CNA` ICD-10-CM mappings from official 2026 CMS tables | `scripts/build_cms_v28_tables.py:119-350`, `src/hcc_engine.py:37-208` | `tests/test_hcc_auditor.py:30-75` | `python scripts/build_cms_v28_tables.py` (live) or `--verify` (stored JSON) |
| Upgrading `E11.9` (HCC 38, `0.166`) to `E11.40` (HCC 37, `0.166`) trumps HCC 38 and yields `+0.000` marginal RAF delta | `src/hcc_engine.py:165-286` | `tests/test_hcc_auditor.py:79-90`, `146-155` | `pytest tests/test_hcc_auditor.py -k diabetes` |
| Uncoded Stage 4 CKD `N18.4` (HCC 327, `0.514`) with active lab/treatment evidence yields `+0.514` delta (`+0.387` if upgrading from Stage 3a `N18.31` HCC 329 `0.127`) | `src/hcc_engine.py:236-286`, `src/fixtures.py:189-263` | `tests/test_hcc_auditor.py:92-116`, `157-165` | `pytest tests/test_hcc_auditor.py -k ckd` |
| Deterministic Stage 2 gate refuses negated, historical-resolved, problem-list-only, non-V28 (`F32.9`), and unverified-quote candidates | `src/reviewer.py:582-835` | `tests/test_reviewer.py:82-157` | `pytest tests/test_reviewer.py -k Stage2` |
| Stage 3 `ReviewerModel` is strictly veto-only (`REFUSE` vetoes; `APPROVE` never overrides a failed Stage 2 check) | `src/reviewer.py:838-880` | `tests/test_reviewer.py:160-221` | `pytest tests/test_reviewer.py -k Stage3` |
| Unknown patient IDs return explicit 404 / error and never substitute `"tamara-williams-001"` | `src/server.py:141-152`, `358-393`, `415-472` | `tests/test_mcp_server.py:114-167` | `pytest tests/test_mcp_server.py -k UnknownPatient` |
| Outbound FHIR calls enforce `https://`, `FIRE_ALLOWED_FHIR_HOSTS`, private/metadata IP blocking, and never forward bearer tokens to `hapi.fhir.org` | `src/security.py:96-226`, `src/server.py:95-128`, `210-310` | `tests/test_mcp_server.py:170-268` | `pytest tests/test_mcp_server.py -k SSRF` |
| Wildcard CORS credentials are removed and MCP `TransportSecuritySettings` DNS-rebinding protection is enabled | `src/server.py:61-67`, `407-411` | `tests/test_mcp_server.py:102-111`, `287-302` | `pytest tests/test_mcp_server.py -k "cors or rebinding or forged"` |

## 3. Raw Saved Verification Outputs

### A. Live `cms.gov` Download & SHA-256 Hash Comparison (`python scripts/build_cms_v28_tables.py`)

Command: `python scripts/build_cms_v28_tables.py`
Date: `2026-12-28` | Code commit (`ci`): `8ee9457`

```text
Downloaded https://www.cms.gov/files/zip/2026-midyear-final-model-software-python.zip (332632 bytes)
Outer ZIP SHA-256 : b47ed086d8a1cae0bf860526168ecffee07cb8d46766825a72fc21d57dbd47be (expected b47ed086d8a1cae0bf860526168ecffee07cb8d46766825a72fc21d57dbd47be — MATCH)
Inner ZIP SHA-256 : e550cc734f960e01c4b67c6cd3e98e872424c6d847c9f909b1c8ad856851f9a3 (expected e550cc734f960e01c4b67c6cd3e98e872424c6d847c9f909b1c8ad856851f9a3 — MATCH)
Wrote cms_v28.json: 115 payment HCCs, 7982 CNA ICD-10 mappings (all 5 internal CSV SHA-256 digests matched)
```

### B. Offline Stored-Table Check (`python scripts/build_cms_v28_tables.py --verify`)

Command: `python scripts/build_cms_v28_tables.py --verify` (checks committed `src/data/cms_v28.json` only)
Date: `2026-12-28` | Code commit (`ci`): `8ee9457`

```text
Verified stored table cms_v28.json (offline check of committed JSON only): CMS-HCC V28 (2026 CNA), 115 payment HCCs, 7982 CNA ICD-10 mappings, recorded ZIP SHA-256=b47ed086d8a1cae0bf860526168ecffee07cb8d46766825a72fc21d57dbd47be
```

### C. Offline Sample Fixture Audit (`python -m src.cli --sample-fixtures`)

Command: `python -m src.cli --sample-fixtures` (synthetic `sample_fixture` data)
Date: `2026-12-28` | Code commit (`ci`): `8ee9457`

```text
==============================================================================
FIRE — CMS-HCC V28 Coding-Completeness Audit (Offline Sample Fixtures)
Notice: Research prototype for Medicare Advantage coding-completeness auditing — not for clinical use, medical advice, or billing submission.
Model : CMS-HCC V28 | Year: 2026 | Segment: CNA (Community, NonDual, Aged)
Source: https://www.cms.gov/files/zip/2026-midyear-final-model-software-python.zip
SHA256: b47ed086d8a1cae0bf860526168ecffee07cb8d46766825a72fc21d57dbd47be
Data  : Synthetic sample FHIR R4 fixtures (source=sample_fixture)
==============================================================================

Patient: Tamara Williams (id=tamara-williams-001, source=sample_fixture)
  Coded ICD-10 : E11.9, I10 -> Active V28 HCCs: [38]
  Baseline RAF : 0.166 | Projected RAF: 0.166 | Marginal Delta: +0.000
  [ELIGIBLE] E11.40 (HCC 37) delta=+0.000 — Type 2 diabetes mellitus with diabetic neuropathy, unspecified
             Hierarchy: HCC 37 trumps existing HCC 38 (marginal RAF delta +0.000)
             Evidence (DocumentReference/note-tamara-1): "2. Diabetic peripheral neuropathy — bilateral lower extremities, consistent with monofilament and vibration ex"

Patient: Maria Gonzalez (id=maria-gonzalez-002, source=sample_fixture)
  Coded ICD-10 : E11.9, I10 -> Active V28 HCCs: [38]
  Baseline RAF : 0.166 | Projected RAF: 0.680 | Marginal Delta: +0.514
  [ELIGIBLE] N18.4 (HCC 327) delta=+0.514 — Chronic kidney disease, stage 4 (severe)
             Hierarchy: No hierarchy conflict with existing active HCCs
             Evidence (DocumentReference/note-maria-1): "1. Stage 4 chronic kidney disease — eGFR 22 mL/min/1.73m2 with mild metabolic acidosis."

Patient: Richard Chen (id=richard-chen-003, source=sample_fixture)
  Coded ICD-10 : J44.9 -> Active V28 HCCs: [280]
  Baseline RAF : 0.319 | Projected RAF: 0.319 | Marginal Delta: +0.000
  [REFUSED ] I50.32 — Chronic diastolic (congestive) heart failure (reasons: negated_clinical_evidence)
  [REFUSED ] E66.01 — Morbid (severe) obesity due to excess calories (reasons: problem_list_only_without_active_meat)
```

### D. Offline Automated Test Suite (`pytest -m "not live"`)

Command: `.venv/Scripts/pytest.exe --no-header -W ignore::DeprecationWarning -v` (`pyproject.toml` sets `addopts = '-m "not live"'`)
Date: `2026-12-28` | Commit: `e77153d` (code at `ci` `8ee9457`)

```text
============================= test session starts =============================
collecting ... collected 69 items / 2 deselected / 67 selected

tests/test_fhir_integration.py::TestOfflineFHIRBundlePipeline::test_fetch_decodes_base64_note_and_runs_v28_reviewer PASSED [  1%]
tests/test_fhir_integration.py::TestOfflineFHIRBundlePipeline::test_fetch_returns_none_for_unknown_fhir_patient PASSED [  2%]
tests/test_fhir_integration.py::TestOfflineFHIRBundlePipeline::test_cohort_discovery_over_fhir_bundle_without_llm_patch PASSED [  4%]
tests/test_hcc_auditor.py::TestOfficialCMSV28DataIntegrity::test_cms_v28_json_passes_integrity_verification PASSED [  5%]
tests/test_hcc_auditor.py::TestOfficialCMSV28DataIntegrity::test_all_diabetes_v28_categories_carry_0_166_cna_weight PASSED [  7%]
tests/test_hcc_auditor.py::TestOfficialCMSV28DataIntegrity::test_dropped_v24_codes_do_not_map_to_v28_payment_hccs PASSED [  8%]
tests/test_hcc_auditor.py::TestOfficialCMSV28DataIntegrity::test_conditional_age_and_sex_edits_without_eval PASSED [ 10%]
tests/test_hcc_auditor.py::TestV28HierarchiesAndMarginalRAF::test_diabetes_specificity_upgrade_yields_exact_zero_raf_delta PASSED [ 11%]
tests/test_hcc_auditor.py::TestV28HierarchiesAndMarginalRAF::test_ckd_hierarchy_subtracts_replaced_stage_3_weight PASSED [ 13%]
tests/test_hcc_auditor.py::TestV28HierarchiesAndMarginalRAF::test_uncoded_ckd_stage_4_on_diabetic_patient_adds_full_0_514_weight PASSED [ 14%]
tests/test_hcc_auditor.py::TestV28HierarchiesAndMarginalRAF::test_lower_severity_candidate_trumped_by_existing_higher_hcc_yields_zero_delta PASSED [ 16%]
tests/test_hcc_auditor.py::TestV28HierarchiesAndMarginalRAF::test_multi_cc_icd10_and_cc223_heart_assist_recode PASSED [ 17%]
tests/test_hcc_auditor.py::TestAuditEngineAndDeliverablesNoRevenueForecasts::test_tamara_fixture_audit_yields_zero_raf_delta PASSED [ 19%]
tests/test_hcc_auditor.py::TestAuditEngineAndDeliverablesNoRevenueForecasts::test_maria_fixture_audit_yields_0_514_raf_delta PASSED [ 20%]
tests/test_hcc_auditor.py::TestAuditEngineAndDeliverablesNoRevenueForecasts::test_no_dollar_or_revenue_forecasts_in_audit_or_5ts_output PASSED [ 22%]
tests/test_hcc_auditor.py::TestAuditEngineAndDeliverablesNoRevenueForecasts::test_empty_patient_handled_cleanly PASSED [ 23%]
tests/test_mcp_server.py::TestHealthAndCORS::test_health_endpoint_returns_200 PASSED [ 25%]
tests/test_mcp_server.py::TestHealthAndCORS::test_cors_forbids_wildcard_and_disables_wildcard_credentials PASSED [ 26%]
tests/test_mcp_server.py::TestUnknownPatientNeverSwaps::test_rest_unknown_patient_returns_404 PASSED [ 28%]
tests/test_mcp_server.py::TestUnknownPatientNeverSwaps::test_former_hardcoded_uuid_alias_is_removed_and_returns_404 PASSED [ 29%]
tests/test_mcp_server.py::TestUnknownPatientNeverSwaps::test_mcp_single_patient_never_falls_back_to_tamara_on_404 PASSED [ 31%]
tests/test_mcp_server.py::TestUnknownPatientNeverSwaps::test_cohort_tool_labels_sample_fixtures_and_records_missing_ids PASSED [ 32%]
tests/test_mcp_server.py::TestSSRFAllowlistAndTokenNonForwarding::test_ssrf_validator_rejects_disallowed_urls[http://hapi.fhir.org/baseR4] PASSED [ 34%]
tests/test_mcp_server.py::TestSSRFAllowlistAndTokenNonForwarding::test_ssrf_validator_rejects_disallowed_urls[https://evil.example.com/fhir] PASSED [ 35%]
tests/test_mcp_server.py::TestSSRFAllowlistAndTokenNonForwarding::test_ssrf_validator_rejects_disallowed_urls[https://localhost/fhir] PASSED [ 37%]
tests/test_mcp_server.py::TestSSRFAllowlistAndTokenNonForwarding::test_ssrf_validator_rejects_disallowed_urls[https://127.0.0.1/fhir] PASSED [ 38%]
tests/test_mcp_server.py::TestSSRFAllowlistAndTokenNonForwarding::test_ssrf_validator_rejects_disallowed_urls[https://10.0.0.5/fhir] PASSED [ 40%]
tests/test_mcp_server.py::TestSSRFAllowlistAndTokenNonForwarding::test_ssrf_validator_rejects_disallowed_urls[https://172.16.4.2/fhir] PASSED [ 41%]
tests/test_mcp_server.py::TestSSRFAllowlistAndTokenNonForwarding::test_ssrf_validator_rejects_disallowed_urls[https://192.168.1.10/fhir] PASSED [ 43%]
tests/test_mcp_server.py::TestSSRFAllowlistAndTokenNonForwarding::test_ssrf_validator_rejects_disallowed_urls[https://169.254.169.254/latest/meta-data] PASSED [ 44%]
tests/test_mcp_server.py::TestSSRFAllowlistAndTokenNonForwarding::test_ssrf_validator_rejects_disallowed_urls[https://[::1]/fhir] PASSED [ 46%]
tests/test_mcp_server.py::TestSSRFAllowlistAndTokenNonForwarding::test_ssrf_validator_rejects_disallowed_urls[https://[::ffff:169.254.169.254]/latest] PASSED [ 47%]
tests/test_mcp_server.py::TestSSRFAllowlistAndTokenNonForwarding::test_ssrf_validator_rejects_disallowed_urls[https://user:secret@hapi.fhir.org/baseR4] PASSED [ 49%]
tests/test_mcp_server.py::TestSSRFAllowlistAndTokenNonForwarding::test_ssrf_validator_rejects_disallowed_urls[file:///etc/passwd] PASSED [ 50%]
tests/test_mcp_server.py::TestSSRFAllowlistAndTokenNonForwarding::test_ssrf_validator_allows_default_hapi_over_https PASSED [ 52%]
tests/test_mcp_server.py::TestSSRFAllowlistAndTokenNonForwarding::test_middleware_rejects_disallowed_x_fhir_server_url_with_400 PASSED [ 53%]
tests/test_mcp_server.py::TestSSRFAllowlistAndTokenNonForwarding::test_bearer_token_never_forwarded_to_hapi_fhir PASSED [ 55%]
tests/test_mcp_server.py::TestSSRFAllowlistAndTokenNonForwarding::test_bearer_token_forwarded_only_to_explicit_authenticated_allowlisted_host PASSED [ 56%]
tests/test_mcp_server.py::TestSSRFAllowlistAndTokenNonForwarding::test_document_reference_attachment_url_blocks_cross_host_ssrf PASSED [ 58%]
tests/test_mcp_server.py::TestRESTAuditResultsV28::test_rest_tamara_audit_returns_v28_0_166_and_zero_delta PASSED [ 59%]
tests/test_mcp_server.py::TestSSETransportAndDNSRebindingProtection::test_mcp_dns_rebinding_protection_is_enabled PASSED [ 61%]
tests/test_mcp_server.py::TestSSETransportAndDNSRebindingProtection::test_sse_rejects_forged_host_header PASSED [ 62%]
tests/test_mcp_server.py::TestSSETransportAndDNSRebindingProtection::test_sse_accepts_localhost_and_emits_endpoint_event PASSED [ 64%]
tests/test_mcp_server.py::TestSSETransportAndDNSRebindingProtection::test_jsonrpc_tools_list_via_sse PASSED [ 65%]
tests/test_reviewer.py::TestStage1FHIREvidenceExtractor::test_decodes_base64_document_reference_and_ignores_inactive_conditions PASSED [ 67%]
tests/test_reviewer.py::TestStage2DeterministicEvidenceGate::test_negated_phrases_are_refused PASSED [ 68%]
tests/test_reviewer.py::TestStage2DeterministicEvidenceGate::test_historical_resolved_condition_is_refused PASSED [ 70%]
tests/test_reviewer.py::TestStage2DeterministicEvidenceGate::test_problem_list_only_without_active_meat_is_refused PASSED [ 71%]
tests/test_reviewer.py::TestStage2DeterministicEvidenceGate::test_non_v28_code_is_refused_even_with_treatment PASSED [ 73%]
tests/test_reviewer.py::TestStage2DeterministicEvidenceGate::test_unverified_caller_quote_is_refused PASSED [ 74%]
tests/test_reviewer.py::TestStage2DeterministicEvidenceGate::test_richard_fixture_refuses_both_negated_and_problem_list_items PASSED [ 76%]
tests/test_reviewer.py::TestStage3AIComplianceVetoInvariant::test_default_offline_mode_marks_ai_review_not_run PASSED [ 77%]
tests/test_reviewer.py::TestStage3AIComplianceVetoInvariant::test_ai_reviewer_can_veto_deterministic_eligible_candidate PASSED [ 79%]
tests/test_reviewer.py::TestStage3AIComplianceVetoInvariant::test_ai_approve_cannot_override_failed_deterministic_gate PASSED [ 80%]
tests/test_seed_db.py::TestPatientSeed::test_three_sample_fixture_patients_seeded PASSED [ 82%]
tests/test_seed_db.py::TestPatientSeed::test_tamara_is_medicare_advantage_sample_fixture PASSED [ 83%]
tests/test_seed_db.py::TestPatientSeed::test_tamara_is_aged_65_plus_cna_segment PASSED [ 85%]
tests/test_seed_db.py::TestPatientSeed::test_seed_is_idempotent PASSED   [ 86%]
tests/test_seed_db.py::TestConditionSeed::test_tamara_e11_9_maps_to_official_v28_hcc_38_at_0_166 PASSED [ 88%]
tests/test_seed_db.py::TestConditionSeed::test_e11_40_is_not_on_tamara_coded_problem_list PASSED [ 89%]
tests/test_seed_db.py::TestConditionSeed::test_all_seeded_conditions_are_valid_fhir_r4 PASSED [ 91%]
tests/test_seed_db.py::TestClinicalNoteSeed::test_tamara_note_contains_neuropathy_and_gabapentin_evidence PASSED [ 92%]
tests/test_seed_db.py::TestClinicalNoteSeed::test_all_seeded_notes_are_valid_fhir_r4_document_references PASSED [ 94%]
tests/test_wait_utils.py::TestWaitUtilsBaseline::test_wait_for_url_ready_success PASSED [ 95%]
tests/test_wait_utils.py::TestWaitUtilsBaseline::test_wait_for_url_ready_timeout PASSED [ 97%]
tests/test_wait_utils.py::TestWaitUtilsBaseline::test_async_wait_for_condition_success PASSED [ 98%]
tests/test_wait_utils.py::TestWaitUtilsBaseline::test_async_wait_for_condition_timeout PASSED [100%]

====================== 67 passed, 2 deselected in 17.02s ======================
```
