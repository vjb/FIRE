"""
FastAPI REST, MCP SSE transport, and security policy tests:
  - Unknown patient MUST return 404 / error (never swap to tamara-williams-001)
  - Caller bearer token is NEVER forwarded to hapi.fhir.org
  - SSRF allowlist blocks non-HTTPS, unlisted hosts, localhost, private IPs, and 169.254.169.254
  - CORS forbids wildcard origins + credentials
  - MCP TransportSecuritySettings enforces DNS-rebinding protection
"""
from __future__ import annotations

import asyncio
import os
import re
import socket
import subprocess
import sys

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from src.security import (
    get_allowed_cors_origins,
    should_forward_fhir_token,
    validate_fhir_base_url,
    validate_same_host_fhir_resource_url,
)
from tests.wait_utils import async_wait_for_condition, wait_for_url_ready


@pytest.fixture(scope="module")
def seeded_app(tmp_path_factory):
    db_path = tmp_path_factory.mktemp("mcp_test_db") / "test_ehr.sqlite"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"

    from sqlalchemy.orm import Session
    from scripts.seed_db import seed
    from src.database import engine
    from src.models import Base

    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        seed(session)

    from src.server import app
    return app


@pytest.fixture()
async def client(seeded_app):
    async with AsyncClient(
        transport=ASGITransport(app=seeded_app),
        base_url="http://localhost",
        headers={"Host": "localhost"},
    ) as ac:
        yield ac


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def live_server_url(seeded_app):
    port = _free_port()
    db_url = os.environ.get("DATABASE_URL", "")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "src.server:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        env={**os.environ, "DATABASE_URL": db_url},
    )
    try:
        wait_for_url_ready(f"http://127.0.0.1:{port}/health", timeout=12.0)
    except TimeoutError:
        proc.terminate()
        pytest.fail("Live uvicorn server failed to start within 12 seconds")

    yield f"http://127.0.0.1:{port}"

    proc.terminate()
    proc.wait(timeout=5)


class TestHealthAndCORS:
    async def test_health_endpoint_returns_200(self, client):
        r = await client.get("/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

    def test_cors_forbids_wildcard_and_disables_wildcard_credentials(self, seeded_app, monkeypatch):
        from fastapi.middleware.cors import CORSMiddleware

        cors_mw = next(m for m in seeded_app.user_middleware if m.cls is CORSMiddleware)
        assert "*" not in cors_mw.kwargs["allow_origins"]
        assert cors_mw.kwargs["allow_credentials"] is False

        monkeypatch.setenv("FIRE_ALLOWED_ORIGINS", "*")
        with pytest.raises(ValueError, match="Wildcard"):
            get_allowed_cors_origins()


class TestUnknownPatientNeverSwaps:
    async def test_rest_unknown_patient_returns_404(self, client):
        r = await client.post(
            "/tools/audit_hcc_opportunities",
            json={"patient_id": "nonexistent-000", "use_sample_fixtures": True},
        )
        assert r.status_code == 404

    async def test_former_hardcoded_uuid_alias_is_removed_and_returns_404(self, client):
        """
        Regression test: 13d035f3-32e3-4705-b377-0cc46522b292 previously silently
        aliased to tamara-williams-001. It must now return 404.
        """
        r = await client.post(
            "/tools/audit_hcc_opportunities",
            json={
                "patient_id": "13d035f3-32e3-4705-b377-0cc46522b292",
                "use_sample_fixtures": True,
            },
        )
        assert r.status_code == 404

    async def test_mcp_single_patient_never_falls_back_to_tamara_on_404(self, seeded_app, monkeypatch):
        from src import server

        async def fake_missing_fetch(*_args, **_kwargs):
            return None

        monkeypatch.setattr(server, "_fetch_fhir_patient_context", fake_missing_fetch)

        # FHIR mode: missing patient returns explicit 404 error, NEVER Tamara
        res_fhir = await server.audit_hcc_opportunities("unknown-fhir-patient-999", use_sample_fixtures=False)
        assert res_fhir["status_code"] == 404
        assert "not found" in res_fhir["error"].lower()
        assert "Tamara" not in str(res_fhir)

        # Sample fixture mode: missing patient returns explicit 404 error, NEVER Tamara
        res_sample = await server.audit_hcc_opportunities("unknown-fixture-999", use_sample_fixtures=True)
        assert res_sample["status_code"] == 404
        assert "not found" in res_sample["error"].lower()
        assert "Tamara" not in str(res_sample)

    async def test_cohort_tool_labels_sample_fixtures_and_records_missing_ids(self, seeded_app):
        from src import server

        cohort = await server.audit_v28_cohort(
            patient_ids=["maria-gonzalez-002", "missing-id-404"],
            use_sample_fixtures=True,
        )
        assert cohort["source"] == "sample_fixture"
        assert cohort["patients_audited"] == 1
        assert cohort["not_found_patient_ids"] == ["missing-id-404"]
        assert cohort["patient_audits"][0]["patient_id"] == "maria-gonzalez-002"
        assert cohort["total_raf_delta"] == 0.514


class TestSSRFAllowlistAndTokenNonForwarding:
    @pytest.mark.parametrize(
        "blocked_url",
        [
            "http://hapi.fhir.org/baseR4",
            "https://evil.example.com/fhir",
            "https://localhost/fhir",
            "https://127.0.0.1/fhir",
            "https://10.0.0.5/fhir",
            "https://172.16.4.2/fhir",
            "https://192.168.1.10/fhir",
            "https://169.254.169.254/latest/meta-data",
            "https://[::1]/fhir",
            "https://[::ffff:169.254.169.254]/latest",
            "https://user:secret@hapi.fhir.org/baseR4",
            "file:///etc/passwd",
        ],
    )
    def test_ssrf_validator_rejects_disallowed_urls(self, blocked_url):
        with pytest.raises(ValueError):
            validate_fhir_base_url(blocked_url)

    def test_ssrf_validator_allows_default_hapi_over_https(self):
        assert validate_fhir_base_url("https://hapi.fhir.org/baseR4/") == "https://hapi.fhir.org/baseR4"

    async def test_middleware_rejects_disallowed_x_fhir_server_url_with_400(self, client):
        r = await client.get(
            "/health",
            headers={"X-FHIR-Server-URL": "http://169.254.169.254/latest/meta-data"},
        )
        assert r.status_code == 400
        assert "https://" in r.json()["detail"]

    async def test_bearer_token_never_forwarded_to_hapi_fhir(self):
        """
        Regression test for token leak: even when a caller supplies fhir_token,
        outbound requests to hapi.fhir.org MUST NOT contain an Authorization header.
        """
        from src.server import _fetch_fhir_patient_context

        captured_headers: list[dict[str, str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured_headers.append(dict(request.headers))
            if request.url.path.endswith("/Patient/pt-1"):
                return httpx.Response(200, json={"resourceType": "Patient", "id": "pt-1"})
            return httpx.Response(200, json={"resourceType": "Bundle", "entry": []})

        ctx = await _fetch_fhir_patient_context(
            "pt-1",
            "https://hapi.fhir.org/baseR4",
            fhir_token="super-secret-hospital-token",
            transport=httpx.MockTransport(handler),
        )
        assert ctx is not None
        assert len(captured_headers) >= 3
        for hdrs in captured_headers:
            assert "authorization" not in {k.lower() for k in hdrs}

    async def test_bearer_token_forwarded_only_to_explicit_authenticated_allowlisted_host(
        self, monkeypatch
    ):
        from src.server import _fetch_fhir_patient_context

        monkeypatch.setenv("FIRE_ALLOWED_FHIR_HOSTS", "hapi.fhir.org,fhir.hospital.example")
        monkeypatch.setenv("FIRE_AUTHENTICATED_FHIR_HOSTS", "hapi.fhir.org,fhir.hospital.example")

        # Even if misconfigured in FIRE_AUTHENTICATED_FHIR_HOSTS, public hapi.fhir.org NEVER gets token
        assert should_forward_fhir_token("https://hapi.fhir.org/baseR4") is False
        assert should_forward_fhir_token("https://fhir.hospital.example/r4") is True

        captured_auth: list[str | None] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured_auth.append(request.headers.get("Authorization"))
            if request.url.path.endswith("/Patient/pt-auth"):
                return httpx.Response(200, json={"resourceType": "Patient", "id": "pt-auth"})
            return httpx.Response(200, json={"resourceType": "Bundle", "entry": []})

        ctx = await _fetch_fhir_patient_context(
            "pt-auth",
            "https://fhir.hospital.example/r4",
            fhir_token="scoped-ehr-token",
            transport=httpx.MockTransport(handler),
        )
        assert ctx is not None
        assert all(a == "Bearer scoped-ehr-token" for a in captured_auth)

    def test_document_reference_attachment_url_blocks_cross_host_ssrf(self):
        with pytest.raises(ValueError):
            validate_same_host_fhir_resource_url(
                "https://169.254.169.254/latest/meta-data",
                "https://hapi.fhir.org/baseR4",
            )
        with pytest.raises(ValueError):
            validate_same_host_fhir_resource_url(
                "https://evil.example.com/note.txt",
                "https://hapi.fhir.org/baseR4",
            )


class TestRESTAuditResultsV28:
    async def test_rest_tamara_audit_returns_v28_0_166_and_zero_delta(self, client):
        r = await client.post(
            "/tools/audit_hcc_opportunities",
            json={"patient_id": "tamara-williams-001", "use_sample_fixtures": True},
        )
        assert r.status_code == 200
        data = r.json()
        assert data["source"] == "sample_fixture"
        assert data["current_raf"] == 0.166
        assert data["projected_raf"] == 0.166
        assert data["raf_delta"] == 0.0
        assert data["gap_count"] == 1
        assert data["gaps"][0]["suspected_icd10"] == "E11.40"


class TestSSETransportAndDNSRebindingProtection:
    def test_mcp_dns_rebinding_protection_is_enabled(self):
        from src.server import mcp_server

        ts = mcp_server.settings.transport_security
        assert ts.enable_dns_rebinding_protection is True
        assert any("localhost" in h for h in ts.allowed_hosts)
        assert any("127.0.0.1" in h for h in ts.allowed_hosts)

    def test_sse_rejects_forged_host_header(self, live_server_url):
        r = httpx.get(
            f"{live_server_url}/mcp/sse",
            headers={"Host": "evil-rebinding.attacker.invalid"},
            timeout=5.0,
        )
        assert r.status_code in (400, 403, 421)

    def test_sse_accepts_localhost_and_emits_endpoint_event(self, live_server_url):
        collected = ""
        with httpx.stream("GET", f"{live_server_url}/mcp/sse", timeout=5.0) as r:
            assert r.status_code == 200
            assert "text/event-stream" in r.headers.get("content-type", "")
            for chunk in r.iter_text():
                collected += chunk
                if "session" in collected.lower() or "messages" in collected.lower():
                    break
        assert "messages" in collected

    async def test_jsonrpc_tools_list_via_sse(self, live_server_url):
        session_id = None
        sse_task_done = asyncio.Event()

        async def collect_sse_session_id():
            nonlocal session_id
            async with httpx.AsyncClient(timeout=15.0) as hc:
                async with hc.stream("GET", f"{live_server_url}/mcp/sse") as resp:
                    async for line in resp.aiter_lines():
                        if session_id is None and "session" in line.lower():
                            m = re.search(r"session_?id=([A-Za-z0-9_\-]+)", line, re.IGNORECASE)
                            if m:
                                session_id = m.group(1)
                        if sse_task_done.is_set():
                            break

        sse_task = asyncio.create_task(collect_sse_session_id())
        await async_wait_for_condition(lambda: session_id is not None, timeout=10.0)
        assert session_id

        async with httpx.AsyncClient(timeout=5.0) as hc:
            r1 = await hc.post(
                f"{live_server_url}/mcp/messages/",
                params={"session_id": session_id},
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "test-client", "version": "0.2"},
                    },
                },
            )
            assert r1.status_code in (200, 202, 204)

            await hc.post(
                f"{live_server_url}/mcp/messages/",
                params={"session_id": session_id},
                json={"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
            )

            r2 = await hc.post(
                f"{live_server_url}/mcp/messages/",
                params={"session_id": session_id},
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            )
            assert r2.status_code in (200, 202, 204)

        await asyncio.sleep(0.3)
        sse_task_done.set()
        try:
            await asyncio.wait_for(sse_task, timeout=3.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            sse_task.cancel()
