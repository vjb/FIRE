"""
Synthetic sample FHIR R4 patient fixtures for offline demonstration and testing.

All records in this module are synthetic sample fixtures (`_source: "sample_fixture"`),
never real patient health information.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any


def get_sample_fhir_bundles() -> dict[str, dict[str, Any]]:
    """
    Return three synthetic FHIR R4 patient contexts illustrating official
    CMS-HCC V28 (2026 CNA) scoring and deterministic evidence gating:

      1. tamara-williams-001:
         Coded E11.9 (V28 HCC 38, 0.166) + I10 (non-HCC).
         Note documents diabetic peripheral neuropathy (E11.40 -> V28 HCC 37, 0.166)
         with monofilament exam and Gabapentin 300mg TID initiation.
         Demonstrates V28 hierarchy trumping (HCC 37 trumps HCC 38) -> +0.000 RAF delta.

      2. maria-gonzalez-002:
         Coded E11.9 (V28 HCC 38, 0.166) + I10 (non-HCC).
         Note + Observation (eGFR 22 mL/min/1.73m2) + MedicationRequest (sodium bicarbonate)
         document uncoded Stage 4 chronic kidney disease (N18.4 -> V28 HCC 327, 0.514).
         Demonstrates a genuinely uncoded V28 condition -> +0.514 RAF delta.

      3. richard-chen-003:
         Coded J44.9 (COPD, V28 HCC 280, 0.319).
         Note explicitly rules out chronic diastolic heart failure (I50.32) and lists
         morbid obesity (E66.01) only under Past Medical History / Problem List with
         no active evaluation, monitoring, or treatment.
         Demonstrates deterministic refusal of both candidates -> +0.000 RAF delta.
    """
    visit_str = (date.today() - timedelta(days=14)).isoformat()

    tamara_note = (
        f"OFFICE VISIT NOTE — {visit_str}\n"
        "Provider: Dr. Emily Nakamura, MD — Internal Medicine\n"
        "Patient: Tamara Williams | DOB: 1956-03-12\n\n"
        "SUBJECTIVE:\n"
        "Patient is a Medicare Advantage member with known Type 2 diabetes mellitus "
        "and hypertension presenting for scheduled follow-up. Patient reports worsening "
        "numbness and a burning sensation in both feet over the last 3 months, worse at night. "
        "She denies any foot ulcers or skin changes. Adherent to Metformin 1000mg BID and Lisinopril 10mg daily.\n\n"
        "OBJECTIVE:\n"
        "Vitals: BP 138/86 mmHg, HR 72 bpm. HbA1c: 8.2%.\n"
        "Neurological: Reduced vibration sense in bilateral lower extremities. "
        "Monofilament test: absent sensation at plantar surface of both feet.\n\n"
        "ASSESSMENT AND PLAN:\n"
        "1. Type 2 Diabetes Mellitus — HbA1c 8.2%. Continue Metformin 1000mg BID.\n"
        "2. Diabetic peripheral neuropathy — bilateral lower extremities, consistent with "
        "monofilament and vibration exam findings. Initiate Gabapentin 300mg TID for neuropathic pain "
        "and refer to podiatry.\n"
        "3. Hypertension — continue Lisinopril 10mg daily.\n"
    )

    maria_note = (
        f"NEPHROLOGY & PRIMARY CARE FOLLOW-UP — {visit_str}\n"
        "Provider: Dr. Samuel Ortiz, MD — Internal Medicine\n"
        "Patient: Maria Gonzalez | DOB: 1954-08-19\n\n"
        "SUBJECTIVE:\n"
        "71-year-old female with Type 2 diabetes mellitus and hypertension returning to review "
        "progressive renal function decline over the past 6 months.\n\n"
        "OBJECTIVE:\n"
        "BP 132/78 mmHg. Repeat serum creatinine 2.4 mg/dL, eGFR 22 mL/min/1.73m2 (confirmed chronic >3 months). "
        "Bicarbonate 19 mmol/L.\n\n"
        "ASSESSMENT AND PLAN:\n"
        "1. Stage 4 chronic kidney disease — eGFR 22 mL/min/1.73m2 with mild metabolic acidosis. "
        "Initiate sodium bicarbonate 650mg BID, order renal ultrasound, and refer to nephrology clinic.\n"
        "2. Type 2 Diabetes Mellitus — continue current glycemic regimen; avoid nephrotoxic agents.\n"
    )

    richard_note = (
        f"PULMONARY FOLLOW-UP NOTE — {visit_str}\n"
        "Provider: Dr. Hannah Park, MD — Pulmonology\n"
        "Patient: Richard Chen | DOB: 1953-11-04\n\n"
        "PROBLEM LIST:\n"
        "- Chronic obstructive pulmonary disease\n"
        "- Morbid obesity (E66.01)\n\n"
        "SUBJECTIVE:\n"
        "72-year-old male with stable COPD presenting for routine spirometry and dyspnea check. "
        "Using tiotropium inhaler daily without acute flare.\n\n"
        "OBJECTIVE:\n"
        "Lungs clear, SpO2 95% on room air. BNP 42 pg/mL; transthoracic echocardiogram shows normal LVEF 60% "
        "and normal diastolic filling.\n\n"
        "ASSESSMENT AND PLAN:\n"
        "1. Chronic obstructive pulmonary disease — stable on tiotropium; continue current maintenance inhaler.\n"
        "2. Dyspnea workup: ruled out chronic diastolic heart failure (I50.32) based on normal BNP and echocardiogram.\n"
    )

    return {
        "tamara-williams-001": {
            "_source": "sample_fixture",
            "patient": {
                "resourceType": "Patient",
                "id": "tamara-williams-001",
                "name": [{"use": "official", "text": "Tamara Williams"}],
                "birthDate": "1956-03-12",
                "gender": "female",
                "extension": [
                    {
                        "url": "https://example.org/fhir/StructureDefinition/insurance-plan",
                        "valueString": "Medicare Advantage (Sample Fixture)",
                    }
                ],
            },
            "conditions": [
                {
                    "resourceType": "Condition",
                    "id": "cond-tamara-e119",
                    "clinicalStatus": {"coding": [{"code": "active"}]},
                    "verificationStatus": {"coding": [{"code": "confirmed"}]},
                    "code": {
                        "coding": [
                            {
                                "system": "http://hl7.org/fhir/sid/icd-10-cm",
                                "code": "E11.9",
                                "display": "Type 2 diabetes mellitus without complications",
                            }
                        ],
                        "text": "Type 2 diabetes mellitus without complications",
                    },
                },
                {
                    "resourceType": "Condition",
                    "id": "cond-tamara-i10",
                    "clinicalStatus": {"coding": [{"code": "active"}]},
                    "verificationStatus": {"coding": [{"code": "confirmed"}]},
                    "code": {
                        "coding": [
                            {
                                "system": "http://hl7.org/fhir/sid/icd-10-cm",
                                "code": "I10",
                                "display": "Essential (primary) hypertension",
                            }
                        ],
                        "text": "Essential (primary) hypertension",
                    },
                },
            ],
            "clinical_notes": [
                {
                    "resourceType": "DocumentReference",
                    "id": "note-tamara-1",
                    "type": {"text": "Office Visit Note"},
                    "date": visit_str,
                    "author": [{"display": "Dr. Emily Nakamura, MD"}],
                    "content": [
                        {
                            "attachment": {
                                "contentType": "text/plain",
                                "data": tamara_note,
                            }
                        }
                    ],
                }
            ],
            "observations": [
                {
                    "resourceType": "Observation",
                    "id": "obs-tamara-hba1c",
                    "status": "final",
                    "code": {"text": "HbA1c"},
                    "valueQuantity": {"value": 8.2, "unit": "%"},
                }
            ],
            "medications": [
                {
                    "resourceType": "MedicationRequest",
                    "id": "med-tamara-gabapentin",
                    "status": "active",
                    "medicationCodeableConcept": {"text": "Gabapentin 300mg TID"},
                }
            ],
        },
        "maria-gonzalez-002": {
            "_source": "sample_fixture",
            "patient": {
                "resourceType": "Patient",
                "id": "maria-gonzalez-002",
                "name": [{"use": "official", "text": "Maria Gonzalez"}],
                "birthDate": "1954-08-19",
                "gender": "female",
                "extension": [
                    {
                        "url": "https://example.org/fhir/StructureDefinition/insurance-plan",
                        "valueString": "Medicare Advantage (Sample Fixture)",
                    }
                ],
            },
            "conditions": [
                {
                    "resourceType": "Condition",
                    "id": "cond-maria-e119",
                    "clinicalStatus": {"coding": [{"code": "active"}]},
                    "verificationStatus": {"coding": [{"code": "confirmed"}]},
                    "code": {
                        "coding": [
                            {
                                "system": "http://hl7.org/fhir/sid/icd-10-cm",
                                "code": "E11.9",
                                "display": "Type 2 diabetes mellitus without complications",
                            }
                        ],
                        "text": "Type 2 diabetes mellitus without complications",
                    },
                },
                {
                    "resourceType": "Condition",
                    "id": "cond-maria-i10",
                    "clinicalStatus": {"coding": [{"code": "active"}]},
                    "verificationStatus": {"coding": [{"code": "confirmed"}]},
                    "code": {
                        "coding": [
                            {
                                "system": "http://hl7.org/fhir/sid/icd-10-cm",
                                "code": "I10",
                                "display": "Essential (primary) hypertension",
                            }
                        ],
                        "text": "Essential (primary) hypertension",
                    },
                },
            ],
            "clinical_notes": [
                {
                    "resourceType": "DocumentReference",
                    "id": "note-maria-1",
                    "type": {"text": "Nephrology & Primary Care Follow-Up"},
                    "date": visit_str,
                    "author": [{"display": "Dr. Samuel Ortiz, MD"}],
                    "content": [
                        {
                            "attachment": {
                                "contentType": "text/plain",
                                "data": maria_note,
                            }
                        }
                    ],
                }
            ],
            "observations": [
                {
                    "resourceType": "Observation",
                    "id": "obs-maria-egfr",
                    "status": "final",
                    "code": {"text": "eGFR"},
                    "valueQuantity": {"value": 22, "unit": "mL/min/1.73m2"},
                }
            ],
            "medications": [
                {
                    "resourceType": "MedicationRequest",
                    "id": "med-maria-bicarb",
                    "status": "active",
                    "medicationCodeableConcept": {"text": "Sodium bicarbonate 650mg BID"},
                }
            ],
        },
        "richard-chen-003": {
            "_source": "sample_fixture",
            "patient": {
                "resourceType": "Patient",
                "id": "richard-chen-003",
                "name": [{"use": "official", "text": "Richard Chen"}],
                "birthDate": "1953-11-04",
                "gender": "male",
                "extension": [
                    {
                        "url": "https://example.org/fhir/StructureDefinition/insurance-plan",
                        "valueString": "Medicare Advantage (Sample Fixture)",
                    }
                ],
            },
            "conditions": [
                {
                    "resourceType": "Condition",
                    "id": "cond-richard-j449",
                    "clinicalStatus": {"coding": [{"code": "active"}]},
                    "verificationStatus": {"coding": [{"code": "confirmed"}]},
                    "code": {
                        "coding": [
                            {
                                "system": "http://hl7.org/fhir/sid/icd-10-cm",
                                "code": "J44.9",
                                "display": "Chronic obstructive pulmonary disease, unspecified",
                            }
                        ],
                        "text": "Chronic obstructive pulmonary disease, unspecified",
                    },
                }
            ],
            "clinical_notes": [
                {
                    "resourceType": "DocumentReference",
                    "id": "note-richard-1",
                    "type": {"text": "Pulmonary Follow-Up Note"},
                    "date": visit_str,
                    "author": [{"display": "Dr. Hannah Park, MD"}],
                    "content": [
                        {
                            "attachment": {
                                "contentType": "text/plain",
                                "data": richard_note,
                            }
                        }
                    ],
                }
            ],
            "observations": [
                {
                    "resourceType": "Observation",
                    "id": "obs-richard-bnp",
                    "status": "final",
                    "code": {"text": "BNP"},
                    "valueQuantity": {"value": 42, "unit": "pg/mL"},
                }
            ],
            "medications": [
                {
                    "resourceType": "MedicationRequest",
                    "id": "med-richard-tiotropium",
                    "status": "active",
                    "medicationCodeableConcept": {"text": "Tiotropium 18mcg inhaled daily"},
                }
            ],
        },
    }
