# AGENTS.md

FIRE is a FHIR R4 and official 2026 CMS-HCC V28 (`CNA`) coding-completeness audit server and CLI (research prototype; not for clinical or billing use).

## Folder map

- `src/data/cms_v28.json` — extracted 2026 CMS-HCC V28 `CNA` mappings, weights, hierarchies, and SHA-256 digests.
- `src/hcc_engine.py` — V28 crosswalk lookup, CC223 recode, simultaneous hierarchy exclusions, and marginal RAF deltas.
- `src/reviewer.py` — 3-stage pipeline: FHIR evidence extractor, deterministic V28/M.E.A.T. gate, and veto-only `ReviewerModel`.
- `src/security.py` — outbound FHIR `https://` + host allowlist + private-IP SSRF checks, token isolation, CORS, and MCP hosts.
- `src/server.py` — FastAPI REST endpoints and FastMCP SSE server (`/mcp/sse`).
- `src/fixtures.py` & `scripts/seed_db.py` — synthetic `sample_fixture` FHIR R4 charts.
- `src/cli.py` — offline CLI runner (`python -m src.cli --sample-fixtures`).
- `scripts/build_cms_v28_tables.py` — reproducible builder and offline `--verify` checker for `src/data/cms_v28.json`.
- `tests/` — offline `pytest` suite (`@pytest.mark.live` reserved for live `hapi.fhir.org` calls).
- `.claude/skills/add-v28-rule/SKILL.md` — procedure for adding a diagnosis rule from the official V28 tables.

## Commands

```bash
python scripts/build_cms_v28_tables.py --verify
python -m src.cli --sample-fixtures
pytest -m "not live" -v
```

## Safety invariants (never break these)

1. **Unknown patient is always an error:** Missing patient IDs must return HTTP 404 / error payloads and never fall back to a sample patient. Sample data runs only when `use_sample_fixtures=True` (labelled `source: "sample_fixture"`).
2. **No token leaks or SSRF:** Never forward caller `Authorization` / `X-FHIR-Access-Token` headers to `hapi.fhir.org` or unauthenticated hosts. Validate all outbound FHIR base and attachment URLs through `src/security.py`.
3. **Official V28 tables only:** Never hand-edit `src/data/cms_v28.json` or invent HCC numbers/weights. Regenerate via `scripts/build_cms_v28_tables.py` with pinned CMS SHA-256 verification.
4. **Veto-only AI boundary:** Stage 2 deterministic checks are the sole authority to mark a candidate `ELIGIBLE`. A `ReviewerModel` may `REFUSE`, but an `APPROVE` response must never override a failed deterministic check.
5. **No revenue projections:** Report official CMS-HCC V28 RAF weights and coding completeness only, never dollar forecasts.

## Making changes

Add or update an offline regression test in `tests/` that fails without your change, follow [`.claude/skills/add-v28-rule/SKILL.md`](.claude/skills/add-v28-rule/SKILL.md) when adding a diagnosis rule, verify `scripts/build_cms_v28_tables.py --verify`, and ensure `pytest -m "not live"` passes with zero network access.
