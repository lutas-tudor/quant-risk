@echo off
rem Porneste interfata locala quant_risk (Streamlit).
rem In pachetul pentru testeri (acest folder = program\, langa START_AICI.bat) e un alias pentru START_AICI.bat
rem (folderul de date, instalarea). In folderul de dezvoltare porneste direct din mediul virtual .venv.
rem Argumente optionale dupa --, de exemplu:  run_app.bat -- --data-dir D:\date --reports-dir D:\rapoarte
if exist "%~dp0..\START_AICI.bat" if exist "%~dp0app.py" (
    call "%~dp0..\START_AICI.bat" %*
    exit /b
)
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Lipseste mediul virtual .venv. Ruleaza mai intai install.bat ^(dublu-click^).
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -c "import streamlit" 2>nul
if errorlevel 1 (
    echo Streamlit nu este instalat in .venv. Ruleaza install.bat ^(dublu-click^).
    pause
    exit /b 1
)
rem un al doilea server pe acelasi port ar porni pe alt port, cu alta sesiune: avertizeaza in loc sa porneasca
".venv\Scripts\python.exe" tools\app_port.py %*
if errorlevel 1 (
    pause
    exit /b 0
)
".venv\Scripts\python.exe" -m streamlit run app.py %*
