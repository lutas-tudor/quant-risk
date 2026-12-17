@echo off
rem Ruleaza un script Python al programului cu mediul ales de START_AICI.bat (aceeasi regula ca START_AICI.bat si
rem envplace.py), din folderul program\ (misiunea 40, E6):
rem    .\run_python.bat analyze.py SAP.DE --target-pct 0.12 --stop-pct 0.06 --fast --open
rem Nu instaleaza nimic: fara mediu, spune sa pornesti o data START_AICI.bat. QR_DRY=1 (teste): scrie interpretorul ales.
setlocal EnableExtensions
set "QR_APP=%~dp0"
if "%QR_APP:~-1%"=="\" set "QR_APP=%QR_APP:~0,-1%"
set "QR_VENV=%QR_APP%\.venv"
set "QR_ENV_ID="
if exist "%QR_APP%\.venv\pyvenv.cfg" goto env_chosen
if defined QR_ENV_INSIDE goto env_chosen
if exist "%QR_APP%\env_id.txt" set /p QR_ENV_ID=<"%QR_APP%\env_id.txt"
if not defined QR_ENV_ID goto env_chosen
if not defined LOCALAPPDATA goto env_chosen
set "QR_BASE=%LOCALAPPDATA%\qr"
if not "%QR_BASE:~80,1%"=="" goto env_chosen
if not exist "%QR_BASE%\%QR_ENV_ID%\" goto env_chosen
set "QR_VENV=%QR_BASE%\%QR_ENV_ID%\venv"
:env_chosen
set "QR_PY=%QR_VENV%\Scripts\python.exe"
if not exist "%QR_PY%" (
    echo Mediul programului nu e instalat inca: porneste o data START_AICI.bat ^(dublu-click^), apoi incearca din nou.
    echo The program environment is not installed yet: start START_AICI.bat once ^(double-click^), then try again.
    exit /b 1
)
set "PYTHONHOME="
set "PYTHONPATH="
set "VIRTUAL_ENV="
rem Fara blocuri in paranteze cu calea sau cu argumentele: o paranteza din ele (ex. folderul "quant_risk (1)") ar
rem inchide blocul inainte (revizuirea M40 E6).
if defined QR_DRY goto dry
"%QR_PY%" %*
exit /b %errorlevel%
:dry
echo(QR_PY=%QR_PY%
echo(PYTHONHOME=%PYTHONHOME%;PYTHONPATH=%PYTHONPATH%;VIRTUAL_ENV=%VIRTUAL_ENV%
echo(ARGS=%*
exit /b 0
