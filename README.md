# FIRE

FIRE reads a patient's chart and checks whether each diagnosis code is backed by evidence in the doctor's notes.

In Medicare Advantage, health plans report a patient's ongoing conditions so funding matches how sick their patients are. Notes and coded diagnosis lists drift apart in both directions: active illnesses get left off the list, and ruled-out or old problems stay on it without current care. FIRE checks for both.

This is a research prototype for checking record accuracy, not for medical care or billing.

<img src="docs/demo.svg" alt="Recording of the demo on three made-up patients. One diagnosis is made more specific with no change in score, one missing kidney diagnosis is found, and two unsupported ones are refused." width="780">

## Try it

You need Python 3.11 or newer. There is nothing to install, and no API keys, accounts or internet connection are used.

```sh
git clone https://github.com/vjb/FIRE.git
cd FIRE
python -m src.cli --sample-fixtures
```

It finishes in under a second and checks three made-up patient charts, printing each patient's Medicare risk score (`RAF`) and condition category (`HCC`):

- **Tamara Williams:** Her note supports a more specific diabetes diagnosis, and Medicare's current rules give both the same score, so her risk score does not change.
- **Maria Gonzalez:** Her lab results and treatment plan show severe kidney disease that is missing from her diagnosis list.
- **Richard Chen:** Two suggested conditions are refused — heart failure was ruled out in the exam, and obesity sits on an old problem list with no active care (logged as `without_active_meat`, short for Monitor, Evaluate, Assess, Treat).

## How it works

```mermaid
flowchart TD
    chart["Patient chart"] --> notes["Read notes, labs and medicines"]
    notes --> rules{"Backed by active care?"}
    rules -->|"No: ruled out, old, or not in Medicare's table"| refused["Refused"]
    rules -->|"Yes"| ai{"Optional AI check"}
    ai -->|"Doubtful"| refused
    ai -->|"Clear, or AI switched off"| score["Score change from official Medicare table"]
```

Fixed rules decide first. To pass, a condition must appear in Medicare's 2026 risk table, match an active assessment rather than a ruled-out or past illness, and be backed by a lab result, a prescription or a current treatment plan. When Medicare groups related conditions together, only the most severe one counts.

An optional AI step can still refuse a doubtful note, so a language model can block a diagnosis code, never approve one on its own. FIRE also runs as a local web API and Model Context Protocol server for coding tools.

## What's real and what's simulated

The chart reader, the evidence rules, the local server and Medicare's 2026 risk tables (downloaded from `cms.gov` and checked by file hash) are real code. No real patient data is used: the three charts in this repo are made up for testing. No AI model runs by default; the optional AI refusal step runs only if you connect one.

## Tests

```sh
python -m venv .venv
# Windows: .venv\Scripts\python -m pip install -e ".[dev]"
# macOS/Linux: .venv/bin/pip install -e ".[dev]"
pytest -m "not live"
```

This runs 67 offline checks covering the Medicare tables, missing and refused diagnoses, and server safety rules, with no keys or network calls.

## Limits

- **Not for medical or billing use.** Do not use it for patient care or insurance claims.
- **Phrase matching, not a certified medical coder.** The note reader looks for known clinical terms and negation phrases, so unusual wording can fool it.
- **Condition scores only.** Score changes cover a patient's illnesses under Medicare's main community table, not age, sex or Medicaid adjustments.
- **Read-only.** It reads health records from allowed server addresses and never writes back to a chart.
- **Unknown patients return an error.** If a patient ID is not found, the server fails plainly instead of substituting a sample chart.

## More

[Proof for the claims here](docs/PROOF.md) · [Lessons learned](LESSONS.md) · [Guide for coding agents](AGENTS.md) · [Agent skill](.claude/skills/add-v28-rule/SKILL.md)

## Credits and licence

Built by vjb with help from Claude, Gemini and Google Antigravity. Risk tables are public data from the Centers for Medicare & Medicaid Services (`cms.gov`), and record parsing uses FHIR R4 and the Model Context Protocol.

[MIT](LICENSE)
