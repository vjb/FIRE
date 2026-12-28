"""
FastAPI + FastMCP server for CMS-HCC V28 coding-completeness auditing.

Research prototype for Medicare Advantage coding-completeness auditing —
not for clinical use, medical advice, or billing submission.
"""
from __future__ import annotations

import asyncio
import base64
import contextvars
import json
import logging
import os
from contextlib import asynccontextmanager
from typing import Any, Optional

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from src.database import get_session, init_db
from src.fixtures import get_sample_fhir_bundles
from src.hcc_engine import NON_CLINICAL_DISCLAIMER, audit_hcc_gaps, format_5ts
from src.models import ClinicalNote, Condition, Patient
from src.security import (
    DEFAULT_PUBLIC_FHIR_URL,
    get_allowed_cors_origins,
    get_allowed_mcp_hosts,
    get_allowed_mcp_origins,
    should_forward_fhir_token,
    validate_fhir_base_url,
    validate_same_host_fhir_resource_url,
)

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)
logger = logging.getLogger("hcc-navigator")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting CMS-HCC V28 audit server...")
    init_db()
    yield
    logger.info("Shutting down CMS-HCC V28 audit server.")


app = FastAPI(
    title="FIRE — CMS-HCC V28 Coding Audit Server",
    description=NON_CLINICAL_DISCLAIMER,
    version="0.2.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_allowed_cors_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Accept", "X-FHIR-Server-URL", "X-FHIR-Access-Token", "X-Patient-ID"],
)


_fhir_ctx: contextvars.ContextVar[dict[str, str]] = contextvars.ContextVar(
    "fhir_ctx",
    default={
        "fhir_url": DEFAULT_PUBLIC_FHIR_URL,
        "fhir_token": "",
        "patient_id": "",
    },
)


class HCCNavigatorMiddleware:
    """
    Pure ASGI middleware (transparent to SSE streams) that captures SHARP/FHIR
    context headers and enforces outbound FHIR URL SSRF validation up front.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers", []))
        raw_fhir_url = headers.get(b"x-fhir-server-url", b"").decode("utf-8", "replace").strip()
        fhir_token = headers.get(b"x-fhir-access-token", b"").decode("utf-8", "replace").strip()
        patient_id = headers.get(b"x-patient-id", b"").decode("utf-8", "replace").strip()

        if raw_fhir_url:
            try:
                validated_url = validate_fhir_base_url(raw_fhir_url)
            except ValueError as exc:
                body = json.dumps({"detail": str(exc)}).encode("utf-8")
                await send({
                    "type": "http.response.start",
                    "status": 400,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode("ascii")),
                    ],
                })
                await send({"type": "http.response.body", "body": body})
                return
        else:
            validated_url = DEFAULT_PUBLIC_FHIR_URL

        # Never retain or forward caller bearer tokens for public or unauthenticated FHIR hosts
        effective_token = fhir_token if should_forward_fhir_token(validated_url) else ""

        ctx_token = _fhir_ctx.set({
            "fhir_url": validated_url,
            "fhir_token": effective_token,
            "patient_id": patient_id,
        })
        try:
            await self.app(scope, receive, send)
        finally:
            _fhir_ctx.reset(ctx_token)


app.add_middleware(HCCNavigatorMiddleware)


class AuditRequest(BaseModel):
    patient_id: str
    use_sample_fixtures: bool = True
    fhir_url: Optional[str] = None


def _get_patient_or_404(session, patient_id: str) -> Patient:
    """
    Look up an exact patient ID in the local sample fixture database.
    Never substitutes or aliases an unknown patient ID to another patient.
    """
    patient = session.query(Patient).filter_by(fhir_id=patient_id).first()
    if not patient:
        raise HTTPException(
            status_code=404,
            detail=f"Patient '{patient_id}' not found in sample_fixture store.",
        )
    return patient


def _build_fhir_context(patient: Patient, session) -> dict[str, Any]:
    """Build a FHIR R4 patient context dict from the local sample fixture database."""
    conditions = session.query(Condition).filter_by(patient_id=patient.id).all()
    notes = session.query(ClinicalNote).filter_by(patient_id=patient.id).all()
    sample_extra = get_sample_fhir_bundles().get(patient.fhir_id, {})

    return {
        "_source": "sample_fixture",
        "patient": {
            "resourceType": "Patient",
            "id": patient.fhir_id,
            "name": [{"use": "official", "text": patient.name}],
            "birthDate": patient.dob,
            "gender": patient.gender,
            "extension": [
                {
                    "url": "https://example.org/fhir/StructureDefinition/insurance-plan",
                    "valueString": patient.insurance_plan,
                }
            ],
        },
        "conditions": [
            {
                "resourceType": "Condition",
                "id": f"condition-{c.id}",
                "clinicalStatus": {"coding": [{"code": c.clinical_status}]},
                "code": {
                    "coding": [
                        {
                            "system": "http://hl7.org/fhir/sid/icd-10-cm",
                            "code": c.icd10_code,
                            "display": c.description,
                        }
                    ],
                    "text": c.description,
                },
            }
            for c in conditions
        ],
        "clinical_notes": [
            {
                "resourceType": "DocumentReference",
                "id": f"note-{n.id}",
                "type": {"text": n.note_type},
                "date": n.authored_date,
                "author": [{"display": n.author}],
                "content": [{"attachment": {"contentType": "text/plain", "data": n.content}}],
            }
            for n in notes
        ],
        "observations": list(sample_extra.get("observations", [])),
        "medications": list(sample_extra.get("medications", [])),
    }


def _build_outbound_fhir_headers(validated_base_url: str, fhir_token: Optional[str]) -> dict[str, str]:
    """
    Build outbound FHIR HTTP headers.
    Never attaches Authorization unless validated_base_url is an explicitly
    configured non-public authenticated FHIR host.
    """
    headers: dict[str, str] = {"Accept": "application/fhir+json"}
    if fhir_token and should_forward_fhir_token(validated_base_url):
        headers["Authorization"] = f"Bearer {fhir_token}"
    return headers


async def _fetch_fhir_patient_context(
    patient_id: str,
    fhir_url: str,
    fhir_token: Optional[str] = None,
    *,
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> Optional[dict[str, Any]]:
    """
    Fetch a patient's FHIR R4 chart (Patient, Condition, DocumentReference,
    Observation, MedicationRequest) from a validated FHIR R4 server.

    Raises ValueError if fhir_url fails SSRF / allowlist checks.
    Returns None when the patient is not found or the FHIR server returns non-200.
    """
    validated_base = validate_fhir_base_url(fhir_url)
    headers = _build_outbound_fhir_headers(validated_base, fhir_token)

    try:
        async with httpx.AsyncClient(timeout=15.0, transport=transport) as client:
            pr = await client.get(f"{validated_base}/Patient/{patient_id}", headers=headers)
            if pr.status_code != 200:
                logger.warning("FHIR Patient/%s returned %s", patient_id, pr.status_code)
                return None
            patient_res = pr.json()
            if patient_res.get("resourceType") != "Patient":
                return None

            cr = await client.get(
                f"{validated_base}/Condition",
                params={"subject": f"Patient/{patient_id}", "_count": "50", "clinical-status": "active"},
                headers=headers,
            )
            conditions_bundle = cr.json() if cr.status_code == 200 else {}
            conditions = [
                e["resource"]
                for e in conditions_bundle.get("entry", [])
                if e.get("resource", {}).get("resourceType") == "Condition"
            ]

            dr = await client.get(
                f"{validated_base}/DocumentReference",
                params={"subject": f"Patient/{patient_id}", "_count": "10"},
                headers=headers,
            )
            docs_bundle = dr.json() if dr.status_code == 200 else {}
            raw_docs = [
                e["resource"]
                for e in docs_bundle.get("entry", [])
                if e.get("resource", {}).get("resourceType") == "DocumentReference"
            ]

            clinical_notes = []
            for doc in raw_docs:
                note_text = ""
                for content_item in doc.get("content", []):
                    attachment = content_item.get("attachment", {})
                    if attachment.get("data"):
                        try:
                            note_text = base64.b64decode(attachment["data"]).decode("utf-8", errors="replace")
                        except Exception:
                            note_text = attachment["data"]
                    elif attachment.get("url"):
                        try:
                            safe_att_url = validate_same_host_fhir_resource_url(
                                attachment["url"],
                                validated_base,
                            )
                            note_r = await client.get(safe_att_url, headers=headers)
                            if note_r.status_code == 200:
                                note_text = note_r.text
                        except ValueError as exc:
                            logger.warning("Blocked unsafe DocumentReference attachment URL: %s", exc)
                        except Exception:
                            pass
                    if note_text:
                        break
                clinical_notes.append({
                    "resourceType": "DocumentReference",
                    "id": doc.get("id", ""),
                    "type": doc.get("type", {"text": "Clinical Note"}),
                    "date": doc.get("date", ""),
                    "author": doc.get("author", []),
                    "content": [{"attachment": {"contentType": "text/plain", "data": note_text}}],
                })

            observations: list[dict[str, Any]] = []
            obs_r = await client.get(
                f"{validated_base}/Observation",
                params={"subject": f"Patient/{patient_id}", "_count": "25"},
                headers=headers,
            )
            if obs_r.status_code == 200:
                observations = [
                    e["resource"]
                    for e in obs_r.json().get("entry", [])
                    if e.get("resource", {}).get("resourceType") == "Observation"
                ]

            medications: list[dict[str, Any]] = []
            med_r = await client.get(
                f"{validated_base}/MedicationRequest",
                params={"subject": f"Patient/{patient_id}", "_count": "25"},
                headers=headers,
            )
            if med_r.status_code == 200:
                medications = [
                    e["resource"]
                    for e in med_r.json().get("entry", [])
                    if e.get("resource", {}).get("resourceType") == "MedicationRequest"
                ]

            return {
                "patient": patient_res,
                "conditions": conditions,
                "clinical_notes": clinical_notes,
                "observations": observations,
                "medications": medications,
                "_source": "fhir",
                "_fhir_url": validated_base,
            }
    except httpx.HTTPError as exc:
        logger.warning("FHIR fetch failed for patient %s: %s", patient_id, exc)
        return None


@app.get("/health")
async def health_check():
    return {
        "status": "ok",
        "service": "FIRE CMS-HCC V28 Audit Server",
        "version": "0.2.0",
        "disclaimer": NON_CLINICAL_DISCLAIMER,
    }


@app.post("/tools/audit_hcc_opportunities")
async def tool_audit_hcc_opportunities(request: AuditRequest):
    """
    REST endpoint for single-patient CMS-HCC V28 coding-completeness audit.
    Returns 404 when the requested patient does not exist — never substitutes another patient.
    """
    if request.fhir_url is not None or not request.use_sample_fixtures:
        sharp = _fhir_ctx.get()
        target_url = request.fhir_url or sharp.get("fhir_url") or DEFAULT_PUBLIC_FHIR_URL
        try:
            validated_url = validate_fhir_base_url(target_url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        token = sharp.get("fhir_token", "")
        fhir_context = await _fetch_fhir_patient_context(request.patient_id, validated_url, token)
        if fhir_context is None:
            raise HTTPException(
                status_code=404,
                detail=f"Patient '{request.patient_id}' not found on FHIR server {validated_url}.",
            )
        result = await asyncio.to_thread(audit_hcc_gaps, fhir_context)
        result["source"] = "fhir"
        result["data_source"] = "fhir"
        result["fhir_server"] = validated_url
        return result

    session = get_session()
    try:
        patient = _get_patient_or_404(session, request.patient_id)
        fhir_context = _build_fhir_context(patient, session)
        result = await asyncio.to_thread(audit_hcc_gaps, fhir_context)
        result["source"] = "sample_fixture"
        result["data_source"] = "sample_fixture"
        return result
    finally:
        session.close()


try:
    from mcp.server.fastmcp import FastMCP
    from mcp.server.transport_security import TransportSecuritySettings

    mcp_server = FastMCP(
        name="hcc-risk-navigator",
        instructions=(
            "CMS-HCC V28 coding-completeness research audit server (not for clinical or billing use). "
            "Call audit_hcc_opportunities(patient_id) for single-patient evidence-gated V28 review, "
            "or audit_v28_cohort(patient_ids=...) for multi-patient cohort review."
        ),
    )
    mcp_server.settings.transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=get_allowed_mcp_hosts(),
        allowed_origins=get_allowed_mcp_origins(),
    )

    @mcp_server.tool()
    async def audit_hcc_opportunities(
        patient_id: str,
        use_sample_fixtures: bool = False,
    ) -> dict[str, Any]:
        """
        Audit a single patient's FHIR R4 chart against official CMS-HCC V28 (2026 CNA).

        Never substitutes a fallback patient when the requested patient_id is missing.
        Set use_sample_fixtures=True only to query local synthetic sample fixtures.
        """
        sharp = _fhir_ctx.get()
        effective_pid = (sharp.get("patient_id") or patient_id).strip()
        if not effective_pid:
            return {"error": "patient_id must not be empty.", "status_code": 400}

        if use_sample_fixtures:
            session = get_session()
            try:
                patient = session.query(Patient).filter_by(fhir_id=effective_pid).first()
                if patient is None:
                    return {
                        "error": f"Patient '{effective_pid}' not found in sample_fixture store.",
                        "status_code": 404,
                        "patient_id": effective_pid,
                        "source": "sample_fixture",
                    }
                fhir_context = _build_fhir_context(patient, session)
            finally:
                session.close()

            result = await asyncio.to_thread(audit_hcc_gaps, fhir_context)
            five_ts = format_5ts(result)
            result["source"] = "sample_fixture"
            result["data_source"] = "sample_fixture"
            return {**result, "deliverables": five_ts}

        raw_url = sharp.get("fhir_url") or DEFAULT_PUBLIC_FHIR_URL
        try:
            validated_url = validate_fhir_base_url(raw_url)
        except ValueError as exc:
            return {"error": str(exc), "status_code": 400, "patient_id": effective_pid}

        fhir_token = sharp.get("fhir_token", "")
        fhir_context = await _fetch_fhir_patient_context(effective_pid, validated_url, fhir_token)
        if fhir_context is None:
            return {
                "error": f"Patient '{effective_pid}' not found on FHIR server {validated_url}.",
                "status_code": 404,
                "patient_id": effective_pid,
                "fhir_server": validated_url,
            }

        result = await asyncio.to_thread(audit_hcc_gaps, fhir_context)
        five_ts = format_5ts(result)
        result["source"] = "fhir"
        result["data_source"] = "fhir"
        result["fhir_server"] = validated_url
        return {**result, "deliverables": five_ts}

    @mcp_server.tool()
    async def audit_v28_cohort(
        patient_ids: Optional[list[str]] = None,
        max_patients: int = 5,
        use_sample_fixtures: bool = False,
        transport: Optional[Any] = None,
    ) -> dict[str, Any]:
        """
        Audit a cohort of patients under official CMS-HCC V28 (2026 CNA).

        - In default FHIR mode (use_sample_fixtures=False): audits the explicit
          `patient_ids` list or discovers up to `max_patients` patient IDs from
          the validated FHIR server's /Condition or /Patient endpoint. Never
          silently falls back to synthetic sample fixtures.
        - In explicit fixture mode (use_sample_fixtures=True): audits synthetic
          sample fixtures clearly labelled with `source: "sample_fixture"`.
        """
        max_patients = max(1, min(int(max_patients), 10))
        cohort_results: list[dict[str, Any]] = []
        not_found_ids: list[str] = []

        if use_sample_fixtures:
            session = get_session()
            try:
                if patient_ids is not None:
                    for pid in patient_ids[:max_patients]:
                        p = session.query(Patient).filter_by(fhir_id=pid).first()
                        if p is None:
                            not_found_ids.append(pid)
                            continue
                        ctx = _build_fhir_context(p, session)
                        res = await asyncio.to_thread(audit_hcc_gaps, ctx)
                        res["source"] = "sample_fixture"
                        cohort_results.append(res)
                else:
                    patients = session.query(Patient).limit(max_patients).all()
                    for p in patients:
                        ctx = _build_fhir_context(p, session)
                        res = await asyncio.to_thread(audit_hcc_gaps, ctx)
                        res["source"] = "sample_fixture"
                        cohort_results.append(res)
            finally:
                session.close()

            return _format_cohort_response(
                cohort_results=cohort_results,
                not_found_ids=not_found_ids,
                source="sample_fixture",
                fhir_server=None,
            )

        sharp = _fhir_ctx.get()
        raw_url = sharp.get("fhir_url") or DEFAULT_PUBLIC_FHIR_URL
        try:
            validated_base = validate_fhir_base_url(raw_url)
        except ValueError as exc:
            return {"error": str(exc), "status_code": 400}

        fhir_token = sharp.get("fhir_token", "")
        headers = _build_outbound_fhir_headers(validated_base, fhir_token)

        target_ids: list[str] = []
        if patient_ids is not None:
            target_ids = [pid.strip() for pid in patient_ids[:max_patients] if pid and pid.strip()]
        else:
            try:
                async with httpx.AsyncClient(timeout=15.0, transport=transport) as client:
                    cond_r = await client.get(
                        f"{validated_base}/Condition",
                        params={"clinical-status": "active", "_count": "25"},
                        headers=headers,
                    )
                    if cond_r.status_code == 200:
                        for entry in cond_r.json().get("entry", []):
                            ref = entry.get("resource", {}).get("subject", {}).get("reference", "")
                            if ref.startswith("Patient/"):
                                pid = ref.split("/", 1)[1].strip()
                                if pid and pid not in target_ids:
                                    target_ids.append(pid)
                                if len(target_ids) >= max_patients:
                                    break

                    if not target_ids:
                        pat_r = await client.get(
                            f"{validated_base}/Patient",
                            params={"_count": str(max_patients), "_elements": "id"},
                            headers=headers,
                        )
                        if pat_r.status_code != 200:
                            return {
                                "error": f"FHIR cohort discovery failed with status {pat_r.status_code}.",
                                "status_code": 502,
                                "fhir_server": validated_base,
                            }
                        for entry in pat_r.json().get("entry", []):
                            pid = entry.get("resource", {}).get("id", "")
                            if pid and pid not in target_ids:
                                target_ids.append(pid)
                            if len(target_ids) >= max_patients:
                                break
            except httpx.HTTPError as exc:
                return {
                    "error": f"FHIR server {validated_base} unreachable: {exc}",
                    "status_code": 502,
                    "fhir_server": validated_base,
                }

        for pid in target_ids:
            ctx = await _fetch_fhir_patient_context(
                pid,
                validated_base,
                fhir_token,
                transport=transport,
            )
            if ctx is None:
                not_found_ids.append(pid)
                continue
            res = await asyncio.to_thread(audit_hcc_gaps, ctx)
            res["source"] = "fhir"
            cohort_results.append(res)

        return _format_cohort_response(
            cohort_results=cohort_results,
            not_found_ids=not_found_ids,
            source="fhir",
            fhir_server=validated_base,
        )

    def _format_cohort_response(
        *,
        cohort_results: list[dict[str, Any]],
        not_found_ids: list[str],
        source: str,
        fhir_server: Optional[str],
    ) -> dict[str, Any]:
        cohort_results.sort(key=lambda r: float(r.get("raf_delta", 0.0)), reverse=True)
        total_current_raf = round(sum(float(r.get("current_raf", 0.0)) for r in cohort_results), 3)
        total_projected_raf = round(sum(float(r.get("projected_raf", 0.0)) for r in cohort_results), 3)
        total_raf_delta = round(total_projected_raf - total_current_raf, 3)

        rows = []
        for r in cohort_results:
            codes_str = ", ".join(r.get("existing_codes", [])[:4]) or "—"
            rows.append(
                f"| {r['patient_name']} | `{r['patient_id']}` | `{r['current_raf']:.3f}` | "
                f"`{r['projected_raf']:.3f}` | `{r['raf_delta']:+.3f}` | {codes_str} | "
                f"{r['gap_count']} eligible / {r['refused_count']} refused |"
            )

        server_label = fhir_server or "local-sample-fixtures"
        table = (
            "## CMS-HCC V28 Cohort Coding Audit\n\n"
            f"> {NON_CLINICAL_DISCLAIMER}\n\n"
            f"**Source:** `{source}` | **Endpoint:** `{server_label}` | "
            f"**Patients Audited:** `{len(cohort_results)}`\n\n"
            "| Patient | Patient ID | Baseline RAF | Projected RAF | Marginal Delta | Active Codes | Gate Findings |\n"
            "|---|---|---|---|---|---|---|\n"
            + "\n".join(rows)
        )

        return {
            "disclaimer": NON_CLINICAL_DISCLAIMER,
            "source": source,
            "data_source": source,
            "fhir_server": fhir_server,
            "patients_audited": len(cohort_results),
            "not_found_patient_ids": not_found_ids,
            "total_current_raf": total_current_raf,
            "total_projected_raf": total_projected_raf,
            "total_raf_delta": total_raf_delta,
            "cohort_scorecard": table,
            "patient_audits": cohort_results,
        }

    mcp_app = mcp_server.sse_app()
    app.mount("/mcp", mcp_app)
    logger.info("Mounted MCP SSE transport at /mcp/sse and /mcp/messages")

except ImportError as exc:
    logger.warning("MCP SDK not available (%s). REST endpoints remain active.", exc)


if __name__ == "__main__":
    import uvicorn

    host = os.getenv("MCP_SERVER_HOST", "127.0.0.1")
    port = int(os.getenv("MCP_SERVER_PORT", "8000"))
    uvicorn.run("src.server:app", host=host, port=port, reload=False, log_level="info")
