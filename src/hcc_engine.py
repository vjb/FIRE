"""
Official CMS-HCC V28 (2026 Midyear/Final, Community NonDual Aged / CNA) risk engine.

Loads src/data/cms_v28.json (generated from CMS's official 2026 V28 Python package
by scripts/build_cms_v28_tables.py) and computes:
  - Official ICD-10-CM -> payment HCC mappings (with CMS age/sex edits)
  - Official V28 disease hierarchies (including CC223 heart-assist recode)
  - Exact marginal RAF delta:
      RAF(active_HCCs U {candidate_HCC} after hierarchy) - RAF(active_HCCs after hierarchy)

Research prototype for Medicare Advantage coding-completeness auditing —
not for clinical use, medical advice, or billing submission.
"""
from __future__ import annotations

import datetime as _dt
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

NON_CLINICAL_DISCLAIMER = (
    "Research prototype for Medicare Advantage coding-completeness auditing — "
    "not for clinical use, medical advice, or billing submission."
)

_DATA_FILE = Path(__file__).resolve().parent / "data" / "cms_v28.json"
DEFAULT_CNA_AGE = 68

_CLAUSE_RE = re.compile(r"^age\s*(<=|>=|==|=|<|>|!=)\s*(\d+)$")
_PLUS_RE = re.compile(r"^age\s*(\d+)\s*\+$")
_RANGE_RE = re.compile(r"^(\d+)\s*(<=|<)\s*age\s*(<=|<)\s*(\d+)$")


@lru_cache(maxsize=1)
def load_cms_v28_tables() -> dict[str, Any]:
    """Load and cache src/data/cms_v28.json."""
    if not _DATA_FILE.exists():
        raise FileNotFoundError(
            f"Missing official CMS V28 data file at {_DATA_FILE}. "
            "Run `python scripts/build_cms_v28_tables.py`."
        )
    return json.loads(_DATA_FILE.read_text(encoding="utf-8"))


def get_v28_metadata() -> dict[str, Any]:
    """Return CMS source URL, model year, segment, and SHA-256 digests."""
    return dict(load_cms_v28_tables()["metadata"])


def normalize_icd10(code: str) -> str:
    """Normalize an ICD-10-CM code to uppercase without decimal dots (CMS format)."""
    return (code or "").strip().upper().replace(".", "")


def format_icd10(code: str) -> str:
    """Format an ICD-10-CM code with a decimal dot after character 3 when length > 3."""
    norm = normalize_icd10(code)
    if len(norm) > 3:
        return f"{norm[:3]}.{norm[3:]}"
    return norm


def _evaluate_age_expr(expr: str, age: int) -> bool:
    cleaned = expr.strip().lower()
    if not cleaned:
        return True
    if " or " in cleaned:
        return any(_evaluate_age_expr(p, age) for p in cleaned.split(" or "))
    if " and " in cleaned:
        return all(_evaluate_age_expr(p, age) for p in cleaned.split(" and "))
    cleaned = cleaned.strip("() ")
    m_range = _RANGE_RE.match(cleaned)
    if m_range:
        low, op1, op2, high = (
            int(m_range.group(1)),
            m_range.group(2),
            m_range.group(3),
            int(m_range.group(4)),
        )
        left_ok = (low <= age) if op1 == "<=" else (low < age)
        right_ok = (age <= high) if op2 == "<=" else (age < high)
        return left_ok and right_ok
    m_plus = _PLUS_RE.match(cleaned)
    if m_plus:
        return age >= int(m_plus.group(1))
    m = _CLAUSE_RE.match(cleaned)
    if not m:
        raise ValueError(f"Unsupported CMS age expression: {expr!r}")
    op, val = m.group(1), int(m.group(2))
    if op in ("=", "=="):
        return age == val
    if op == "!=":
        return age != val
    if op == "<":
        return age < val
    if op == "<=":
        return age <= val
    if op == ">":
        return age > val
    if op == ">=":
        return age >= val
    raise ValueError(f"Unsupported operator {op!r}")


def _normalize_cms_sex(sex: str | None) -> str | None:
    if not sex:
        return None
    s = str(sex).strip().lower()
    if s in ("1", "m", "male"):
        return "1"
    if s in ("2", "f", "female"):
        return "2"
    return None


def lookup_icd10_hccs(
    code: str,
    *,
    age: int | None = DEFAULT_CNA_AGE,
    sex: str | None = None,
) -> list[int]:
    """
    Return sorted unique CMS-HCC V28 payment CC/HCC numbers for an ICD-10-CM code.
    Returns [] if the code does not map to a V28 payment HCC under the edit rules.
    """
    norm = normalize_icd10(code)
    if not norm:
        return []

    tables = load_cms_v28_tables()
    cond_rows = tables["conditional_mappings"].get(norm)
    eff_age = DEFAULT_CNA_AGE if age is None else age
    cms_sex = _normalize_cms_sex(sex)

    if cond_rows is not None:
        matched: set[int] = set()
        for cc, mce_age, age_edit, sex_edit in cond_rows:
            if mce_age and not _evaluate_age_expr(mce_age, eff_age):
                continue
            if age_edit and not _evaluate_age_expr(age_edit, eff_age):
                continue
            if sex_edit and cms_sex is not None and sex_edit != cms_sex:
                continue
            matched.add(int(cc))
        return sorted(matched)

    return list(tables["icd10_to_hccs"].get(norm, []))


def get_hcc_info(hcc_num: int) -> dict[str, Any]:
    """Return official V28 label and CNA weight for a payment HCC number."""
    tables = load_cms_v28_tables()
    entry = tables["hcc_weights"].get(str(int(hcc_num)))
    if entry is None:
        raise KeyError(f"HCC {hcc_num} is not a payment HCC in CMS-HCC V28.")
    return {
        "hcc": int(hcc_num),
        "label": entry["label"],
        "cna_weight": float(entry["cna_weight"]),
    }


def resolve_v28_hierarchies(raw_ccs: Iterable[int]) -> dict[str, Any]:
    """
    Apply official CMS-HCC V28 CC recoding and disease hierarchies simultaneously.

    Matches CMS software/common/utils.py `map_ccs_to_hccs` and `transform.py` CC223 rule:
      1. CC223 (Heart Assist Device/Artificial Heart) is cleared unless at least one
         heart-failure/transplant CC in {221, 222, 224, 225, 226} is also present.
      2. Every active higher-ranked HCC zeroes out all of its secondary HCCs in
         V28_HCC_Hierarchies.csv based on the initial CC set.
    """
    tables = load_cms_v28_tables()
    valid_weights = tables["hcc_weights"]
    hierarchies = tables["hierarchies"]
    recode = tables["heart_assist_recode"]

    raw_set: set[int] = {int(c) for c in raw_ccs if str(int(c)) in valid_weights}
    init_set: set[int] = set(raw_set)

    target_cc = int(recode["target_cc"])
    required_any = {int(c) for c in recode["requires_any_cc"]}
    recoded_out: list[int] = []
    if target_cc in init_set and not (init_set & required_any):
        init_set.remove(target_cc)
        recoded_out.append(target_cc)

    trumped_by: dict[int, list[int]] = {}
    for dominant in sorted(init_set):
        for excluded in hierarchies.get(str(dominant), []):
            excluded_int = int(excluded)
            if excluded_int in init_set:
                trumped_by.setdefault(excluded_int, []).append(dominant)

    active_hccs = sorted(c for c in init_set if c not in trumped_by)
    return {
        "raw_hccs": sorted(raw_set),
        "recoded_out_hccs": recoded_out,
        "active_hccs": active_hccs,
        "trumped_by": trumped_by,
    }


def apply_v28_hierarchies(raw_ccs: Iterable[int]) -> list[int]:
    """Return sorted active V28 payment HCCs after hierarchy exclusions."""
    return resolve_v28_hierarchies(raw_ccs)["active_hccs"]


def compute_raf_from_hccs(raw_ccs: Iterable[int]) -> float:
    """Compute hierarchy-adjusted CMS-HCC V28 CNA disease RAF score from raw CCs."""
    tables = load_cms_v28_tables()
    weights = tables["hcc_weights"]
    active = apply_v28_hierarchies(raw_ccs)
    total = sum(float(weights[str(hcc)]["cna_weight"]) for hcc in active)
    return round(total, 3)


def compute_raf(
    icd10_codes: list[str],
    *,
    age: int | None = DEFAULT_CNA_AGE,
    sex: str | None = None,
) -> float:
    """
    Compute the hierarchy-adjusted CMS-HCC V28 (CNA) disease RAF score for a list
    of ICD-10-CM diagnosis codes.
    """
    raw_ccs: list[int] = []
    for code in icd10_codes:
        raw_ccs.extend(lookup_icd10_hccs(code, age=age, sex=sex))
    return compute_raf_from_hccs(raw_ccs)


def compute_marginal_raf_delta(
    existing_codes: list[str],
    candidate_code: str,
    *,
    age: int | None = DEFAULT_CNA_AGE,
    sex: str | None = None,
) -> dict[str, Any]:
    """
    Compute exact marginal CMS-HCC V28 (CNA) RAF delta for adding candidate_code:
      RAF(active_HCCs U {candidate_HCC} after hierarchy) - RAF(active_HCCs after hierarchy)
    """
    baseline_raw: list[int] = []
    for code in existing_codes:
        baseline_raw.extend(lookup_icd10_hccs(code, age=age, sex=sex))

    baseline_res = resolve_v28_hierarchies(baseline_raw)
    baseline_active = baseline_res["active_hccs"]
    baseline_raf = compute_raf_from_hccs(baseline_active)

    cand_hccs = lookup_icd10_hccs(candidate_code, age=age, sex=sex)
    combined_res = resolve_v28_hierarchies([*baseline_active, *cand_hccs])
    projected_active = combined_res["active_hccs"]
    projected_raf = compute_raf_from_hccs(projected_active)
    raf_delta = round(projected_raf - baseline_raf, 3)

    newly_trumped: dict[int, list[int]] = {
        hcc: doms
        for hcc, doms in combined_res["trumped_by"].items()
        if hcc in baseline_active
    }
    candidate_trumped_by_existing: dict[int, list[int]] = {
        hcc: doms
        for hcc, doms in combined_res["trumped_by"].items()
        if hcc in cand_hccs and hcc not in baseline_active
    }

    tables = load_cms_v28_tables()
    cand_labels = [tables["hcc_weights"][str(h)]["label"] for h in cand_hccs]

    return {
        "candidate_icd10": format_icd10(candidate_code),
        "candidate_hccs": cand_hccs,
        "candidate_hcc_labels": cand_labels,
        "baseline_active_hccs": baseline_active,
        "projected_active_hccs": projected_active,
        "newly_trumped_hccs": newly_trumped,
        "candidate_trumped_by_existing": candidate_trumped_by_existing,
        "baseline_raf": baseline_raf,
        "projected_raf": projected_raf,
        "raf_delta": raf_delta,
    }


def _build_common_hcc_map() -> dict[str, dict[str, Any]]:
    """
    Build a convenience dictionary of common clinical ICD-10 codes derived
    strictly from the official CMS-HCC V28 tables (never hardcoded weights).
    """
    common_codes = [
        "E11.9", "E11.40", "E11.41", "E11.42", "E11.51", "E11.65",
        "I50.9", "I50.22", "I50.32",
        "N18.30", "N18.31", "N18.32", "N18.4", "N18.5",
        "J44.0", "J44.1", "J44.9",
        "F33.1", "F33.2", "F32.1", "F32.2",
        "E66.01", "I48.91", "G40.909",
        # Non-payment / V28-dropped codes included with hcc=0, raf=0.0 for clarity
        "I10", "Z87.39", "F32.9", "F33.0",
    ]
    tables = load_cms_v28_tables()
    out: dict[str, dict[str, Any]] = {}
    for dotted in common_codes:
        hccs = lookup_icd10_hccs(dotted)
        if hccs:
            primary = hccs[0]
            active = apply_v28_hierarchies(hccs)
            weight = round(
                sum(float(tables["hcc_weights"][str(h)]["cna_weight"]) for h in active),
                3,
            )
            label = tables["hcc_weights"][str(primary)]["label"]
            out[dotted] = {
                "hcc": primary,
                "hccs": hccs,
                "label": label,
                "raf": weight,
            }
        else:
            out[dotted] = {
                "hcc": 0,
                "hccs": [],
                "label": "Non-payment code in CMS-HCC V28",
                "raf": 0.0,
            }
    return out


HCC_MAP: dict[str, dict[str, Any]] = _build_common_hcc_map()


def _infer_patient_age(birth_date: str | None, ref_date: _dt.date | None = None) -> int | None:
    if not birth_date:
        return None
    try:
        dob = _dt.date.fromisoformat(birth_date[:10])
    except ValueError:
        return None
    today = ref_date or _dt.date.today()
    years = today.year - dob.year
    if (today.month, today.day) < (dob.month, dob.day):
        years -= 1
    return max(years, 0)


def _is_active_fhir_condition(cond: dict[str, Any]) -> bool:
    clinical_codings = cond.get("clinicalStatus", {}).get("coding", [])
    for c in clinical_codings:
        status_code = (c.get("code") or "").strip().lower()
        if status_code in {"inactive", "resolved", "remission", "entered-in-error"}:
            return False
    ver_codings = cond.get("verificationStatus", {}).get("coding", [])
    for c in ver_codings:
        ver_code = (c.get("code") or "").strip().lower()
        if ver_code in {"refuted", "entered-in-error"}:
            return False
    return True


def audit_hcc_gaps(
    fhir_context: dict[str, Any],
    *,
    run_reviewer: bool = True,
    proposed_candidates: list[Any] | None = None,
    reviewer_model: Any | None = None,
) -> dict[str, Any]:
    """
    Deterministic FHIR R4 data extraction, official CMS-HCC V28 (CNA) baseline
    scoring, and in-repo evidence-gated review.
    """
    patient = fhir_context.get("patient", {})
    conditions = fhir_context.get("conditions", [])
    clinical_notes = fhir_context.get("clinical_notes", [])

    patient_age = _infer_patient_age(patient.get("birthDate"))
    eff_age = DEFAULT_CNA_AGE if patient_age is None else patient_age
    patient_sex = patient.get("gender")

    tables = load_cms_v28_tables()
    weights = tables["hcc_weights"]

    existing_codes: list[str] = []
    coded_conditions_detail: list[dict[str, Any]] = []
    all_raw_ccs: list[int] = []

    for cond in conditions:
        if not _is_active_fhir_condition(cond):
            continue
        coding = cond.get("code", {}).get("coding", [])
        for code_entry in coding:
            raw_code = (code_entry.get("code") or "").strip()
            if not raw_code:
                continue
            formatted_code = format_icd10(raw_code)
            existing_codes.append(formatted_code)
            mapped_hccs = lookup_icd10_hccs(formatted_code, age=eff_age, sex=patient_sex)
            all_raw_ccs.extend(mapped_hccs)

            primary_hcc = mapped_hccs[0] if mapped_hccs else None
            active_for_code = apply_v28_hierarchies(mapped_hccs)
            code_weight = round(
                sum(float(weights[str(h)]["cna_weight"]) for h in active_for_code),
                3,
            )
            default_label = (
                weights[str(primary_hcc)]["label"]
                if primary_hcc is not None
                else "Not mapped to a CMS-HCC V28 payment category"
            )
            coded_conditions_detail.append({
                "condition_id": cond.get("id", ""),
                "icd10": formatted_code,
                "description": code_entry.get("display") or cond.get("code", {}).get("text") or default_label,
                "hcc_code": primary_hcc,
                "hcc_codes": mapped_hccs,
                "raf_weight": code_weight,
                "in_hcc_v28": bool(mapped_hccs),
            })

    baseline_hierarchy = resolve_v28_hierarchies(all_raw_ccs)
    active_hccs = baseline_hierarchy["active_hccs"]
    current_raf = compute_raf_from_hccs(active_hccs)

    notes_parts: list[str] = []
    for n in clinical_notes:
        note_id = n.get("id", "note")
        note_type = n.get("type", {}).get("text", "Note")
        note_date = n.get("date", "")
        author_list = n.get("author", [])
        author = author_list[0].get("display", "Unknown") if author_list else "Unknown"
        content_text = ""
        contents = n.get("content", [])
        if contents:
            content_text = contents[0].get("attachment", {}).get("data", "")
        if content_text:
            notes_parts.append(
                f"[DocumentReference/{note_id} | {note_type} | {note_date} | {author}]\n{content_text}"
            )

    clinical_notes_text = "\n\n---\n\n".join(notes_parts) or "(No clinical notes available)"

    hcc_reference_v28 = {
        code: {
            "hcc": entry["hcc"],
            "label": entry["label"],
            "raf": entry["raf"],
        }
        for code, entry in HCC_MAP.items()
        if entry["hcc"] > 0
    }

    patient_id = patient.get("id", "unknown")
    patient_name = "Unknown"
    if patient.get("name") and len(patient["name"]) > 0:
        name_obj = patient["name"][0]
        if "text" in name_obj and name_obj["text"]:
            patient_name = name_obj["text"]
        elif "family" in name_obj and "given" in name_obj and name_obj["given"]:
            patient_name = f"{name_obj['given'][0]} {name_obj['family']}"
        elif "family" in name_obj:
            patient_name = name_obj["family"]

    eligible_gaps: list[dict[str, Any]] = []
    refused_candidates: list[dict[str, Any]] = []
    projected_raf = current_raf
    projected_active_hccs = list(active_hccs)

    if run_reviewer:
        from src.reviewer import review_patient_chart

        review_out = review_patient_chart(
            fhir_context,
            proposed_candidates=proposed_candidates,
            reviewer_model=reviewer_model,
        )
        eligible_gaps = review_out["eligible_candidates"]
        refused_candidates = review_out["refused_candidates"]
        projected_raf = review_out["projected_raf"]
        projected_active_hccs = review_out["projected_active_hccs"]

    raf_delta = round(projected_raf - current_raf, 3)
    hcc_coded_count = sum(1 for c in coded_conditions_detail if c["in_hcc_v28"])

    audit_summary = (
        f"Patient {patient_name} ({patient_id}) has {len(existing_codes)} active coded condition(s), "
        f"{hcc_coded_count} mapped to CMS-HCC V28 (active HCCs: {active_hccs or 'none'}, "
        f"baseline CNA disease RAF: {current_raf:.3f}). "
        f"Reviewed {len(notes_parts)} clinical note(s): "
        f"{len(eligible_gaps)} eligible finding(s), {len(refused_candidates)} refused candidate(s), "
        f"projected CNA disease RAF: {projected_raf:.3f} (delta {raf_delta:+.3f})."
    )

    return {
        "disclaimer": NON_CLINICAL_DISCLAIMER,
        "v28_model": {
            "model": tables["metadata"]["model"],
            "payment_year": tables["metadata"]["payment_year"],
            "segment": tables["metadata"]["segment"],
            "cms_zip_url": tables["metadata"]["cms_zip_url"],
            "cms_zip_sha256": tables["metadata"]["cms_zip_sha256"],
        },
        "patient_id": patient_id,
        "patient_name": patient_name,
        "current_raf": current_raf,
        "projected_raf": projected_raf,
        "raf_delta": raf_delta,
        "active_hccs": active_hccs,
        "trumped_hccs": baseline_hierarchy["trumped_by"],
        "projected_active_hccs": projected_active_hccs,
        "existing_codes": existing_codes,
        "coded_conditions_detail": coded_conditions_detail,
        "clinical_notes_text": clinical_notes_text,
        "note_count": len(notes_parts),
        "hcc_reference_v28": hcc_reference_v28,
        "gaps": eligible_gaps,
        "gap_count": len(eligible_gaps),
        "refused_candidates": refused_candidates,
        "refused_count": len(refused_candidates),
        "audit_summary": audit_summary,
    }


def format_5ts(audit: dict[str, Any]) -> dict[str, Any]:
    """
    Format structured coding-completeness audit deliverables strictly in official
    CMS-HCC V28 RAF terms (no revenue projections or dollar assumptions).
    """
    patient_name = audit.get("patient_name", "Unknown Patient")
    patient_id = audit.get("patient_id", "?")
    current_raf = float(audit.get("current_raf", 0.0))
    projected_raf = float(audit.get("projected_raf", current_raf))
    raf_delta = float(audit.get("raf_delta", round(projected_raf - current_raf, 3)))
    gaps = audit.get("gaps", [])
    refused = audit.get("refused_candidates", [])

    gap_rows: list[str] = []
    for g in sorted(gaps, key=lambda x: float(x.get("raf_delta", 0.0)), reverse=True):
        gap_rows.append(
            f"| {patient_name} | `{g.get('suspected_icd10', '?')}` "
            f"| {g.get('description', '?')[:48]} "
            f"| HCC {g.get('suspected_hcc', '?')} "
            f"| {g.get('status', 'ELIGIBLE')} "
            f"| {float(g.get('raf_delta', 0.0)):+.3f} "
            f"| {g.get('hierarchy_note', 'None')} |"
        )

    table = (
        "## CMS-HCC V28 Coding Audit Scorecard\n\n"
        f"> {NON_CLINICAL_DISCLAIMER}\n\n"
        f"**Patient:** {patient_name} | **ID:** `{patient_id}`\n"
        f"**Baseline V28 CNA Disease RAF:** `{current_raf:.3f}` -> "
        f"**Projected RAF:** `{projected_raf:.3f}` (**Delta:** `{raf_delta:+.3f}`)\n"
    )
    if gaps:
        table += (
            "\n| Patient | Candidate ICD-10 | Condition | V28 HCC | Gate Status | Marginal RAF Delta | Hierarchy Resolution |\n"
            "|---|---|---|---|---|---|---|\n"
            + "\n".join(gap_rows)
        )
    else:
        table += "\nNo eligible uncoded V28 conditions passed deterministic clinical evidence checks.\n"

    if refused:
        refused_rows = [
            f"- `{r.get('suspected_icd10', '?')}` ({r.get('description', '?')}): "
            f"**REFUSED** — {', '.join(r.get('refusal_reasons', []))}"
            for r in refused
        ]
        table += "\n\n### Refused Candidates\n" + "\n".join(refused_rows)

    if gaps:
        top_gap = gaps[0]
        evidence = top_gap.get("evidence_quote", "documented in clinical notes")
        rationale = top_gap.get("clinical_rationale", "")
        icd10 = top_gap.get("suspected_icd10", "?")
        desc = top_gap.get("description", "?")
        source_id = top_gap.get("source_resource_id", "DocumentReference")
        template = (
            "## Documentation Clarification Draft (Research Prototype)\n\n"
            f"**Patient:** {patient_name} (`{patient_id}`)\n"
            f"**Source Resource:** `{source_id}`\n"
            f"**Quoted Span:** \"{evidence[:240]}\"\n"
            f"**Candidate ICD-10-CM:** `{icd10}` ({desc})\n"
            f"**Evidence Gate Rationale:** {rationale}\n"
            f"**CMS-HCC V28 Marginal RAF Delta:** `{float(top_gap.get('raf_delta', 0.0)):+.3f}`\n"
        )
    else:
        template = (
            "## Documentation Clarification Draft (Research Prototype)\n\n"
            f"**Patient:** {patient_name} (`{patient_id}`)\n"
            "No documentation clarification generated because zero uncoded candidates "
            "passed the deterministic evidence gate."
        )

    task = {
        "type": "CodingCompletenessReview",
        "disclaimer": NON_CLINICAL_DISCLAIMER,
        "title": f"CMS-HCC V28 Chart Completeness Review — {patient_name}",
        "patient_id": patient_id,
        "patient_name": patient_name,
        "priority": "HIGH" if raf_delta >= 0.300 else "MEDIUM" if gaps else "LOW",
        "current_raf": current_raf,
        "projected_raf": projected_raf,
        "raf_delta": raf_delta,
        "gap_count": len(gaps),
        "refused_count": len(refused),
        "gaps_summary": [
            {
                "icd10": g.get("suspected_icd10"),
                "hcc": g.get("suspected_hcc"),
                "description": g.get("description"),
                "status": g.get("status"),
                "raf_delta": g.get("raf_delta"),
                "source_resource_id": g.get("source_resource_id"),
            }
            for g in gaps
        ],
        "refused_summary": [
            {
                "icd10": r.get("suspected_icd10"),
                "reasons": r.get("refusal_reasons", []),
            }
            for r in refused
        ],
        "due_date": (_dt.date.today() + _dt.timedelta(days=14)).isoformat(),
        "status": "OPEN" if gaps else "NO_ACTION",
    }

    talk = (
        "## Audit Narrative\n\n"
        f"{audit.get('audit_summary', 'No summary available.')}"
    )

    return {
        "table": table,
        "template": template,
        "task": task,
        "talk": talk,
    }
