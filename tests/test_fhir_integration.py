"""
FHIR R4 bundle integration tests (offline MockTransport by default, plus
@pytest.mark.live tests for optional live HAPI FHIR R4 checks).

Default CI/offline run:
    pytest -m "not live"

Optional live HAPI FHIR R4 run:
    pytest tests/test_fhir_integration.py -m live -v
"""
from __future__ import annotations

import asyncio
import base64

import httpx
import pytest

from src.hcc_engine import audit_hcc_gaps, format_5ts
from src.server import _fetch_fhir_patient_context, audit_v28_cohort

HAPI_BASE = "https://hapi.fhir.org/baseR4"
FHIR_HEADERS = {"Accept": "application/fhir+json"}


def _build_recorded_fhir_mock_transport() -> httpx.MockTransport:
    """
    Serve spec-compliant FHIR R4 Bundles (Patient, Condition, base64-encoded
    DocumentReference, Observation, MedicationRequest) completely offline.
    """
    note_plain = (
        "OFFICE VISIT NOTE — 2026-06-01\n"
        "ASSESSMENT AND PLAN:\n"
        "1. Acute exacerbation of COPD (J44.1) — wheezing and dyspnea; start prednisone 40mg daily x5 days "
        "and azithromycin, continue albuterol nebulizer.\n"
        "2. Ruled out chronic diastolic heart failure (I50.32); BNP normal.\n"
    )
    note_b64 = base64.b64encode(note_plain.encode("utf-8")).decode("ascii")

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        params = dict(request.url.params)

        if path.endswith("/Patient/fhir-copd-100"):
            return httpx.Response(
                200,
                json={
                    "resourceType": "Patient",
                    "id": "fhir-copd-100",
                    "name": [{"family": " Rivera", "given": ["Carlos"]}],
                    "birthDate": "1954-02-14",
                    "gender": "male",
                },
            )

        if path.endswith("/Patient/nonexistent-404"):
            return httpx.Response(
                404,
                json={"resourceType": "OperationOutcome", "issue": [{"severity": "error"}]},
            )

        if path.endswith("/Condition"):
            subject = params.get("subject", "")
            if subject == "Patient/fhir-copd-100" or not subject:
                return httpx.Response(
                    200,
                    json={
                        "resourceType": "Bundle",
                        "type": "searchset",
                        "entry": [
                            {
                                "resource": {
                                    "resourceType": "Condition",
                                    "id": "cond-fhir-1",
                                    "clinicalStatus": {"coding": [{"code": "active"}]},
                                    "subject": {"reference": "Patient/fhir-copd-100"},
                                    "code": {
                                        "coding": [
                                            {
                                                "system": "http://hl7.org/fhir/sid/icd-10-cm",
                                                "code": "E11.9",
                                                "display": "Type 2 diabetes mellitus without complications",
                                            }
                                        ]
                                    },
                                }
                            }
                        ],
                    },
                )
            return httpx.Response(200, json={"resourceType": "Bundle", "entry": []})

        if path.endswith("/DocumentReference"):
            if params.get("subject") == "Patient/fhir-copd-100":
                return httpx.Response(
                    200,
                    json={
                        "resourceType": "Bundle",
                        "type": "searchset",
                        "entry": [
                            {
                                "resource": {
                                    "resourceType": "DocumentReference",
                                    "id": "doc-fhir-1",
                                    "status": "current",
                                    "type": {"text": "Pulmonary Clinic Note"},
                                    "date": "2026-06-01T10:00:00Z",
                                    "author": [{"display": "Dr. Lee"}],
                                    "content": [
                                        {
                                            "attachment": {
                                                "contentType": "text/plain",
                                                "data": note_b64,
                                            }
                                        }
                                    ],
                                }
                            }
                        ],
                    },
                )
            return httpx.Response(200, json={"resourceType": "Bundle", "entry": []})

        if path.endswith("/Observation"):
            return httpx.Response(
                200,
                json={
                    "resourceType": "Bundle",
                    "type": "searchset",
                    "entry": [
                        {
                            "resource": {
                                "resourceType": "Observation",
                                "id": "obs-spo2",
                                "status": "final",
                                "code": {"text": "SpO2"},
                                "valueQuantity": {"value": 91, "unit": "%"},
                            }
                        }
                    ],
                },
            )

        if path.endswith("/MedicationRequest"):
            return httpx.Response(
                200,
                json={
                    "resourceType": "Bundle",
                    "type": "searchset",
                    "entry": [
                        {
                            "resource": {
                                "resourceType": "MedicationRequest",
                                "id": "med-pred",
                                "status": "active",
                                "medicationCodeableConcept": {"text": "Prednisone 40mg oral tablet"},
                            }
                        }
                    ],
                },
            )

        return httpx.Response(404, json={"resourceType": "OperationOutcome"})

    return httpx.MockTransport(handler)


class TestOfflineFHIRBundlePipeline:
    """Runs 100% offline against recorded/fixture FHIR R4 Bundles."""

    async def test_fetch_decodes_base64_note_and_runs_v28_reviewer(self):
        transport = _build_recorded_fhir_mock_transport()
        ctx = await _fetch_fhir_patient_context(
            "fhir-copd-100",
            HAPI_BASE,
            transport=transport,
        )
        assert ctx is not None
        assert ctx["_source"] == "fhir"
        assert ctx["patient"]["id"] == "fhir-copd-100"
        assert len(ctx["conditions"]) == 1
        assert len(ctx["clinical_notes"]) == 1
        assert "Acute exacerbation of COPD" in ctx["clinical_notes"][0]["content"][0]["attachment"]["data"]

        audit = audit_hcc_gaps(ctx)
        # Baseline E11.9 -> HCC 38 (0.166); Eligible J44.1 -> HCC 280 (0.319); Refused I50.32 (ruled out)
        assert audit["current_raf"] == 0.166
        assert audit["projected_raf"] == 0.485
        assert audit["raf_delta"] == 0.319
        assert [g["suspected_icd10"] for g in audit["gaps"]] == ["J44.1"]
        assert [r["suspected_icd10"] for r in audit["refused_candidates"]] == ["I50.32"]

        deliverables = format_5ts(audit)
        assert "J44.1" in deliverables["table"]
        assert "$" not in deliverables["table"]

    async def test_fetch_returns_none_for_unknown_fhir_patient(self):
        transport = _build_recorded_fhir_mock_transport()
        ctx = await _fetch_fhir_patient_context(
            "nonexistent-404",
            HAPI_BASE,
            transport=transport,
        )
        assert ctx is None

    async def test_cohort_discovery_over_fhir_bundle_without_llm_patch(self):
        transport = _build_recorded_fhir_mock_transport()
        cohort = await audit_v28_cohort(
            max_patients=3,
            use_sample_fixtures=False,
            transport=transport,
        )
        assert cohort["source"] == "fhir"
        assert cohort["patients_audited"] == 1
        assert cohort["patient_audits"][0]["patient_id"] == "fhir-copd-100"
        assert cohort["total_current_raf"] == 0.166
        assert cohort["total_projected_raf"] == 0.485
        assert cohort["total_raf_delta"] == 0.319


@pytest.mark.live
@pytest.mark.live_fhir
class TestLiveHAPIFHIRIntegration:
    """Optional live network smoke tests against public https://hapi.fhir.org/baseR4."""

    def test_hapi_fhir_capability_statement_is_r4(self):
        r = httpx.get(f"{HAPI_BASE}/metadata", headers=FHIR_HEADERS, timeout=15.0)
        assert r.status_code == 200
        cs = r.json()
        assert cs.get("resourceType") == "CapabilityStatement"
        assert cs.get("fhirVersion", "").startswith("4.0")

    async def test_live_patient_fetch_and_offline_v28_audit(self):
        r = httpx.get(
            f"{HAPI_BASE}/Patient",
            params={"_count": "1", "_elements": "id"},
            headers=FHIR_HEADERS,
            timeout=15.0,
        )
        assert r.status_code == 200
        entries = r.json().get("entry", [])
        assert entries, "HAPI FHIR returned no patients"
        pid = entries[0]["resource"]["id"]

        ctx = await _fetch_fhir_patient_context(pid, HAPI_BASE)
        assert ctx is not None
        result = await asyncio.to_thread(audit_hcc_gaps, ctx)
        assert result["patient_id"] == pid
        assert result["current_raf"] >= 0.0
        assert result["projected_raf"] >= result["current_raf"]
