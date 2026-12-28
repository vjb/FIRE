"""
In-repo 3-stage clinical coding-completeness reviewer pipeline.

Design invariant ("fixed evidence checks decide; AI step may refuse, never approve alone"):
  1. Stage 1 — FHIR Evidence Extractor:
       Extracts active Conditions, DocumentReference clinical note spans, Encounters,
       Observations, and MedicationRequests with exact FHIR resource IDs.
  2. Stage 2 — Deterministic Clinical & CMS-HCC V28 Evidence Gate:
       Sole authority to make a candidate eligible. Verifies official V28 HCC
       mapping, affirmative (non-negated, non-resolved) quoted note evidence,
       active M.E.A.T. (Monitor, Evaluate, Assess, Treat) support beyond a bare
       problem-list mention, and exact V28 hierarchy-adjusted marginal RAF delta.
       Any failure marks the candidate REFUSED immediately.
  3. Stage 3 — Optional AI Compliance Veto (`ReviewerModel` protocol):
       Injectable model adapter (defaulting offline to `None` -> `ai_review: "not_run"`).
       When run, the AI adapter may REFUSE an eligible candidate, turning its final
       status into REFUSED. Even if the AI adapter returns APPROVE, any candidate
       that failed Stage 2 deterministic checks MUST remain REFUSED.
"""
from __future__ import annotations

import base64
import dataclasses
import re
from typing import Any, Callable, Literal, Protocol, runtime_checkable

from src.hcc_engine import (
    DEFAULT_CNA_AGE,
     NON_CLINICAL_DISCLAIMER,
    _infer_patient_age,
    _is_active_fhir_condition,
    apply_v28_hierarchies,
    compute_marginal_raf_delta,
    compute_raf_from_hccs,
    format_icd10,
    get_hcc_info,
    lookup_icd10_hccs,
    normalize_icd10,
    resolve_v28_hierarchies,
)


@dataclasses.dataclass(frozen=True)
class AIReviewDecision:
    decision: Literal["APPROVE", "REFUSE"]
    reason: str
    model_id: str = "stub"


@runtime_checkable
class ReviewerModel(Protocol):
    """Protocol for an optional veto-only AI compliance reviewer adapter."""

    def review_candidate(
        self,
        candidate: dict[str, Any],
        chart_evidence: dict[str, Any],
    ) -> AIReviewDecision: ...


class CallableReviewerModel:
    """Lightweight adapter wrapping a Python callable for offline testing or custom hooks."""

    def __init__(
        self,
        fn: Callable[[dict[str, Any], dict[str, Any]], AIReviewDecision],
        model_id: str = "callable-stub",
    ) -> None:
        self._fn = fn
        self.model_id = model_id

    def review_candidate(
        self,
        candidate: dict[str, Any],
        chart_evidence: dict[str, Any],
    ) -> AIReviewDecision:
        return self._fn(candidate, chart_evidence)


@dataclasses.dataclass(frozen=True)
class NoteSpan:
    resource_id: str
    section: str
    text: str


@dataclasses.dataclass(frozen=True)
class ClinicalConceptRule:
    icd10: str
    description: str
    phrases: tuple[str, ...]
    med_keywords: tuple[str, ...] = ()
    lab_keywords: tuple[str, ...] = ()


CONCEPT_RULES: tuple[ClinicalConceptRule, ...] = (
    ClinicalConceptRule(
        icd10="E11.40",
        description="Type 2 diabetes mellitus with diabetic neuropathy, unspecified",
        phrases=(
            "diabetic peripheral neuropathy",
            "diabetic neuropathy",
            "diabetes with peripheral neuropathy",
        ),
        med_keywords=("gabapentin", "pregabalin", "duloxetine", "podiatry"),
        lab_keywords=("monofilament", "vibration sense", "hba1c", "a1c"),
    ),
    ClinicalConceptRule(
        icd10="N18.4",
        description="Chronic kidney disease, stage 4 (severe)",
        phrases=(
            "stage 4 chronic kidney disease",
            "chronic kidney disease stage 4",
            "chronic kidney disease, stage 4",
            "ckd stage 4",
            "stage iv ckd",
        ),
        med_keywords=("nephrology", "sodium bicarbonate", "renoprotective", "dapagliflozin", "empagliflozin", "furosemide"),
        lab_keywords=("egfr", "gfr", "creatinine"),
    ),
    ClinicalConceptRule(
        icd10="N18.5",
        description="Chronic kidney disease, stage 5",
        phrases=(
            "stage 5 chronic kidney disease",
            "chronic kidney disease stage 5",
            "ckd stage 5",
        ),
        med_keywords=("dialysis", "nephrology", "epoetin"),
        lab_keywords=("egfr", "gfr", "creatinine"),
    ),
    ClinicalConceptRule(
        icd10="N18.32",
        description="Chronic kidney disease, stage 3b (moderate)",
        phrases=(
            "stage 3b chronic kidney disease",
            "chronic kidney disease stage 3b",
            "ckd stage 3b",
        ),
        med_keywords=("nephrology", "lisinopril", "losartan", "dapagliflozin", "empagliflozin"),
        lab_keywords=("egfr", "gfr", "creatinine"),
    ),
    ClinicalConceptRule(
        icd10="N18.31",
        description="Chronic kidney disease, stage 3a (moderate)",
        phrases=(
            "stage 3a chronic kidney disease",
            "chronic kidney disease stage 3a",
            "ckd stage 3a",
        ),
        med_keywords=("nephrology", "lisinopril", "losartan"),
        lab_keywords=("egfr", "gfr", "creatinine"),
    ),
    ClinicalConceptRule(
        icd10="J44.1",
        description="Chronic obstructive pulmonary disease with (acute) exacerbation",
        phrases=(
            "acute exacerbation of copd",
            "copd with acute exacerbation",
            "copd exacerbation",
            "acute on chronic copd exacerbation",
        ),
        med_keywords=("prednisone", "methylprednisolone", "albuterol", "tiotropium", "azithromycin", "doxycycline", "nebulizer"),
        lab_keywords=("spo2", "oxygen saturation", "fev1", "wheezing"),
    ),
    ClinicalConceptRule(
        icd10="I50.32",
        description="Chronic diastolic (congestive) heart failure",
        phrases=(
            "chronic diastolic heart failure",
            "chronic diastolic congestive heart failure",
            "hfpef",
        ),
        med_keywords=("furosemide", "torsemide", "bumetanide", "spironolactone", "empagliflozin", "cardiology"),
        lab_keywords=("bnp", "nt-probnp", "echocardiogram", "lvef", "ejection fraction"),
    ),
    ClinicalConceptRule(
        icd10="I50.22",
        description="Chronic systolic (congestive) heart failure",
        phrases=(
            "chronic systolic heart failure",
            "hfref",
        ),
        med_keywords=("sacubitril", "valsartan", "carvedilol", "metoprolol", "furosemide", "spironolactone"),
        lab_keywords=("bnp", "nt-probnp", "echocardiogram", "lvef", "ejection fraction"),
    ),
    ClinicalConceptRule(
        icd10="F33.1",
        description="Major depressive disorder, recurrent, moderate",
        phrases=(
            "major depressive disorder, recurrent, moderate",
            "recurrent moderate major depressive disorder",
            "moderate recurrent major depression",
        ),
        med_keywords=("sertraline", "escitalopram", "fluoxetine", "bupropion", "psychiatry", "psychotherapy"),
        lab_keywords=("phq-9", "phq9"),
    ),
    ClinicalConceptRule(
        icd10="F32.9",
        description="Major depressive disorder, single episode, unspecified",
        phrases=(
            "major depressive disorder, unspecified",
            "unspecified depression",
        ),
        med_keywords=("sertraline", "escitalopram"),
        lab_keywords=("phq-9",),
    ),
    ClinicalConceptRule(
        icd10="E66.01",
        description="Morbid (severe) obesity due to excess calories",
        phrases=(
            "morbid obesity",
            "severe obesity",
        ),
        med_keywords=("bariatric", "semaglutide", "tirzepatide", "nutrition counseling"),
        lab_keywords=("bmi 4", "bmi: 4", "bmi > 40", "bmi >= 40"),
    ),
    ClinicalConceptRule(
        icd10="I48.91",
        description="Unspecified atrial fibrillation",
        phrases=(
            "atrial fibrillation",
        ),
        med_keywords=("apixaban", "rivaroxaban", "warfarin", "metoprolol", "diltiazem", "cardiology"),
        lab_keywords=("ecg", "ekg", "irregularly irregular"),
    ),
)

_RULES_BY_ICD10: dict[str, ClinicalConceptRule] = {
    normalize_icd10(r.icd10): r for r in CONCEPT_RULES
}

_SECTION_HEADERS: tuple[tuple[str, str], ...] = (
    ("ASSESSMENT AND PLAN", "ASSESSMENT_AND_PLAN"),
    ("ASSESSMENT & PLAN", "ASSESSMENT_AND_PLAN"),
    ("ASSESSMENT/PLAN", "ASSESSMENT_AND_PLAN"),
    ("ASSESSMENT", "ASSESSMENT"),
    ("PLAN", "PLAN"),
    ("OBJECTIVE", "OBJECTIVE"),
    ("PHYSICAL EXAM", "OBJECTIVE"),
    ("LABS", "OBJECTIVE"),
    ("SUBJECTIVE", "SUBJECTIVE"),
    ("HISTORY OF PRESENT ILLNESS", "SUBJECTIVE"),
    ("HPI", "SUBJECTIVE"),
    ("PROBLEM LIST", "PROBLEM_LIST"),
    ("PAST MEDICAL HISTORY", "PROBLEM_LIST"),
    ("PMH", "PROBLEM_LIST"),
)

_NEGATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bno\s+evidence\s+of\b", re.IGNORECASE),
    re.compile(r"\bdenies\b", re.IGNORECASE),
    re.compile(r"\bdenied\b", re.IGNORECASE),
    re.compile(r"\bruled\s+out\b", re.IGNORECASE),
    re.compile(r"\brule\s+out\b", re.IGNORECASE),
    re.compile(r"\br/o\b", re.IGNORECASE),
    re.compile(r"\bnegative\s+for\b", re.IGNORECASE),
    re.compile(r"\bnot\s+consistent\s+with\b", re.IGNORECASE),
    re.compile(r"\babsence\s+of\b", re.IGNORECASE),
    re.compile(r"\bno\s+signs?\s+of\b", re.IGNORECASE),
    re.compile(r"\bfree\s+of\b", re.IGNORECASE),
)

_HISTORICAL_RESOLVED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bhistory\s+of\s+resolved\b", re.IGNORECASE),
    re.compile(r"\bresolved\b", re.IGNORECASE),
    re.compile(r"\bno\s+longer\s+active\b", re.IGNORECASE),
    re.compile(r"\bprior\s+resolved\b", re.IGNORECASE),
)

_ACTION_VERB_RE = re.compile(
    r"\b(initiate[ds]?|start(?:ed|ing)?|continue[ds]?|prescribe[ds]?|order(?:ed|ing)?|"
    r"refer(?:red|ring)?|increase[ds]?|titrate[ds]?|adjust(?:ed)?|monitor(?:ed|ing)?|"
    r"follow[\s-]up|schedule[ds]?|counsel(?:ed|ing)?|administer(?:ed)?)\b",
    re.IGNORECASE,
)

_INLINE_ICD10_RE = re.compile(r"\b([A-TV-Z][0-9][0-9A-Z](?:\.[0-9A-Z]{1,4})?)\b")


def _decode_doc_text(doc: dict[str, Any]) -> str:
    for item in doc.get("content", []):
        attachment = item.get("attachment", {})
        data = attachment.get("data", "")
        if not data:
            continue
        content_type = (attachment.get("contentType") or "").lower()
        # If data contains whitespace/newlines, it is already decoded plain text
        if "\n" in data or " " in data:
            return data
        try:
            decoded = base64.b64decode(data, validate=True).decode("utf-8")
            if decoded.isprintable() or "\n" in decoded or "\r" in decoded:
                return decoded
        except Exception:
            pass
        if "text" in content_type or isinstance(data, str):
            return data
    return ""


def _parse_note_spans(resource_id: str, text: str) -> list[NoteSpan]:
    spans: list[NoteSpan] = []
    current_section = "GENERAL"

    # Merge wrapped lines belonging to the same paragraph/numbered item
    raw_lines = [ln.strip() for ln in text.splitlines()]
    logical_blocks: list[tuple[str, str]] = []
    buffer: list[str] = []

    def flush_buffer(sec: str) -> None:
        if buffer:
            joined = " ".join(buffer).strip()
            if joined:
                logical_blocks.append((sec, joined))
            buffer.clear()

    for line in raw_lines:
        if not line:
            flush_buffer(current_section)
            continue

        upper_line = line.upper().rstrip(":")
        matched_header: str | None = None
        for prefix, canonical in _SECTION_HEADERS:
            if upper_line == prefix or line.upper().startswith(prefix + ":"):
                matched_header = canonical
                remainder = line[len(prefix):].lstrip(": ").strip()
                flush_buffer(current_section)
                current_section = matched_header
                if remainder:
                    buffer.append(remainder)
                break

        if matched_header is not None:
            continue

        # Start a new logical block on numbered items or bullet points
        if re.match(r"^(\d+\.|[-*])\s+", line):
            flush_buffer(current_section)
        buffer.append(line)

    flush_buffer(current_section)

    for sec, block in logical_blocks:
        # Split multi-sentence blocks into sentence spans without splitting numbered list prefixes ("1. ", "2. ")
        sentences = re.split(r"(?<!^\d)(?<!\s\d)(?<=[.!?])\s+(?=[A-Z])", block)
        for s in sentences:
            cleaned = s.strip()
            if cleaned:
                spans.append(NoteSpan(resource_id=resource_id, section=sec, text=cleaned))
    return spans


def extract_fhir_evidence(fhir_context: dict[str, Any]) -> dict[str, Any]:
    """
    Stage 1 — Extract structured diagnoses, note spans, encounters, observations,
    and active medication requests from a FHIR R4 patient context.
    """
    patient = fhir_context.get("patient", {})
    patient_id = patient.get("id", "unknown")
    patient_age = _infer_patient_age(patient.get("birthDate"))
    eff_age = DEFAULT_CNA_AGE if patient_age is None else patient_age
    patient_sex = patient.get("gender")

    active_conditions: list[dict[str, Any]] = []
    existing_codes: list[str] = []
    for idx, cond in enumerate(fhir_context.get("conditions", []), start=1):
        if not _is_active_fhir_condition(cond):
            continue
        cid = cond.get("id") or f"cond-{idx}"
        resource_ref = cid if cid.startswith("Condition/") else f"Condition/{cid}"
        for coding in cond.get("code", {}).get("coding", []):
            raw_code = (coding.get("code") or "").strip()
            if raw_code:
                formatted = format_icd10(raw_code)
                existing_codes.append(formatted)
                active_conditions.append({
                    "resource_id": resource_ref,
                    "icd10": formatted,
                    "display": coding.get("display") or cond.get("code", {}).get("text") or "",
                })

    note_spans: list[NoteSpan] = []
    raw_note_texts: dict[str, str] = {}
    for idx, doc in enumerate(fhir_context.get("clinical_notes", []), start=1):
        did = doc.get("id") or f"doc-{idx}"
        resource_ref = did if did.startswith("DocumentReference/") else f"DocumentReference/{did}"
        text = _decode_doc_text(doc)
        if text:
            raw_note_texts[resource_ref] = text
            note_spans.extend(_parse_note_spans(resource_ref, text))

    for idx, enc in enumerate(fhir_context.get("encounters", []), start=1):
        eid = enc.get("id") or f"enc-{idx}"
        resource_ref = eid if eid.startswith("Encounter/") else f"Encounter/{eid}"
        reasons = []
        for rc in enc.get("reasonCode", []):
            if rc.get("text"):
                reasons.append(rc["text"])
            for coding in rc.get("coding", []):
                if coding.get("display"):
                    reasons.append(coding["display"])
        if enc.get("note_text"):
            reasons.append(str(enc["note_text"]))
        joined = ". ".join(reasons).strip()
        if joined:
            raw_note_texts[resource_ref] = joined
            note_spans.extend(_parse_note_spans(resource_ref, joined))

    observations: list[dict[str, Any]] = []
    for idx, obs in enumerate(fhir_context.get("observations", []), start=1):
        status = (obs.get("status") or "final").lower()
        if status in {"cancelled", "entered-in-error"}:
            continue
        oid = obs.get("id") or f"obs-{idx}"
        resource_ref = oid if oid.startswith("Observation/") else f"Observation/{oid}"
        code_obj = obs.get("code", {})
        display = code_obj.get("text") or ""
        if not display and code_obj.get("coding"):
            display = code_obj["coding"][0].get("display", "")
        vq = obs.get("valueQuantity", {})
        if vq:
            val_str = f"{vq.get('value', '')} {vq.get('unit', '')}".strip()
        elif "valueString" in obs:
            val_str = str(obs["valueString"])
        else:
            val_str = ""
        observations.append({
            "resource_id": resource_ref,
            "display": display,
            "value": val_str,
            "summary": f"{display}: {val_str}".strip(": "),
        })

    medications: list[dict[str, Any]] = []
    for idx, med in enumerate(fhir_context.get("medications", []), start=1):
        status = (med.get("status") or "active").lower()
        if status in {"stopped", "cancelled", "entered-in-error"}:
            continue
        mid = med.get("id") or f"med-{idx}"
        resource_ref = mid if mid.startswith("MedicationRequest/") else f"MedicationRequest/{mid}"
        med_concept = med.get("medicationCodeableConcept", {})
        display = med_concept.get("text") or ""
        if not display and med_concept.get("coding"):
            display = med_concept["coding"][0].get("display", "")
        medications.append({
            "resource_id": resource_ref,
            "display": display,
            "status": status,
        })

    return {
        "patient_id": patient_id,
        "age": eff_age,
        "sex": patient_sex,
        "existing_codes": existing_codes,
        "active_conditions": active_conditions,
        "note_spans": note_spans,
        "raw_note_texts": raw_note_texts,
        "observations": observations,
        "medications": medications,
    }


def _discover_candidates(
    evidence: dict[str, Any],
    proposed_candidates: list[Any] | None = None,
) -> list[dict[str, Any]]:
    existing_norm = {normalize_icd10(c) for c in evidence["existing_codes"]}
    candidates_by_norm: dict[str, dict[str, Any]] = {}
    spans: list[NoteSpan] = evidence["note_spans"]

    # 1. Scan note spans for clinical concept lexicon matches
    for rule in CONCEPT_RULES:
        norm = normalize_icd10(rule.icd10)
        if norm in existing_norm:
            continue
        for span in spans:
            lower_text = span.text.lower()
            if any(phrase in lower_text for phrase in rule.phrases) or (
                rule.icd10.lower() in lower_text
            ):
                candidates_by_norm[norm] = {
                    "icd10": format_icd10(rule.icd10),
                    "description": rule.description,
                    "rule": rule,
                    "explicitly_proposed": False,
                    "caller_quote": None,
                }
                break

    # 2. Scan note spans for inline parenthetical ICD-10-CM codes (e.g. "(E66.01)")
    for span in spans:
        for match in _INLINE_ICD10_RE.finditer(span.text):
            token = match.group(1)
            norm = normalize_icd10(token)
            if norm in existing_norm or norm in candidates_by_norm:
                continue
            # Only treat tokens with a dot or known V28 mapping/rule as ICD-10 candidates
            mapped = lookup_icd10_hccs(token, age=evidence["age"], sex=evidence["sex"])
            rule = _RULES_BY_ICD10.get(norm)
            if "." in token and (mapped or rule is not None):
                desc = (
                    rule.description
                    if rule is not None
                    else (get_hcc_info(mapped[0])["label"] if mapped else f"Candidate {format_icd10(token)}")
                )
                candidates_by_norm[norm] = {
                    "icd10": format_icd10(token),
                    "description": desc,
                    "rule": rule,
                    "explicitly_proposed": False,
                    "caller_quote": None,
                }

    # 3. Merge explicit caller-supplied candidates (evaluated even if non-V28 or already coded)
    for item in proposed_candidates or []:
        if isinstance(item, str):
            code = item
            desc_override = None
            quote_override = None
        elif isinstance(item, dict):
            code = item.get("icd10") or item.get("suspected_icd10") or ""
            desc_override = item.get("description")
            quote_override = item.get("evidence_quote")
        else:
            continue
        norm = normalize_icd10(code)
        if not norm:
            continue
        rule = _RULES_BY_ICD10.get(norm)
        mapped = lookup_icd10_hccs(code, age=evidence["age"], sex=evidence["sex"])
        default_desc = (
            rule.description
            if rule is not None
            else (get_hcc_info(mapped[0])["label"] if mapped else "Unmapped ICD-10 candidate")
        )
        candidates_by_norm[norm] = {
            "icd10": format_icd10(code),
            "description": desc_override or default_desc,
            "rule": rule,
            "explicitly_proposed": True,
            "caller_quote": quote_override,
        }

    return list(candidates_by_norm.values())


def _span_mentions_candidate(
    span: NoteSpan,
    cand: dict[str, Any],
    hcc_labels: list[str],
) -> bool:
    lower = span.text.lower()
    icd10_dotted = cand["icd10"].lower()
    icd10_norm = normalize_icd10(cand["icd10"]).lower()

    if icd10_dotted in lower or re.search(rf"\b{re.escape(icd10_norm)}\b", lower):
        return True

    rule: ClinicalConceptRule | None = cand.get("rule")
    if rule is not None and any(p in lower for p in rule.phrases):
        return True

    caller_quote = cand.get("caller_quote")
    if caller_quote and caller_quote.strip().lower() in lower:
        return True

    desc = (cand.get("description") or "").lower()
    if len(desc) >= 8 and desc in lower:
        return True

    for lbl in hcc_labels:
        cleaned_lbl = lbl.lower().split(";")[0].split(",")[0].strip()
        if len(cleaned_lbl) >= 8 and cleaned_lbl in lower:
            return True

    return False


def _is_negated_in_span(span_text: str, cand: dict[str, Any]) -> bool:
    """
    Check if negation applies to the clause containing the candidate mention.
    Splitting on clause boundaries prevents 'denies foot ulcers' in a separate
    sentence/clause from negating 'diabetic peripheral neuropathy'.
    """
    clauses = re.split(r"[.;]|,\s+(?:but|and|while|however)\s+", span_text)
    rule: ClinicalConceptRule | None = cand.get("rule")
    terms: list[str] = [cand["icd10"].lower(), normalize_icd10(cand["icd10"]).lower()]
    if rule is not None:
        terms.extend(rule.phrases)
    if cand.get("description"):
        terms.append(cand["description"].lower())
    if cand.get("caller_quote"):
        terms.append(cand["caller_quote"].strip().lower())

    relevant_clauses = [
        cl for cl in clauses if any(t and t in cl.lower() for t in terms)
    ] or [span_text]

    for cl in relevant_clauses:
        if any(pat.search(cl) for pat in _NEGATION_PATTERNS):
            return True
    return False


def _is_historical_resolved_in_span(span_text: str) -> bool:
    return any(pat.search(span_text) for pat in _HISTORICAL_RESOLVED_PATTERNS)


def _check_active_meat(
    affirmative_spans: list[NoteSpan],
    all_spans: list[NoteSpan],
    evidence: dict[str, Any],
    cand: dict[str, Any],
) -> tuple[bool, list[str], list[str]]:
    """
    Verify active M.E.A.T. (Monitor, Evaluate, Assess, Treat) support.
    A mention restricted to PROBLEM_LIST / PMH without active assessment, plan,
    medication, or supporting diagnostic observation is refused.
    """
    meat_criteria: list[str] = []
    supporting_ids: list[str] = []
    rule: ClinicalConceptRule | None = cand.get("rule")

    med_kws = list(rule.med_keywords) if rule is not None else []
    lab_kws = list(rule.lab_keywords) if rule is not None else []

    # Structured FHIR MedicationRequest support -> Treat
    for med in evidence["medications"]:
        disp_l = med["display"].lower()
        if med_kws and any(kw in disp_l for kw in med_kws):
            if "Treat" not in meat_criteria:
                meat_criteria.append("Treat")
            supporting_ids.append(med["resource_id"])

    # Structured FHIR Observation support -> Monitor/Evaluate
    for obs in evidence["observations"]:
        summary_l = obs["summary"].lower()
        if lab_kws and any(kw in summary_l for kw in lab_kws):
            if "Evaluate" not in meat_criteria:
                meat_criteria.append("Evaluate")
            supporting_ids.append(obs["resource_id"])

    # Unstructured clinical note section & action support
    non_problem_list_affirmative = [
        sp for sp in affirmative_spans if sp.section != "PROBLEM_LIST"
    ]
    for sp in non_problem_list_affirmative:
        low = sp.text.lower()
        if sp.section in {"ASSESSMENT", "ASSESSMENT_AND_PLAN"}:
            if "Assess" not in meat_criteria:
                meat_criteria.append("Assess")
        if sp.section in {"PLAN", "ASSESSMENT_AND_PLAN"} and _ACTION_VERB_RE.search(sp.text):
            if "Treat" not in meat_criteria:
                meat_criteria.append("Treat")
        if med_kws and any(kw in low for kw in med_kws):
            if "Treat" not in meat_criteria:
                meat_criteria.append("Treat")
        if lab_kws and any(kw in low for kw in lab_kws):
            if "Monitor" not in meat_criteria:
                meat_criteria.append("Monitor")

    # Also check nearby OBJECTIVE / PLAN spans in the same DocumentReference when
    # the condition itself was assessed in ASSESSMENT / ASSESSMENT_AND_PLAN
    assessed_doc_ids = {
        sp.resource_id
        for sp in non_problem_list_affirmative
        if sp.section in {"ASSESSMENT", "ASSESSMENT_AND_PLAN", "SUBJECTIVE", "GENERAL"}
    }
    if assessed_doc_ids:
        for sp in all_spans:
            if sp.resource_id not in assessed_doc_ids or sp.section == "PROBLEM_LIST":
                continue
            low = sp.text.lower()
            if med_kws and any(kw in low for kw in med_kws):
                if "Treat" not in meat_criteria:
                    meat_criteria.append("Treat")
            if lab_kws and any(kw in low for kw in lab_kws):
                if "Evaluate" not in meat_criteria:
                    meat_criteria.append("Evaluate")
            if sp.section in {"PLAN", "ASSESSMENT_AND_PLAN"} and _ACTION_VERB_RE.search(sp.text):
                if sp in non_problem_list_affirmative and "Treat" not in meat_criteria:
                    meat_criteria.append("Treat")

    # Require non-problem-list clinical documentation OR structured Observation/MedicationRequest
    if not non_problem_list_affirmative and not supporting_ids:
        return False, [], []

    # Require at least active treatment/monitoring/evaluation, or assessment paired with action/data
    has_active_support = (
        ("Treat" in meat_criteria)
        or ("Evaluate" in meat_criteria)
        or ("Monitor" in meat_criteria)
        or ("Assess" in meat_criteria and any(_ACTION_VERB_RE.search(s.text) for s in non_problem_list_affirmative))
    )
    return has_active_support, meat_criteria, sorted(set(supporting_ids))


def review_patient_chart(
    fhir_context: dict[str, Any],
    *,
    proposed_candidates: list[Any] | None = None,
    reviewer_model: ReviewerModel | None = None,
) -> dict[str, Any]:
    """
    Execute the full 3-stage evidence-gated CMS-HCC V28 review on a FHIR chart.
    """
    evidence = extract_fhir_evidence(fhir_context)
    existing_codes: list[str] = evidence["existing_codes"]
    existing_norm = {normalize_icd10(c) for c in existing_codes}
    age = evidence["age"]
    sex = evidence["sex"]

    candidates = _discover_candidates(evidence, proposed_candidates=proposed_candidates)

    eligible_candidates: list[dict[str, Any]] = []
    refused_candidates: list[dict[str, Any]] = []

    for cand in candidates:
        icd10 = cand["icd10"]
        norm = normalize_icd10(icd10)
        refusal_reasons: list[str] = []

        # (a) Official CMS-HCC V28 payment model check
        mapped_hccs = lookup_icd10_hccs(icd10, age=age, sex=sex)
        hcc_labels = [get_hcc_info(h)["label"] for h in mapped_hccs]
        if not mapped_hccs:
            refusal_reasons.append("not_in_cms_v28_payment_model")

        # (b) Duplicate active problem-list check
        if norm in existing_norm:
            refusal_reasons.append("already_coded_on_active_problem_list")

        # (c) Chart span lookup + caller quote verification + negation/historical filtering
        caller_quote = cand.get("caller_quote")
        if caller_quote:
            quote_verified = any(
                caller_quote.strip().lower() in raw_txt.lower()
                for raw_txt in evidence["raw_note_texts"].values()
            )
            if not quote_verified:
                refusal_reasons.append("unverified_evidence_quote_not_in_chart")

        matching_spans = [
            sp
            for sp in evidence["note_spans"]
            if _span_mentions_candidate(sp, cand, hcc_labels)
        ]

        affirmative_spans: list[NoteSpan] = []
        negated_spans: list[NoteSpan] = []
        historical_spans: list[NoteSpan] = []

        for sp in matching_spans:
            if _is_negated_in_span(sp.text, cand):
                negated_spans.append(sp)
            elif _is_historical_resolved_in_span(sp.text):
                historical_spans.append(sp)
            else:
                affirmative_spans.append(sp)

        if not matching_spans:
            refusal_reasons.append("no_matching_clinical_note_evidence")
        else:
            if negated_spans and (
                not affirmative_spans
                or any(s.section in {"ASSESSMENT", "ASSESSMENT_AND_PLAN"} for s in negated_spans)
            ):
                refusal_reasons.append("negated_clinical_evidence")
            if historical_spans and not affirmative_spans:
                refusal_reasons.append("historical_or_resolved_condition")

        # (d) Active M.E.A.T. verification (blocks problem-list-only mentions)
        meat_ok, meat_criteria, supporting_resource_ids = _check_active_meat(
            affirmative_spans,
            evidence["note_spans"],
            evidence,
            cand,
        )
        if affirmative_spans and not meat_ok and "negated_clinical_evidence" not in refusal_reasons:
            refusal_reasons.append("problem_list_only_without_active_meat")

        # (e) Exact V28 hierarchy-adjusted marginal RAF delta
        delta_info = compute_marginal_raf_delta(existing_codes, icd10, age=age, sex=sex)
        if delta_info["newly_trumped_hccs"]:
            trumped_str = ", ".join(
                f"HCC {doms[0]} trumps existing HCC {old}"
                for old, doms in delta_info["newly_trumped_hccs"].items()
            )
            hierarchy_note = f"{trumped_str} (marginal RAF delta {delta_info['raf_delta']:+.3f})"
        elif delta_info["candidate_trumped_by_existing"]:
            trumped_str = ", ".join(
                f"trumped by existing HCC {doms[0]}"
                for _c, doms in delta_info["candidate_trumped_by_existing"].items()
            )
            hierarchy_note = f"Candidate {trumped_str} (marginal RAF delta {delta_info['raf_delta']:+.3f})"
        else:
            hierarchy_note = "No hierarchy conflict with existing active HCCs"

        deterministic_passed = len(refusal_reasons) == 0

        chosen_span = (
            affirmative_spans[0]
            if affirmative_spans
            else (negated_spans[0] if negated_spans else (historical_spans[0] if historical_spans else None))
        )
        evidence_quote = chosen_span.text if chosen_span is not None else ""
        source_resource_id = chosen_span.resource_id if chosen_span is not None else ""

        record: dict[str, Any] = {
            "suspected_icd10": icd10,
            "suspected_hcc": mapped_hccs[0] if mapped_hccs else None,
            "suspected_hccs": mapped_hccs,
            "description": cand["description"],
            "source_resource_id": source_resource_id,
            "supporting_resource_ids": supporting_resource_ids,
            "evidence_quote": evidence_quote,
            "meat_criteria_met": meat_criteria,
            "deterministic_gate": "PASSED" if deterministic_passed else "REFUSED",
            "raf_delta": delta_info["raf_delta"],
            "baseline_raf": delta_info["baseline_raf"],
            "projected_single_raf": delta_info["projected_raf"],
            "hierarchy_note": hierarchy_note,
            "confidence": "deterministic_verified" if deterministic_passed else "refused",
        }

        # Stage 3 — Optional AI Compliance Veto (NEVER overrides deterministic refusal)
        if reviewer_model is None:
            ai_review = {
                "status": "not_run",
                "decision": None,
                "reason": "Offline deterministic mode; no AI reviewer configured.",
                "override_blocked": False,
            }
            final_status = "ELIGIBLE" if deterministic_passed else "REFUSED"
        else:
            ai_decision = reviewer_model.review_candidate(record, evidence)
            if not deterministic_passed:
                final_status = "REFUSED"
                ai_review = {
                    "status": "ran",
                    "model_id": ai_decision.model_id,
                    "decision": ai_decision.decision,
                    "reason": ai_decision.reason,
                    "override_blocked": ai_decision.decision == "APPROVE",
                }
            elif ai_decision.decision == "REFUSE":
                final_status = "REFUSED"
                refusal_reasons.append(f"ai_compliance_veto: {ai_decision.reason}")
                ai_review = {
                    "status": "ran",
                    "model_id": ai_decision.model_id,
                    "decision": "REFUSE",
                    "reason": ai_decision.reason,
                    "override_blocked": False,
                }
            else:
                final_status = "ELIGIBLE"
                ai_review = {
                    "status": "ran",
                    "model_id": ai_decision.model_id,
                    "decision": "APPROVE",
                    "reason": ai_decision.reason,
                    "override_blocked": False,
                }

        record["status"] = final_status
        record["refusal_reasons"] = refusal_reasons
        record["ai_review"] = ai_review
        if final_status == "ELIGIBLE":
            record["clinical_rationale"] = (
                f"Official V28 HCC {mapped_hccs} verified via {', '.join(meat_criteria)} "
                f"in {source_resource_id}. {hierarchy_note}."
            )
            eligible_candidates.append(record)
        else:
            record["clinical_rationale"] = f"Refused: {', '.join(refusal_reasons)}."
            refused_candidates.append(record)

    # Compute joint post-hierarchy projected RAF across all existing + eligible codes
    joint_raw_ccs: list[int] = []
    for code in existing_codes:
        joint_raw_ccs.extend(lookup_icd10_hccs(code, age=age, sex=sex))
    for item in eligible_candidates:
        joint_raw_ccs.extend(item["suspected_hccs"])

    joint_res = resolve_v28_hierarchies(joint_raw_ccs)
    projected_active_hccs = joint_res["active_hccs"]
    projected_raf = compute_raf_from_hccs(projected_active_hccs)
    baseline_raf = compute_raf_from_hccs(
        [cc for c in existing_codes for cc in lookup_icd10_hccs(c, age=age, sex=sex)]
    )

    return {
        "disclaimer": NON_CLINICAL_DISCLAIMER,
        "patient_id": evidence["patient_id"],
        "baseline_raf": baseline_raf,
        "projected_raf": projected_raf,
        "raf_delta": round(projected_raf - baseline_raf, 3),
        "projected_active_hccs": projected_active_hccs,
        "eligible_candidates": eligible_candidates,
        "refused_candidates": refused_candidates,
    }
