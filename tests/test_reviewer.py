"""
Deterministic tests for the 3-stage in-repo reviewer pipeline (src/reviewer.py):
  - Stage 1: FHIR R4 evidence extraction (Condition, base64 DocumentReference, Observation, MedicationRequest)
  - Stage 2: Deterministic V28, negation, historical-resolved, and active-MEAT gate
  - Stage 3: Veto-only AI compliance adapter invariant ("AI step may refuse, never approve alone")
"""
from __future__ import annotations

import base64

from src.fixtures import get_sample_fhir_bundles
from src.reviewer import (
    AIReviewDecision,
    CallableReviewerModel,
    extract_fhir_evidence,
    review_patient_chart,
)


def _make_chart(
    *,
    note_text: str,
    coded_icd10s: list[str] | None = None,
    observations: list[dict] | None = None,
    medications: list[dict] | None = None,
    base64_encode_note: bool = False,
) -> dict:
    raw_data = (
        base64.b64encode(note_text.encode("utf-8")).decode("ascii")
        if base64_encode_note
        else note_text
    )
    return {
        "patient": {
            "resourceType": "Patient",
            "id": "test-pt-1",
            "name": [{"text": "Test Patient"}],
            "birthDate": "1955-05-10",
            "gender": "female",
        },
        "conditions": [
            {
                "resourceType": "Condition",
                "id": f"cond-{idx}",
                "clinicalStatus": {"coding": [{"code": "active"}]},
                "code": {"coding": [{"code": c}]},
            }
            for idx, c in enumerate(coded_icd10s or [], start=1)
        ],
        "clinical_notes": [
            {
                "resourceType": "DocumentReference",
                "id": "doc-101",
                "content": [{"attachment": {"contentType": "text/plain", "data": raw_data}}],
            }
        ],
        "observations": observations or [],
        "medications": medications or [],
    }


class TestStage1FHIREvidenceExtractor:
    def test_decodes_base64_document_reference_and_ignores_inactive_conditions(self):
        chart = _make_chart(
            note_text="ASSESSMENT AND PLAN:\n1. Stage 4 chronic kidney disease — eGFR 24. Refer to nephrology.",
            coded_icd10s=["E11.9"],
            base64_encode_note=True,
        )
        # Add an inactive condition that must NOT count toward existing active codes
        chart["conditions"].append({
            "resourceType": "Condition",
            "id": "cond-resolved",
            "clinicalStatus": {"coding": [{"code": "resolved"}]},
            "code": {"coding": [{"code": "N18.4"}]},
        })
        ev = extract_fhir_evidence(chart)
        assert ev["existing_codes"] == ["E11.9"]
        assert any("Stage 4 chronic kidney disease" in sp.text for sp in ev["note_spans"])
        assert ev["note_spans"][0].resource_id == "DocumentReference/doc-101"


class TestStage2DeterministicEvidenceGate:
    def test_negated_phrases_are_refused(self):
        for phrase in (
            "No evidence of Stage 4 chronic kidney disease on repeat labs.",
            "Patient denies diabetic peripheral neuropathy or numbness.",
            "Assessment: Ruled out chronic diastolic heart failure after normal echo.",
            "Plan: Rule out acute exacerbation of COPD; chest clear today.",
        ):
            chart = _make_chart(note_text=f"ASSESSMENT AND PLAN:\n{phrase}")
            out = review_patient_chart(chart)
            assert out["eligible_candidates"] == [], f"Expected refusal for: {phrase}"
            assert len(out["refused_candidates"]) >= 1
            assert "negated_clinical_evidence" in out["refused_candidates"][0]["refusal_reasons"]

    def test_historical_resolved_condition_is_refused(self):
        chart = _make_chart(
            note_text="SUBJECTIVE:\nHistory of resolved atrial fibrillation following ablation years ago."
        )
        out = review_patient_chart(chart)
        assert out["eligible_candidates"] == []
        assert len(out["refused_candidates"]) == 1
        assert "historical_or_resolved_condition" in out["refused_candidates"][0]["refusal_reasons"]

    def test_problem_list_only_without_active_meat_is_refused(self):
        chart = _make_chart(
            note_text=(
                "PROBLEM LIST:\n"
                "- Morbid obesity (E66.01)\n\n"
                "SUBJECTIVE:\n"
                "Routine blood pressure check, feeling well.\n\n"
                "ASSESSMENT AND PLAN:\n"
                "1. Essential hypertension — continue amlodipine 5mg daily."
            )
        )
        out = review_patient_chart(chart)
        assert out["eligible_candidates"] == []
        assert len(out["refused_candidates"]) == 1
        assert out["refused_candidates"][0]["suspected_icd10"] == "E66.01"
        assert "problem_list_only_without_active_meat" in out["refused_candidates"][0]["refusal_reasons"]

    def test_non_v28_code_is_refused_even_with_treatment(self):
        chart = _make_chart(
            note_text=(
                "ASSESSMENT AND PLAN:\n"
                "1. Major depressive disorder, unspecified (F32.9) — continue sertraline 50mg daily."
            )
        )
        out = review_patient_chart(chart)
        assert out["eligible_candidates"] == []
        assert len(out["refused_candidates"]) == 1
        assert out["refused_candidates"][0]["suspected_icd10"] == "F32.9"
        assert "not_in_cms_v28_payment_model" in out["refused_candidates"][0]["refusal_reasons"]

    def test_unverified_caller_quote_is_refused(self):
        chart = _make_chart(note_text="ASSESSMENT AND PLAN:\nRoutine wellness visit.")
        out = review_patient_chart(
            chart,
            proposed_candidates=[
                {
                    "icd10": "N18.4",
                    "evidence_quote": "Fabricated quote never written in chart",
                }
            ],
        )
        assert out["eligible_candidates"] == []
        reasons = out["refused_candidates"][0]["refusal_reasons"]
        assert "unverified_evidence_quote_not_in_chart" in reasons

    def test_richard_fixture_refuses_both_negated_and_problem_list_items(self):
        richard = get_sample_fhir_bundles()["richard-chen-003"]
        out = review_patient_chart(richard)
        assert out["eligible_candidates"] == []
        assert out["raf_delta"] == 0.0
        by_code = {r["suspected_icd10"]: r["refusal_reasons"] for r in out["refused_candidates"]}
        assert "negated_clinical_evidence" in by_code["I50.32"]
        assert "problem_list_only_without_active_meat" in by_code["E66.01"]


class TestStage3AIComplianceVetoInvariant:
    def test_default_offline_mode_marks_ai_review_not_run(self):
        maria = get_sample_fhir_bundles()["maria-gonzalez-002"]
        out = review_patient_chart(maria, reviewer_model=None)
        assert len(out["eligible_candidates"]) == 1
        assert out["eligible_candidates"][0]["ai_review"]["status"] == "not_run"

    def test_ai_reviewer_can_veto_deterministic_eligible_candidate(self):
        """
        When Stage 2 deterministic checks pass, an AI reviewer returning REFUSE
        vetoes the candidate -> final status REFUSED and projected RAF unchanged.
        """
        maria = get_sample_fhir_bundles()["maria-gonzalez-002"]
        veto_adapter = CallableReviewerModel(
            lambda cand, _ev: AIReviewDecision(
                decision="REFUSE",
                reason="Ambiguous chronicity duration in outpatient note",
                model_id="mock-veto-v1",
            )
        )
        out = review_patient_chart(maria, reviewer_model=veto_adapter)
        assert out["eligible_candidates"] == []
        assert out["raf_delta"] == 0.0
        assert len(out["refused_candidates"]) == 1
        refused = out["refused_candidates"][0]
        assert refused["status"] == "REFUSED"
        assert refused["deterministic_gate"] == "PASSED"
        assert any("ai_compliance_veto" in r for r in refused["refusal_reasons"])

    def test_ai_approve_cannot_override_failed_deterministic_gate(self):
        """
        CRITICAL SAFETY INVARIANT: Even if an AI model unconditionally returns
        APPROVE on negated, problem-list-only, or non-V28 candidates, every candidate
        that failed Stage 2 deterministic checks MUST remain REFUSED.
        """
        always_approve_adapter = CallableReviewerModel(
            lambda cand, _ev: AIReviewDecision(
                decision="APPROVE",
                reason="Rubber-stamp model attempting to approve everything",
                model_id="unsafe-approver-stub",
            )
        )

        # Case 1: Richard's chart (negated I50.32 + problem-list-only E66.01)
        richard = get_sample_fhir_bundles()["richard-chen-003"]
        out_richard = review_patient_chart(richard, reviewer_model=always_approve_adapter)
        assert out_richard["eligible_candidates"] == []
        assert out_richard["raf_delta"] == 0.0
        assert len(out_richard["refused_candidates"]) == 2
        for item in out_richard["refused_candidates"]:
            assert item["status"] == "REFUSED"
            assert item["ai_review"]["decision"] == "APPROVE"
            assert item["ai_review"]["override_blocked"] is True

        # Case 2: Non-V28 code F32.9 with active treatment
        non_v28_chart = _make_chart(
            note_text="ASSESSMENT AND PLAN:\n1. Major depressive disorder, unspecified (F32.9) — start sertraline."
        )
        out_non_v28 = review_patient_chart(non_v28_chart, reviewer_model=always_approve_adapter)
        assert out_non_v28["eligible_candidates"] == []
        assert out_non_v28["refused_candidates"][0]["status"] == "REFUSED"
        assert out_non_v28["refused_candidates"][0]["ai_review"]["override_blocked"] is True
