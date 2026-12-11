$ErrorActionPreference = 'Stop'
$python = '.\.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { throw 'Run scripts/setup.ps1 first.' }
& $python -m pip check
& $python -m pytest -v
& $python -m pytest --cov=dna --cov-report=term-missing --cov-fail-under=85
& $python -m ruff check .
& $python -m ruff format --check .
& $python -m mypy src/dna
& $python -m dna --help
& $python -m dna --version
& $python -m dna doctor
