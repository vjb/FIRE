# LESSONS.md

## 1. Mislabelled CMS V24 weights reversed the diabetes finding under V28

- **What went wrong:** The original 17-code dictionary in `src/hcc_engine.py` (at commit `34b9b22`) assigned `E11.9` to HCC 19 (`0.104`) and `E11.40` to HCC 18 (`0.302`) under a "CMS V28" heading, claiming a `+0.198` RAF increase, and mapped mild/unspecified depression (`F32.9`, `F33.0`) to HCC 59 (`0.309`). Those categories and weights came from CMS V24.
- **How it was found:** Cross-checking the official CMS 2026 Midyear/Final V28 Python package (`V28_CE_Relative_Factors.csv` and `V28_HCC_Hierarchies.csv`) showed that V28 renumbered diabetes to HCC 36, HCC 37, and HCC 38 — all weighted `0.166` in `COMMUNITY_NA` (`CNA`) — with HCC 37 trumping HCC 38, and dropped `F32.9` and `F33.0` from payment HCCs entirely.
- **What changed:** Added `scripts/build_cms_v28_tables.py` to extract all 115 payment HCCs, hierarchies, and 7,982 `CNA` ICD-10-CM mappings directly from CMS's ZIP with SHA-256 verification into `src/data/cms_v28.json` (commit `37b9de1`). `compute_marginal_raf_delta` in `src/hcc_engine.py:236-286` now resolves hierarchies before and after adding a candidate code, covered by `tests/test_hcc_auditor.py:42-116`.

## 2. Silent fallback to a sample patient on 404 returned the wrong chart

- **What went wrong:** When a requested patient ID could not be fetched or was absent from SQLite, `src/server.py` (at commit `34b9b22`) silently loaded `"tamara-williams-001"` — including a hardcoded UUID alias — and overwrote `result["patient_id"]` back to the caller's requested ID.
- **How it was found:** Tracing the single-patient lookup path in `src/server.py` during code review of missing-ID behavior.
- **What changed:** Removed all patient ID aliasing and silent offline failover in `src/server.py:141-152`, `358-393`, and `415-472` (commit `b3a29b4`). Missing patients now return an explicit 404 / error response, and synthetic fixtures are queried only when `use_sample_fixtures=True` is explicitly passed (`tests/test_mcp_server.py:114-167`).

## 3. Ignoring `X-FHIR-Server-URL` while keeping `X-FHIR-Access-Token` leaked bearer tokens

- **What went wrong:** Middleware in `src/server.py` (at commit `34b9b22`) read `X-FHIR-Server-URL` and `X-FHIR-Access-Token`, replaced the URL with `https://hapi.fhir.org/baseR4`, and still sent `Authorization: Bearer <token>` to `hapi.fhir.org` (and to arbitrary `DocumentReference.content.attachment.url` links). FastAPI CORS also paired `allow_origins=["*"]` with `allow_credentials=True`, and MCP DNS-rebinding protection was disabled.
- **How it was found:** Reviewing outbound header construction and ASGI middleware state flow in `src/server.py`.
- **What changed:** Added `src/security.py:96-257` and wired it into `src/server.py:81-129`, `210-344`, and `407-411` (commit `b3a29b4`). Outbound FHIR calls require `https://`, an exact `FIRE_ALLOWED_FHIR_HOSTS` hostname match, private/loopback/link-local IP rejection, same-host attachment URL checks, and zero token forwarding to `hapi.fhir.org`. CORS wildcard credentials were removed and MCP `TransportSecuritySettings` DNS-rebinding protection was enabled (`tests/test_mcp_server.py:102-111`, `170-268`, `287-302`).

## 4. Prompt-only compliance rules allowed rubber-stamping and wrong subtraction math

- **What went wrong:** External agent prompts previously lived only in Markdown (`docs/prompts.md` at commit `34b9b22`), computed `RAF Delta = New Weight - current_raf` (subtracting unrelated baseline conditions), and instructed the compliance agent that it `"MUST APPROVE"` whenever an assessment, plan, or monitoring phrase existed.
- **How it was found:** Comparing the prompt instructions against clinical negation, problem-list-only mentions, and multi-condition baseline RAF arithmetic.
- **What changed:** Implemented an in-repo 3-stage reviewer in `src/reviewer.py:355-905` (commit `37b9de1`). Stage 2 deterministic checks control eligibility (requiring V28 membership, non-negated/non-resolved spans, and active M.E.A.T. evidence), while the Stage 3 `ReviewerModel` adapter is strictly veto-only (`tests/test_reviewer.py:82-221`).

## 5. Unpinned `mcp>=1.0.0` combined with `except ImportError` silently dropped MCP tools on `mcp 2.x`

- **What went wrong:** `pyproject.toml` and `requirements.txt` specified `mcp>=1.0.0` without an upper bound. When installed against `mcp 2.4.1` (which renamed `mcp.server.fastmcp.FastMCP` to `MCPServer`), `src/server.py` caught `ModuleNotFoundError` inside `except ImportError:` and continued booting without mounting `/mcp/sse` or defining `audit_v28_cohort`.
- **How it was found:** Fresh virtual-environment test collection failed importing `audit_v28_cohort` from `src.server`.
- **What changed:** Pinned `mcp>=1.12.0,<2.0.0` in `pyproject.toml` and `requirements.txt` (commit `55f8b9d`) so the v1 `FastMCP` SSE transport and `TransportSecuritySettings` remain reproducible.
