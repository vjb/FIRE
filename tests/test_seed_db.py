"""
Data layer tests for synthetic sample_fixture seeding under official CMS-HCC V28.
"""
from __future__ import annotations

import json
from datetime import date

from fhir.resources.condition import Condition as FhirCondition
from fhir.resources.documentreference import DocumentReference

from scripts.seed_db import seed
from src.models import ClinicalNote, Condition, Patient


def _seed_test_db(session):
    seed(session)
    session.flush()


class TestPatientSeed:
    def test_three_sample_fixture_patients_seeded(self, db_session):
        _seed_test_db(db_session)
        ids = {p.fhir_id for p in db_session.query(Patient).all()}
        assert ids == {
            "tamara-williams-001",
            "maria-gonzalez-002",
            "richard-chen-003",
        }

    def test_tamara_is_medicare_advantage_sample_fixture(self, db_session):
        _seed_test_db(db_session)
        p = db_session.query(Patient).filter_by(fhir_id="tamara-williams-001").first()
        assert p is not None
        assert "Medicare Advantage" in p.insurance_plan
        assert "Sample Fixture" in p.insurance_plan

    def test_tamara_is_aged_65_plus_cna_segment(self, db_session):
        _seed_test_db(db_session)
        p = db_session.query(Patient).filter_by(fhir_id="tamara-williams-001").first()
        dob = date.fromisoformat(p.dob)
        age = (date(2026, 7, 1) - dob).days // 365
        assert age >= 65

    def test_seed_is_idempotent(self, db_session):
        _seed_test_db(db_session)
        _seed_test_db(db_session)
        assert db_session.query(Patient).count() == 3


class TestConditionSeed:
    def test_tamara_e11_9_maps_to_official_v28_hcc_38_at_0_166(self, db_session):
        _seed_test_db(db_session)
        tamara = db_session.query(Patient).filter_by(fhir_id="tamara-williams-001").first()
        cond = (
            db_session.query(Condition)
            .filter_by(patient_id=tamara.id, icd10_code="E11.9")
            .first()
        )
        assert cond is not None
        assert cond.hcc_code == 38
        assert abs(cond.raf_weight - 0.166) < 1e-6

    def test_e11_40_is_not_on_tamara_coded_problem_list(self, db_session):
        _seed_test_db(db_session)
        tamara = db_session.query(Patient).filter_by(fhir_id="tamara-williams-001").first()
        gap = (
            db_session.query(Condition)
            .filter_by(patient_id=tamara.id, icd10_code="E11.40")
            .first()
        )
        assert gap is None

    def test_all_seeded_conditions_are_valid_fhir_r4(self, db_session):
        _seed_test_db(db_session)
        conditions = db_session.query(Condition).all()
        assert len(conditions) >= 5
        for cond in conditions:
            data = json.loads(cond.fhir_json)
            assert data.get("resourceType") == "Condition"
            parsed = FhirCondition.model_validate(data)
            assert parsed.subject is not None
            assert parsed.code is not None


class TestClinicalNoteSeed:
    def test_tamara_note_contains_neuropathy_and_gabapentin_evidence(self, db_session):
        _seed_test_db(db_session)
        tamara = db_session.query(Patient).filter_by(fhir_id="tamara-williams-001").first()
        notes = db_session.query(ClinicalNote).filter_by(patient_id=tamara.id).all()
        assert len(notes) == 1
        lower = notes[0].content.lower()
        assert "diabetic peripheral neuropathy" in lower
        assert "gabapentin" in lower
        assert "monofilament" in lower

    def test_all_seeded_notes_are_valid_fhir_r4_document_references(self, db_session):
        _seed_test_db(db_session)
        notes = db_session.query(ClinicalNote).all()
        assert len(notes) == 3
        for note in notes:
            data = json.loads(note.fhir_json)
            assert data.get("resourceType") == "DocumentReference"
            parsed = DocumentReference.model_validate(data)
            assert parsed.content
