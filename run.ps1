# Windows: one command to install and start. Open http://localhost:8000 afterwards.
$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot\backend"
if (-not (Test-Path .venv)) { python -m venv .venv }
.venv\Scripts\python -m pip install -q -r requirements-dev.txt
.venv\Scripts\python -m uvicorn app.main:app --port 8000
