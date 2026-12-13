$ErrorActionPreference = 'Stop'
$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) { throw 'Python 3.12 is required. Install it from python.org, then reopen PowerShell.' }
$version = & python -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")'
if ($version -ne '3.12') { throw "Python 3.12 required; found $version. No system installation was changed." }
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed' }
& .\.venv\Scripts\python.exe -m pip install --no-build-isolation -e .
if ($LASTEXITCODE -ne 0) { throw 'DNA installation failed' }
