$ErrorActionPreference = 'Stop'
$python = '.\.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { throw 'Run scripts/setup.ps1 first.' }
function Invoke-CheckedPython {
    & $python @args
    if ($LASTEXITCODE -ne 0) { throw "Python command failed with exit code $LASTEXITCODE" }
}
Invoke-CheckedPython -m pip check
Invoke-CheckedPython -m pytest -v --override-ini='addopts=' --cov=dna --cov-report=term-missing --cov-fail-under=85
Invoke-CheckedPython -m ruff check .
Invoke-CheckedPython -m ruff format --check .
Invoke-CheckedPython -m mypy src/dna
Invoke-CheckedPython -m dna doctor
Invoke-CheckedPython -m dna capabilities
Invoke-CheckedPython -m dna adapters list
Invoke-CheckedPython -m dna profile --project tests/fixtures/qt_calculator_app
Invoke-CheckedPython -m dna suites list
Invoke-CheckedPython -m dna plan validate --file tests/fixtures/test_plans/calculator_ir.json
Invoke-CheckedPython -m dna plan validate --file tests/fixtures/test_plans/calculator_ir.json
Invoke-CheckedPython -m dna plan validate --file tests/fixtures/test_plans/temperature_converter_ir.json
Invoke-CheckedPython -m dna plan validate --file tests/fixtures/test_plans/runtime_actions_ir.json
