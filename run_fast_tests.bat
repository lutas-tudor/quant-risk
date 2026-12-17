@echo off
rem Ruleaza testele rapide (fara cele marcate slow si fara cele din tests\medium_tests.txt). Suita completa:
rem .venv\Scripts\python -m pytest
cd /d "%~dp0"
".venv\Scripts\python.exe" -m pytest -m "not slow" --skip-medium -q %*
