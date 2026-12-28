"""
Build or verify src/data/cms_v28.json from the official CMS-HCC V28 package.

Source:
  Centers for Medicare & Medicaid Services (CMS)
  2026 Midyear/Final Risk Adjustment Model Software (Python)
  Landing page:
    https://www.cms.gov/medicare/payment/medicare-advantage-rates-statistics/risk-adjustment/2026-model-software/icd-10-mappings
  Archive URL:
    https://www.cms.gov/files/zip/2026-midyear-final-model-software-python.zip

Usage:
  python scripts/build_cms_v28_tables.py
  python scripts/build_cms_v28_tables.py --input-zip path/to/2026-midyear-final-model-software-python.zip
  python scripts/build_cms_v28_tables.py --verify
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import sys
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

CMS_LANDING_PAGE_URL = (
    "https://www.cms.gov/medicare/payment/medicare-advantage-rates-statistics/"
    "risk-adjustment/2026-model-software/icd-10-mappings"
)
CMS_ZIP_URL = "https://www.cms.gov/files/zip/2026-midyear-final-model-software-python.zip"
EXPECTED_OUTER_SHA256 = "b47ed086d8a1cae0bf860526168ecffee07cb8d46766825a72fc21d57dbd47be"

INNER_PACKAGE_NAME = "CMS_HCC_v28_2026_T_package_v3.zip"
EXPECTED_INNER_SHA256 = "e550cc734f960e01c4b67c6cd3e98e872424c6d847c9f909b1c8ad856851f9a3"

INTERNAL_PREFIX = "software/CMS_HCC_v28/data/input/internal/"
EXPECTED_INTERNAL_SHA256: dict[str, str] = {
    "ICD10_CC_mappings_CMS_HCC_2026_v28.csv": "93307f974301b2a5d406ec6b095246e08601b54e346a4ad5fa5d82db59e1522e",
    "V28_CE_Relative_Factors.csv": "ed8b9fe9de9d743372821657f657da059bc91d9d42cfe1e47954680737d03049",
    "V28_Diagnosis_Categories.csv": "fc5b1ccb905e7a0aab19f56b6f0079a8627a8b0b3aef98c1bbc6413ce272d36a",
    "V28_HCC_Hierarchies.csv": "e572d4de6317aee0374e618e1dd4f56cb4114a8295ee0102a48b77e2b04121a3",
    "V28_Interactions.csv": "9187340bdd7352bff0c3fb19839f7141e722bd084c76487cf9a0e51576820147",
}

DEFAULT_OUTPUT_PATH = Path(__file__).resolve().parent.parent / "src" / "data" / "cms_v28.json"
DEFAULT_CNA_AGE = 68

_CLAUSE_RE = re.compile(r"^age\s*(<=|>=|==|=|<|>|!=)\s*(\d+)$")
_PLUS_RE = re.compile(r"^age\s*(\d+)\s*\+$")
_RANGE_RE = re.compile(r"^(\d+)\s*(<=|<)\s*age\s*(<=|<)\s*(\d+)$")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def evaluate_cms_age_condition(expr: str, age: int) -> bool:
    """Safely evaluate CMS age edit expressions without eval()."""
    cleaned = expr.strip().lower()
    if not cleaned:
        return True

    # CMS expressions may join clauses with 'and' / 'or'
    if " or " in cleaned:
        return any(evaluate_cms_age_condition(part, age) for part in cleaned.split(" or "))
    if " and " in cleaned:
        return all(evaluate_cms_age_condition(part, age) for part in cleaned.split(" and "))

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

    op, threshold_s = m.group(1), m.group(2)
    threshold = int(threshold_s)
    if op in ("=", "=="):
        return age == threshold
    if op == "!=":
        return age != threshold
    if op == "<":
        return age < threshold
    if op == "<=":
        return age <= threshold
    if op == ">":
        return age > threshold
    if op == ">=":
        return age >= threshold
    raise ValueError(f"Unsupported operator {op!r} in {expr!r}")


def _parse_hcc_num(token: str) -> int:
    cleaned = token.strip()
    if cleaned.upper().startswith("HCC"):
        cleaned = cleaned[3:]
    return int(float(cleaned))


def build_tables_from_zip_bytes(outer_bytes: bytes) -> dict[str, Any]:
    outer_sha = _sha256(outer_bytes)
    if outer_sha != EXPECTED_OUTER_SHA256:
        raise ValueError(
            f"Outer CMS ZIP SHA-256 mismatch: expected {EXPECTED_OUTER_SHA256}, got {outer_sha}"
        )

    with zipfile.ZipFile(io.BytesIO(outer_bytes)) as outer_zf:
        inner_bytes = outer_zf.read(INNER_PACKAGE_NAME)

    inner_sha = _sha256(inner_bytes)
    if inner_sha != EXPECTED_INNER_SHA256:
        raise ValueError(
            f"Inner V28 package SHA-256 mismatch: expected {EXPECTED_INNER_SHA256}, got {inner_sha}"
        )

    internal_texts: dict[str, str] = {}
    recorded_hashes: dict[str, str] = {}
    with zipfile.ZipFile(io.BytesIO(inner_bytes)) as inner_zf:
        for fname, expected_sha in EXPECTED_INTERNAL_SHA256.items():
            raw = inner_zf.read(INTERNAL_PREFIX + fname)
            actual_sha = _sha256(raw)
            if actual_sha != expected_sha:
                raise ValueError(
                    f"SHA-256 mismatch for {fname}: expected {expected_sha}, got {actual_sha}"
                )
            recorded_hashes[fname] = actual_sha
            internal_texts[fname] = raw.decode("utf-8-sig")

    # 1. Parse V28_HCC_Hierarchies.csv — canonical set of 115 payment HCCs + exclusions
    valid_payment_hccs: set[int] = set()
    hierarchies: dict[str, list[int]] = {}
    for row in csv.DictReader(io.StringIO(internal_texts["V28_HCC_Hierarchies.csv"])):
        raw_hcc = (row.get("HCC") or "").strip()
        if not raw_hcc:
            continue
        hcc_num = _parse_hcc_num(raw_hcc)
        valid_payment_hccs.add(hcc_num)
        exclusions: list[int] = []
        for col, val in row.items():
            if col == "HCC" or not val or not val.strip():
                continue
            exclusions.append(_parse_hcc_num(val))
        if exclusions:
            hierarchies[str(hcc_num)] = exclusions

    # 2. Parse V28_CE_Relative_Factors.csv — extract COMMUNITY_NA (CNA) weights + labels
    hcc_weights: dict[str, dict[str, Any]] = {}
    demographic_cna_factors: dict[str, float] = {}
    interaction_cna_factors: dict[str, float] = {}
    payment_hcc_count_cna_factors: dict[str, float] = {}

    for row in csv.DictReader(io.StringIO(internal_texts["V28_CE_Relative_Factors.csv"])):
        var = (row.get("Variable") or "").strip()
        if not var:
            continue
        label = (row.get("Label") or "").strip()
        cna_raw = (row.get("COMMUNITY_NA") or "").strip()
        cna_val = round(float(cna_raw), 3) if cna_raw != "" else None

        if re.fullmatch(r"HCC\d+", var):
            hcc_num = _parse_hcc_num(var)
            if cna_val is None:
                raise ValueError(f"Missing COMMUNITY_NA weight for payment {var}")
            hcc_weights[str(hcc_num)] = {
                "label": label,
                "cna_weight": cna_val,
            }
        elif re.fullmatch(r"D(\d+|10P)", var):
            if cna_val is not None:
                payment_hcc_count_cna_factors[var] = cna_val
        elif var.endswith("_V28"):
            if cna_val is not None:
                interaction_cna_factors[var] = cna_val
        else:
            if cna_val is not None:
                demographic_cna_factors[var] = cna_val

    if set(int(k) for k in hcc_weights) != valid_payment_hccs:
        raise ValueError("Mismatch between payment HCCs in hierarchies and relative factors")

    # 3. Parse V28_Diagnosis_Categories.csv & V28_Interactions.csv
    diagnosis_categories: dict[str, list[int]] = {}
    for row in csv.DictReader(io.StringIO(internal_texts["V28_Diagnosis_Categories.csv"])):
        cat = (row.get("diag_category") or "").strip()
        if not cat:
            continue
        members = [
            _parse_hcc_num(v)
            for k, v in row.items()
            if k != "diag_category" and v and v.strip()
        ]
        diagnosis_categories[cat] = members

    interactions: list[dict[str, str]] = []
    for row in csv.DictReader(io.StringIO(internal_texts["V28_Interactions.csv"])):
        name = (row.get("interaction") or "").strip()
        v1 = (row.get("var_1") or "").strip()
        v2 = (row.get("var_2") or "").strip()
        if name and v1 and v2 and name in interaction_cna_factors:
            interactions.append({"name": name, "var_1": v1, "var_2": v2})

    # 4. Parse ICD10_CC_mappings_CMS_HCC_2026_v28.csv
    raw_rows_by_icd10: dict[str, list[tuple[int, str, str, str]]] = {}
    for row in csv.DictReader(io.StringIO(internal_texts["ICD10_CC_mappings_CMS_HCC_2026_v28.csv"])):
        icd10 = (row.get("ICD10") or "").strip().upper().replace(".", "")
        cc_raw = (row.get("CC") or "").strip()
        if not icd10 or not cc_raw:
            continue
        cc_num = int(float(cc_raw))
        if cc_num not in valid_payment_hccs:
            continue
        mce_age = (row.get("MCE_AGE_CONDITION") or "").strip()
        age_edit = (row.get("AGE_EDIT_CONDITION") or "").strip()
        sex_edit = (row.get("SEX_EDIT_CONDITION") or "").strip()
        if sex_edit:
            sex_edit = str(int(float(sex_edit)))  # "1" = male, "2" = female

        # Validate age expressions at build time so no malformed expression slips in
        if mce_age:
            evaluate_cms_age_condition(mce_age, DEFAULT_CNA_AGE)
        if age_edit:
            evaluate_cms_age_condition(age_edit, DEFAULT_CNA_AGE)

        raw_rows_by_icd10.setdefault(icd10, []).append((cc_num, mce_age, age_edit, sex_edit))

    icd10_to_hccs: dict[str, list[int]] = {}
    conditional_mappings: dict[str, list[list[Any]]] = {}

    for icd10 in sorted(raw_rows_by_icd10):
        entries = raw_rows_by_icd10[icd10]
        has_conditions = any(mce or age_e or sex_e for _, mce, age_e, sex_e in entries)
        if has_conditions:
            conditional_mappings[icd10] = [
                [cc, mce, age_e, sex_e] for cc, mce, age_e, sex_e in entries
            ]

        # Default CNA Aged (age=68) mapping when patient sex is unspecified
        cna_ccs: set[int] = set()
        for cc, mce, age_e, _sex_e in entries:
            if mce and not evaluate_cms_age_condition(mce, DEFAULT_CNA_AGE):
                continue
            if age_e and not evaluate_cms_age_condition(age_e, DEFAULT_CNA_AGE):
                continue
            cna_ccs.add(cc)
        if cna_ccs:
            icd10_to_hccs[icd10] = sorted(cna_ccs)

    return {
        "metadata": {
            "model": "CMS-HCC V28",
            "payment_year": 2026,
            "release": "2026 Midyear/Final Model Software (Python)",
            "segment": "CNA",
            "segment_column": "COMMUNITY_NA",
            "segment_description": "Community, NonDual, Aged",
            "cms_landing_page_url": CMS_LANDING_PAGE_URL,
            "cms_zip_url": CMS_ZIP_URL,
            "cms_zip_sha256": outer_sha,
            "inner_package_name": INNER_PACKAGE_NAME,
            "inner_package_sha256": inner_sha,
            "source_files": recorded_hashes,
            "payment_hcc_count": len(hcc_weights),
            "mapped_icd10_count": len(icd10_to_hccs),
            "total_icd10_with_conditional_edits": len(conditional_mappings),
        },
        "heart_assist_recode": {
            "target_cc": 223,
            "requires_any_cc": [221, 222, 224, 225, 226],
        },
        "hcc_weights": dict(sorted(hcc_weights.items(), key=lambda kv: int(kv[0]))),
        "hierarchies": dict(sorted(hierarchies.items(), key=lambda kv: int(kv[0]))),
        "diagnosis_categories": diagnosis_categories,
        "interactions": interactions,
        "interaction_cna_factors": interaction_cna_factors,
        "payment_hcc_count_cna_factors": payment_hcc_count_cna_factors,
        "demographic_cna_factors": demographic_cna_factors,
        "icd10_to_hccs": icd10_to_hccs,
        "conditional_mappings": conditional_mappings,
    }


def verify_tables_file(path: Path = DEFAULT_OUTPUT_PATH) -> dict[str, Any]:
    """Offline integrity and invariant check for src/data/cms_v28.json."""
    if not path.exists():
        raise FileNotFoundError(f"CMS V28 table file missing: {path}")

    data = json.loads(path.read_text(encoding="utf-8"))
    meta = data.get("metadata", {})
    if meta.get("model") != "CMS-HCC V28":
        raise ValueError(f"Unexpected model: {meta.get('model')!r}")
    if meta.get("payment_year") != 2026:
        raise ValueError(f"Unexpected payment_year: {meta.get('payment_year')!r}")
    if meta.get("segment") != "CNA" or meta.get("segment_column") != "COMMUNITY_NA":
        raise ValueError("Expected segment CNA / COMMUNITY_NA")
    if meta.get("cms_zip_url") != CMS_ZIP_URL:
        raise ValueError("Unexpected cms_zip_url")
    if meta.get("cms_zip_sha256") != EXPECTED_OUTER_SHA256:
        raise ValueError("Outer ZIP SHA-256 metadata mismatch")
    if meta.get("inner_package_sha256") != EXPECTED_INNER_SHA256:
        raise ValueError("Inner package SHA-256 metadata mismatch")
    if meta.get("source_files") != EXPECTED_INTERNAL_SHA256:
        raise ValueError("Source CSV SHA-256 digest map mismatch")

    weights = data.get("hcc_weights", {})
    if len(weights) != 115:
        raise ValueError(f"Expected 115 V28 payment HCCs, found {len(weights)}")

    # Verify flagship CMS V28 diabetes uniformity + hierarchy invariants
    for hcc_id in ("36", "37", "38"):
        w = weights[hcc_id]["cna_weight"]
        if w != 0.166:
            raise ValueError(f"Expected V28 HCC {hcc_id} CNA weight 0.166, got {w}")

    hier = data.get("hierarchies", {})
    if hier.get("35") != [36, 37, 38] or hier.get("36") != [37, 38] or hier.get("37") != [38]:
        raise ValueError("Diabetes hierarchy (35 > 36 > 37 > 38) corrupted")
    if hier.get("326") != [327, 328, 329]:
        raise ValueError("CKD hierarchy (326 > 327 > 328 > 329) corrupted")

    mappings = data.get("icd10_to_hccs", {})
    if len(mappings) < 7000:
        raise ValueError(f"Too few V28 ICD-10 mappings: {len(mappings)}")
    if mappings.get("E119") != [38] or mappings.get("E1140") != [37]:
        raise ValueError("Diabetes ICD-10 crosswalk corrupted")
    if mappings.get("N184") != [327] or mappings.get("J441") != [280]:
        raise ValueError("CKD/COPD ICD-10 crosswalk corrupted")
    for non_v28 in ("I10", "F329", "F330", "N183"):
        if non_v28 in mappings:
            raise ValueError(f"Non-V28 code {non_v28} must not appear in V28 payment mappings")

    return data


def main() -> int:
    parser = argparse.ArgumentParser(description="Build or verify official CMS-HCC V28 tables.")
    parser.add_argument(
        "--input-zip",
        type=Path,
        default=None,
        help="Optional local path to 2026-midyear-final-model-software-python.zip",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help="Output JSON path (defaults to src/data/cms_v28.json)",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Verify existing src/data/cms_v28.json offline without network access",
    )
    args = parser.parse_args()

    if args.verify:
        data = verify_tables_file(args.output)
        meta = data["metadata"]
        print(
            f"Verified stored table {args.output.name} (offline check of committed JSON only): "
            f"{meta['model']} ({meta['payment_year']} {meta['segment']}), "
            f"{meta['payment_hcc_count']} payment HCCs, "
            f"{meta['mapped_icd10_count']} CNA ICD-10 mappings, "
            f"recorded ZIP SHA-256={meta['cms_zip_sha256']}"
        )
        return 0

    if args.input_zip is not None:
        outer_bytes = args.input_zip.read_bytes()
        source_desc = str(args.input_zip)
    else:
        with urllib.request.urlopen(CMS_ZIP_URL, timeout=60) as resp:
            outer_bytes = resp.read()
        source_desc = CMS_ZIP_URL

    actual_outer_sha = _sha256(outer_bytes)
    print(f"Downloaded {source_desc} ({len(outer_bytes)} bytes)")
    print(
        f"Outer ZIP SHA-256 : {actual_outer_sha} "
        f"(expected {EXPECTED_OUTER_SHA256} — "
        f"{'MATCH' if actual_outer_sha == EXPECTED_OUTER_SHA256 else 'MISMATCH'})"
    )
    payload = build_tables_from_zip_bytes(outer_bytes)
    actual_inner_sha = payload["metadata"]["inner_package_sha256"]
    print(
        f"Inner ZIP SHA-256 : {actual_inner_sha} "
        f"(expected {EXPECTED_INNER_SHA256} — "
        f"{'MATCH' if actual_inner_sha == EXPECTED_INNER_SHA256 else 'MISMATCH'})"
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    verify_tables_file(args.output)
    meta = payload["metadata"]
    print(
        f"Wrote {args.output.name}: {meta['payment_hcc_count']} payment HCCs, "
        f"{meta['mapped_icd10_count']} CNA ICD-10 mappings "
        f"(all {len(EXPECTED_INTERNAL_SHA256)} internal CSV SHA-256 digests matched)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
