# Rulează testele rapide (fără cele marcate slow și fără cele din tests\medium_tests.txt). Suita completă:
# .venv\Scripts\python -m pytest
Set-Location -Path $PSScriptRoot
& ".venv\Scripts\python.exe" -m pytest -m "not slow" --skip-medium -q @args
