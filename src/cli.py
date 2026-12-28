"""
Offline/CLI entry point for CMS-HCC V28 coding-completeness chart audits.

Usage:
    python -m src.cli --sample-fixtures
    python -m src.cli --sample-fixtures --patient-id tamara-williams-001
    python -m src.cli --sample-fixtures --json
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from src.fixtures import get_sample_fhir_bundles
from src.hcc_engine import NON_CLINICAL_DISCLAIMER, audit_hcc_gaps, get_v28_metadata


def run_sample_fixture_audit(patient_id: str | None = None) -> list[dict[str, Any]]:
    bundles = get_sample_fhir_bundles()
    if patient_id is not None:
        if patient_id not in bundles:
            raise KeyError(
                f"Patient '{patient_id}' not found in sample_fixture bundles "
                f"({sorted(bundles)})."
            )
        selected = {patient_id: bundles[patient_id]}
    else:
        selected = bundles

    results: list[dict[str, Any]] = []
    for _pid, bundle in selected.items():
        audit = audit_hcc_gaps(bundle, run_reviewer=True)
        audit["source"] = "sample_fixture"
        results.append(audit)
    return results


def _print_human_report(results: list[dict[str, Any]]) -> None:
    meta = get_v28_metadata()
    print("=" * 78)
    print("FIRE — CMS-HCC V28 Coding-Completeness Audit (Offline Sample Fixtures)")
    print(f"Notice: {NON_CLINICAL_DISCLAIMER}")
    print(
        f"Model : {meta['model']} | Year: {meta['payment_year']} | "
        f"Segment: {meta['segment']} ({meta['segment_description']})"
    )
    print(f"Source: {meta['cms_zip_url']}")
    print(f"SHA256: {meta['cms_zip_sha256']}")
    print("Data  : Synthetic sample FHIR R4 fixtures (source=sample_fixture)")
    print("=" * 78)

    for res in results:
        print(
            f"\nPatient: {res['patient_name']} (id={res['patient_id']}, source={res['source']})"
        )
        print(
            f"  Coded ICD-10 : {', '.join(res['existing_codes']) or 'none'} "
            f"-> Active V28 HCCs: {res['active_hccs']}"
        )
        print(
            f"  Baseline RAF : {res['current_raf']:.3f} | "
            f"Projected RAF: {res['projected_raf']:.3f} | "
            f"Marginal Delta: {res['raf_delta']:+.3f}"
        )
        for g in res["gaps"]:
            print(
                f"  [ELIGIBLE] {g['suspected_icd10']} (HCC {g['suspected_hcc']}) "
                f"delta={g['raf_delta']:+.3f} — {g['description']}"
            )
            print(f"             Hierarchy: {g['hierarchy_note']}")
            print(
                f"             Evidence ({g['source_resource_id']}): "
                f"\"{g['evidence_quote'][:110]}\""
            )
        for r in res["refused_candidates"]:
            reasons = ", ".join(r["refusal_reasons"])
            print(
                f"  [REFUSED ] {r['suspected_icd10']} — {r['description']} "
                f"(reasons: {reasons})"
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run CMS-HCC V28 coding-completeness audits on sample FHIR R4 fixtures."
    )
    parser.add_argument(
        "--sample-fixtures",
        action="store_true",
        help="Run offline against synthetic sample_fixture FHIR R4 patient charts.",
    )
    parser.add_argument(
        "--patient-id",
        type=str,
        default=None,
        help="Audit a single patient ID (returns error exit 1 if unknown).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output.",
    )
    args = parser.parse_args(argv)

    if not args.sample_fixtures:
        parser.error("Pass --sample-fixtures for offline fixture audit (or run src.server for HTTP/MCP).")

    try:
        results = run_sample_fixture_audit(patient_id=args.patient_id)
    except KeyError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        _print_human_report(results)
    return 0


if __name__ == "__main__":
    sys.exit(main())
