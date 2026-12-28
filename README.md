# FIRE

FHIR R4 and CMS-HCC V28 coding-completeness audit prototype.

**Research prototype for Medicare Advantage coding-completeness auditing — not for clinical use, medical advice, or billing submission.**

## Overview

FIRE inspects FHIR R4 patient charts (`Patient`, `Condition`, `DocumentReference`) and evaluates active coded diagnoses against CMS-HCC V28 categories via FastAPI and MCP endpoints.

## Components

- `src/server.py`: FastAPI REST endpoints and FastMCP SSE server.
- `src/hcc_engine.py`: Deterministic HCC risk adjustment calculator.
- `src/database.py` and `src/models.py`: SQLite storage for sample patient fixtures.
- `scripts/seed_db.py`: Synthetic sample patient seeder.

## License

MIT License. See [LICENSE](LICENSE).
