# DNA — Data North Agents

DNA is a Python foundation for future requirement-driven testing of Qt applications. The long-term goal includes automated planning, build/test workflows, and reporting. Phase 1 is strictly local infrastructure: discovery and inspection, structured UI extraction, workspaces, controlled commands, and source fingerprints. It has no LLM, cloud, or test-generation integration.

## Stack and layout

Python 3.12, Pydantic v2 / Pydantic Settings, argparse, pytest, pytest-cov, Ruff, and mypy. Services are separated under `src/dna` into core, environment, project, execution, workspace, and security modules. See [architecture](docs/architecture.md) and [setup](docs/setup.md).

```text
src/dna/       CLI and reusable services
tests/         Unit tests and Qt project fixtures
configs/       Safe defaults
docs/          Architecture, setup, and phase record
scripts/       Windows setup and verification
```

## Setup

Install Python 3.12 and Git, then run `scripts/setup.ps1`. Activate `.venv\Scripts\Activate.ps1`. The settings precedence is defaults, `configs/default.json`, `.env`, process environment, then explicit CLI/service overrides. Environment settings use the `DNA_` prefix. `.env.example` contains safe values.

## CLI

```powershell
python -m dna --help
python -m dna --version
python -m dna doctor
python -m dna inspect --project 'D:\QTAutoTest' --json
python -m dna widgets --project 'D:\QTAutoTest'
python -m dna workspace create
python -m dna integrity snapshot --project 'D:\QTAutoTest'
python -m dna integrity verify --project 'D:\QTAutoTest' --baseline reports\integrity-QTAutoTest.json
```

Inspection is read-only. Integrity snapshots detect modifications, additions, and deletions; hashes do not prevent changes. Path checks are application-level controls, not an OS sandbox. Phase 1 does not compile or execute the inspected Qt application.

## Verification and roadmap

Run `scripts/verify.ps1` for tests, coverage (85% threshold), lint, formatting, typing, and CLI checks. Current machine verification status is recorded in [phase_01.md](docs/phase_01.md). Next phases may add requirements parsing and controlled Qt test orchestration after explicit authorization; AI orchestration and cloud services are out of scope here.
