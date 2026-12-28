"""
Seed synthetic sample FHIR R4 patient fixtures into the local SQLite database.

All seeded records are synthetic sample fixtures (`sample_fixture`), scored with
official CMS-HCC V28 (2026 Midyear/Final, CNA) mappings and weights.

Run:
    python scripts/seed_db.py
"""
from __future__ import annotations

import base64
import json
import sys
import uuid
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fhir.resources.condition import Condition as FhirCondition
from fhir.resources.documentreference import DocumentReference
from sqlalchemy.orm import Session

from src.database import SessionLocal, init_db
from src.fixtures import get_sample_fhir_bundles
from src.hcc_engine import apply_v28_hierarchies, compute_raf_from_hccs, lookup_icd10_hccs
from src.models import ClinicalNote, Condition, Patient

TAMARA_FHIR_ID = "tamara-williams-001"


def build_fhir_condition(
    fhir_id: str,
    patient_fhir_id: str,
    icd10_code: str,
    description: str,
    onset_date: date,
) -> dict:
    """Build and validate a FHIR R4 Condition resource."""
    raw = {
        "resourceType": "Condition",
        "id": fhir_id,
        "clinicalStatus": {
            "coding": [{
                "system": "http://terminology.hl7.org/CodeSystem/condition-clinical",
                "code": "active",
                "display": "Active",
            }]
        },
        "verificationStatus": {
            "coding": [{
                "system": "http://terminology.hl7.org/CodeSystem/condition-ver-status",
                "code": "confirmed",
                "display": "Confirmed",
            }]
        },
        "category": [{
            "coding": [{
                "system": "http://terminology.hl7.org/CodeSystem/condition-category",
                "code": "problem-list-item",
                "display": "Problem List Item",
            }]
        }],
        "code": {
            "coding": [{
                "system": "http://hl7.org/fhir/sid/icd-10-cm",
                "code": icd10_code,
                "display": description,
            }],
            "text": description,
        },
        "subject": {"reference": f"Patient/{patient_fhir_id}"},
        "onsetDateTime": onset_date.isoformat(),
    }
    parsed = FhirCondition.model_validate(raw)
    return json.loads(parsed.model_dump_json(exclude_none=True))


def build_fhir_document_reference(
    fhir_id: str,
    patient_fhir_id: str,
    note_type: str,
    content_text: str,
    authored_date: date,
) -> dict:
    """Build and validate a FHIR R4 DocumentReference resource."""
    encoded = base64.b64encode(content_text.encode("utf-8")).decode("ascii")
    raw = {
        "resourceType": "DocumentReference",
        "id": fhir_id,
        "status": "current",
        "type": {
            "coding": [{
                "system": "http://loinc.org",
                "code": "11506-3",
                "display": note_type,
            }],
            "text": note_type,
        },
        "subject": {"reference": f"Patient/{patient_fhir_id}"},
        "date": f"{authored_date.isoformat()}T00:00:00+00:00",
        "content": [{
            "attachment": {
                "contentType": "text/plain",
                "data": encoded,
                "title": note_type,
            }
        }],
    }
    parsed = DocumentReference.model_validate(raw)
    return json.loads(parsed.model_dump_json(exclude_none=True))


def seed(session: Session) -> Patient:
    """
    Seed the synthetic sample patient fixtures into the SQLite store.
    Idempotent: skips any patient whose fhir_id already exists.
    Returns the Tamara Williams Patient ORM instance.
    """
    bundles = get_sample_fhir_bundles()
    tamara_record: Patient | None = None

    for fhir_id, bundle in bundles.items():
        existing = session.query(Patient).filter_by(fhir_id=fhir_id).first()
        if existing is not None:
            if fhir_id == TAMARA_FHIR_ID:
                tamara_record = existing
            continue

        p_res = bundle["patient"]
        name_text = p_res["name"][0]["text"]
        plan = "Medicare Advantage (Sample Fixture)"
        for ext in p_res.get("extension", []):
            if ext.get("valueString"):
                plan = ext["valueString"]

        patient = Patient(
            fhir_id=fhir_id,
            name=name_text,
            dob=p_res["birthDate"],
            gender=p_res["gender"],
            insurance_plan=plan,
        )
        session.add(patient)
        session.flush()

        onset = date.today() - timedelta(days=3 * 365)
        for cond in bundle["conditions"]:
            coding = cond["code"]["coding"][0]
            icd10 = coding["code"]
            desc = coding.get("display") or cond["code"].get("text") or icd10
            mapped_hccs = lookup_icd10_hccs(icd10)
            hcc_num = mapped_hccs[0] if mapped_hccs else 0
            raf_w = compute_raf_from_hccs(apply_v28_hierarchies(mapped_hccs)) if mapped_hccs else 0.0

            validated_cond = build_fhir_condition(
                fhir_id=str(uuid.uuid4()),
                patient_fhir_id=fhir_id,
                icd10_code=icd10,
                description=desc,
                onset_date=onset,
            )
            session.add(Condition(
                patient_id=patient.id,
                fhir_id=validated_cond["id"],
                icd10_code=icd10,
                description=desc,
                hcc_code=hcc_num,
                raf_weight=raf_w,
                clinical_status="active",
                onset_date=onset.isoformat(),
                fhir_json=json.dumps(validated_cond),
            ))

        visit_date = date.today() - timedelta(days=14)
        for doc in bundle["clinical_notes"]:
            note_type = doc.get("type", {}).get("text", "Office Visit Note")
            author = (doc.get("author") or [{}])[0].get("display", "Attending Physician")
            content_text = doc["content"][0]["attachment"]["data"]
            validated_doc = build_fhir_document_reference(
                fhir_id=str(uuid.uuid4()),
                patient_fhir_id=fhir_id,
                note_type=note_type,
                content_text=content_text,
                authored_date=visit_date,
            )
            session.add(ClinicalNote(
                patient_id=patient.id,
                fhir_id=validated_doc["id"],
                note_type=note_type,
                content=content_text,
                authored_date=visit_date.isoformat(),
                author=author,
                fhir_json=json.dumps(validated_doc),
            ))

        if fhir_id == TAMARA_FHIR_ID:
            tamara_record = patient

    session.commit()
    assert tamara_record is not None
    return tamara_record


if __name__ == "__main__":
    init_db()
    with SessionLocal() as session:
        tamara = seed(session)
        total = session.query(Patient).count()
    print(f"Seeded {total} synthetic sample_fixture patient(s) (primary ID: {tamara.fhir_id}).")
