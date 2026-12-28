"""
Unit tests for official CMS-HCC V28 (2026 Midyear/Final, CNA) mappings,
weights, disease hierarchies, marginal RAF deltas, and audit formatting.
"""
from __future__ import annotations

import pytest

from scripts.build_cms_v28_tables import (
    CMS_ZIP_URL,
    EXPECTED_INNER_SHA256,
    EXPECTED_OUTER_SHA256,
    verify_tables_file,
)
from src.fixtures import get_sample_fhir_bundles
from src.hcc_engine import (
    apply_v28_hierarchies,
    audit_hcc_gaps,
    compute_marginal_raf_delta,
    compute_raf,
    format_5ts,
    get_hcc_info,
    get_v28_metadata,
    lookup_icd10_hccs,
    resolve_v28_hierarchies,
)


class TestOfficialCMSV28DataIntegrity:
    def test_cms_v28_json_passes_integrity_verification(self):
        data = verify_tables_file()
        meta = get_v28_metadata()
        assert meta["model"] == "CMS-HCC V28"
        assert meta["payment_year"] == 2026
        assert meta["segment"] == "CNA"
        assert meta["cms_zip_url"] == CMS_ZIP_URL
        assert meta["cms_zip_sha256"] == EXPECTED_OUTER_SHA256
        assert meta["inner_package_sha256"] == EXPECTED_INNER_SHA256
        assert len(data["hcc_weights"]) == 115
        assert len(data["icd10_to_hccs"]) == 7982

    def test_all_diabetes_v28_categories_carry_0_166_cna_weight(self):
        """
        Under CMS-HCC V28 (CNA), HCC 36, HCC 37, and HCC 38 all carry weight 0.166
        (replacing V24's split where HCC 18 was 0.302 and HCC 19 was 0.104).
        """
        assert get_hcc_info(36)["cna_weight"] == 0.166
        assert get_hcc_info(37)["cna_weight"] == 0.166
        assert get_hcc_info(38)["cna_weight"] == 0.166

    def test_dropped_v24_codes_do_not_map_to_v28_payment_hccs(self):
        """
        CMS V28 removed unspecified/mild major depression (F32.9, F33.0) and
        non-billable N18.3, while essential hypertension (I10) remains non-HCC.
        """
        assert lookup_icd10_hccs("F32.9") == []
        assert lookup_icd10_hccs("F33.0") == []
        assert lookup_icd10_hccs("N18.3") == []
        assert lookup_icd10_hccs("I10") == []
        # Moderate/severe recurrent depression DOES map to V28 HCC 155 (0.299)
        assert lookup_icd10_hccs("F33.1") == [155]
        assert get_hcc_info(155)["cna_weight"] == 0.299

    def test_conditional_age_and_sex_edits_without_eval(self):
        """
        Breast cancer C50.911 maps to HCC 22 (0.363) for age < 50 and HCC 23 (0.186) for age >= 50.
        Hemophilia B (D67) maps to HCC 111 (4.639) for male and HCC 112 (0.450) for female.
        Meconium ileus (E84.11) has MCE edit age = 0 -> HCC 277 at age 0, unmapped at age 68.
        """
        assert lookup_icd10_hccs("C50.911", age=45) == [22]
        assert lookup_icd10_hccs("C50.911", age=68) == [23]
        assert lookup_icd10_hccs("D67", age=68, sex="male") == [111]
        assert lookup_icd10_hccs("D67", age=68, sex="female") == [112]
        assert lookup_icd10_hccs("E84.11", age=0) == [277]
        assert lookup_icd10_hccs("E84.11", age=68) == []


class TestV28HierarchiesAndMarginalRAF:
    def test_diabetes_specificity_upgrade_yields_exact_zero_raf_delta(self):
        """
        Flagship V28 test: upgrading uncomplicated diabetes E11.9 (HCC 38, 0.166)
        to diabetic neuropathy E11.40 (HCC 37, 0.166) trumps HCC 38 and yields +0.000 RAF delta.
        """
        delta = compute_marginal_raf_delta(["E11.9"], "E11.40")
        assert delta["baseline_active_hccs"] == [38]
        assert delta["projected_active_hccs"] == [37]
        assert delta["newly_trumped_hccs"] == {38: [37]}
        assert delta["baseline_raf"] == 0.166
        assert delta["projected_raf"] == 0.166
        assert delta["raf_delta"] == 0.0

    def test_ckd_hierarchy_subtracts_replaced_stage_3_weight(self):
        """
        Upgrading CKD Stage 3a (N18.31 -> HCC 329, 0.127) to CKD Stage 4
        (N18.4 -> HCC 327, 0.514) must yield 0.514 - 0.127 = +0.387 (not +0.514).
        """
        delta = compute_marginal_raf_delta(["N18.31"], "N18.4")
        assert delta["baseline_active_hccs"] == [329]
        assert delta["projected_active_hccs"] == [327]
        assert delta["newly_trumped_hccs"] == {329: [327]}
        assert delta["baseline_raf"] == 0.127
        assert delta["projected_raf"] == 0.514
        assert delta["raf_delta"] == 0.387

    def test_uncoded_ckd_stage_4_on_diabetic_patient_adds_full_0_514_weight(self):
        """
        Adding CKD Stage 4 (N18.4 -> HCC 327, 0.514) alongside E11.9 (HCC 38, 0.166)
        has no hierarchy conflict and yields 0.166 + 0.514 = 0.680 (+0.514 delta).
        """
        delta = compute_marginal_raf_delta(["E11.9", "I10"], "N18.4")
        assert delta["baseline_active_hccs"] == [38]
        assert delta["projected_active_hccs"] == [38, 327]
        assert delta["newly_trumped_hccs"] == {}
        assert delta["baseline_raf"] == 0.166
        assert delta["projected_raf"] == 0.680
        assert delta["raf_delta"] == 0.514

    def test_lower_severity_candidate_trumped_by_existing_higher_hcc_yields_zero_delta(self):
        """
        If a patient already has CKD Stage 5 (N18.5 -> HCC 326, 0.815), proposing
        CKD Stage 4 (N18.4 -> HCC 327, 0.514) is trumped by HCC 326 -> +0.000 delta.
        """
        delta = compute_marginal_raf_delta(["N18.5"], "N18.4")
        assert delta["projected_active_hccs"] == [326]
        assert delta["candidate_trumped_by_existing"] == {327: [326]}
        assert delta["raf_delta"] == 0.0

    def test_multi_cc_icd10_and_cc223_heart_assist_recode(self):
        """
        B37.7 (Candidal sepsis) maps to both CC 2 (0.500) and CC 6 (0.381) = 0.881.
        CC 223 alone is cleared unless one of {221, 222, 224, 225, 226} is present.
        """
        assert lookup_icd10_hccs("B37.7") == [2, 6]
        assert compute_raf(["B37.7"]) == 0.881

        alone_223 = resolve_v28_hierarchies([223])
        assert alone_223["active_hccs"] == []
        assert alone_223["recoded_out_hccs"] == [223]

        with_hf = resolve_v28_hierarchies([223, 226])
        # CC 226 satisfies the recode requirement, then HCC 223 trumps HCC 226 in hierarchy!
        assert with_hf["active_hccs"] == [223]


class TestAuditEngineAndDeliverablesNoRevenueForecasts:
    def test_tamara_fixture_audit_yields_zero_raf_delta(self):
        tamara = get_sample_fhir_bundles()["tamara-williams-001"]
        result = audit_hcc_gaps(tamara)
        assert result["current_raf"] == 0.166
        assert result["projected_raf"] == 0.166
        assert result["raf_delta"] == 0.0
        assert result["gap_count"] == 1
        assert result["gaps"][0]["suspected_icd10"] == "E11.40"
        assert result["gaps"][0]["suspected_hcc"] == 37
        assert result["gaps"][0]["raf_delta"] == 0.0

    def test_maria_fixture_audit_yields_0_514_raf_delta(self):
        maria = get_sample_fhir_bundles()["maria-gonzalez-002"]
        result = audit_hcc_gaps(maria)
        assert result["current_raf"] == 0.166
        assert result["projected_raf"] == 0.680
        assert result["raf_delta"] == 0.514
        assert result["gap_count"] == 1
        assert result["gaps"][0]["suspected_icd10"] == "N18.4"
        assert result["gaps"][0]["suspected_hcc"] == 327

    def test_no_dollar_or_revenue_forecasts_in_audit_or_5ts_output(self):
        maria = get_sample_fhir_bundles()["maria-gonzalez-002"]
        result = audit_hcc_gaps(maria)
        five_ts = format_5ts(result)

        assert "$" not in result["audit_summary"]
        assert "revenue" not in result["audit_summary"].lower()
        for key in ("table", "template", "talk"):
            assert "$" not in five_ts[key]
            assert "revenue" not in five_ts[key].lower()
        assert "estimated_revenue_recovery" not in five_ts["task"]

    def test_empty_patient_handled_cleanly(self):
        empty = {
            "patient": {"resourceType": "Patient", "id": "empty-1", "name": [{"text": "Empty"}]},
            "conditions": [],
            "clinical_notes": [],
        }
        result = audit_hcc_gaps(empty)
        assert result["current_raf"] == 0.0
        assert result["projected_raf"] == 0.0
        assert result["raf_delta"] == 0.0
        assert result["gaps"] == []
        assert "No clinical notes" in result["clinical_notes_text"]
