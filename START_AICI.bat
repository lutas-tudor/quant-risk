@echo off
rem ==========================================================================================
rem  quant_risk - singurul fisier de pornit: dublu-click. / the only file to start: double-click.
rem  Prima data pregateste Python 3.12 si pachetele (fara drepturi de administrator, fara modificari de
rem  PATH sau registru, fara sa atinga un Python deja instalat), apoi porneste aplicatia in browser.
rem  Pornirile urmatoare deschid direct aplicatia. Mediul Python sta intr-o cale scurta, in afara acestui
rem  folder (%LOCALAPPDATA%\qr: caile lungi din Windows), sau, daca nu se poate, in program\ (ca inainte).
rem    START_AICI.bat --doctor    verifica calculatorul si scrie doctor.txt (de trimis cand ceva nu merge)
rem  Datele tale stau in folderul "data" de langa acest fisier (sau in QUANT_RISK_HOME, daca e setat).
rem  Limba mesajelor: cea aleasa in aplicatie (data\language.txt) sau QUANT_RISK_LANG; pana atunci, ambele.
rem ==========================================================================================
setlocal EnableExtensions
rem QR_RO / QR_EN = "rem " ascunde liniile unei limbi (gol = linia se afiseaza)
set "QR_RO="
set "QR_EN="
set "QR_ROOT=%~dp0"
if "%QR_ROOT:~-1%"=="\" set "QR_ROOT=%QR_ROOT:~0,-1%"
set "QR_APP=%QR_ROOT%\program"
if not exist "%QR_APP%\app.py" set "QR_APP=%QR_ROOT%"
if not exist "%QR_APP%\app.py" goto not_extracted
if not defined QUANT_RISK_HOME set "QUANT_RISK_HOME=%QR_ROOT%\data"
set "QR_LANG=%QUANT_RISK_LANG%"
if not defined QR_LANG if exist "%QUANT_RISK_HOME%\language.txt" set /p QR_LANG=<"%QUANT_RISK_HOME%\language.txt"
if /i "%QR_LANG%"=="en" set "QR_RO=rem "
if /i "%QR_LANG%"=="ro" set "QR_EN=rem "
set "QR_UV=%QR_APP%\uv\uv.exe"
rem din sursa (git clone, fara uv in pachet): uv instalat pe calculator, gasit in PATH
if not exist "%QR_UV%" for /f "delims=" %%U in ('%SystemRoot%\System32\where.exe uv.exe 2^>nul') do if not defined QR_UV_PATH set "QR_UV_PATH=%%U"
if defined QR_UV_PATH set "QR_UV=%QR_UV_PATH%"
set "QR_LOG=%QUANT_RISK_HOME%\logs\install.log"
rem comenzile Windows cu cale completa (find/curl din Git sau Cygwin pot fi primele in PATH);
rem fara variabilele unui alt Python de pe calculator
set "PYTHONHOME="
set "PYTHONPATH="
set "VIRTUAL_ENV="
set "CONDA_PREFIX="
set "UV_NO_CONFIG=1"
rem misiunea 30 (caile lungi): mediul si cache-urile uv in %LOCALAPPDATA%\qr (aceeasi regula ca envplace.py);
rem rezerva = program\.venv, program\.python, program\.uv-cache (din sursa, un mediu deja creat acolo,
rem fara LOCALAPPDATA sau cu LOCALAPPDATA prea lung; QR_ENV_INSIDE=1: instalatorul Inno Setup, cu scurtaturile
rem spre program\.venv)
set "QR_VENV=%QR_APP%\.venv"
set "UV_PYTHON_INSTALL_DIR=%QR_APP%\.python"
set "UV_CACHE_DIR=%QR_APP%\.uv-cache"
set "QR_ENV_ID="
if exist "%QR_APP%\.venv\pyvenv.cfg" goto env_chosen
if defined QR_ENV_INSIDE goto env_chosen
if exist "%QR_APP%\env_id.txt" set /p QR_ENV_ID=<"%QR_APP%\env_id.txt"
if not defined QR_ENV_ID goto env_chosen
if not defined LOCALAPPDATA goto env_chosen
set "QR_BASE=%LOCALAPPDATA%\qr"
if not "%QR_BASE:~80,1%"=="" goto env_chosen
if not exist "%QR_BASE%\%QR_ENV_ID%" mkdir "%QR_BASE%\%QR_ENV_ID%" >nul 2>&1
if not exist "%QR_BASE%\%QR_ENV_ID%\" goto env_chosen
set "QR_VENV=%QR_BASE%\%QR_ENV_ID%\venv"
set "UV_PYTHON_INSTALL_DIR=%QR_BASE%\python"
set "UV_CACHE_DIR=%QR_BASE%\uv-cache"
:env_chosen
set "QR_PY=%QR_VENV%\Scripts\python.exe"
if not exist "%QUANT_RISK_HOME%\logs" mkdir "%QUANT_RISK_HOME%\logs" >nul 2>&1
if not exist "%QUANT_RISK_HOME%\logs" goto not_writable

rem mediul exista si Python porneste: direct la installer (verifica pachetele, apoi porneste aplicatia)
if not exist "%QR_PY%" goto bootstrap
"%QR_PY%" -c "import sys" >nul 2>&1
if not errorlevel 1 goto run
%QR_RO%echo Mediul aplicatiei nu mai porneste (folderul a fost mutat sau redenumit?). Il refac acum.
%QR_EN%echo The application environment no longer starts (was the folder moved or renamed?). Rebuilding it now.
>>"%QR_LOG%" echo %date% %time%  START_AICI: mediul Python nu porneste, il refac

:bootstrap
if /i "%~1"=="--doctor" goto doctor_without_env
echo.
%QR_RO%echo  quant_risk - prima pornire: instalez programul.
%QR_RO%echo  Dureaza de obicei 2-10 minute, dupa viteza internetului (circa 175 MB de descarcat).
%QR_RO%echo  Nu inchide aceasta fereastra. Pornirile urmatoare dureaza cateva secunde.
%QR_RO%echo  La final se deschide browserul: prima deschidere a paginii poate dura circa un minut.
%QR_EN%echo  quant_risk - first start: installing the program.
%QR_EN%echo  It usually takes 2-10 minutes, depending on the internet speed (about 175 MB to download).
%QR_EN%echo  Do not close this window. Later starts take a few seconds.
%QR_EN%echo  At the end the browser opens: the first opening of the page can take about a minute.
echo.
rem OneDrive: doar cu mediul in acest folder (rezerva); in %LOCALAPPDATA%\qr nu se sincronizeaza
if /i not "%QR_VENV%"=="%QR_APP%\.venv" goto onedrive_done
echo "%QR_ROOT%" | "%SystemRoot%\System32\find.exe" /i "OneDrive" >nul
if not errorlevel 1 (
    %QR_RO%echo  Atentie: folderul e sincronizat cu OneDrive. Instalarea creeaza mii de fisiere ^(circa 700 MB^)
    %QR_RO%echo  pe care OneDrive le-ar urca in cloud. Mai bine: muta folderul in Descarcari sau in C:\quant_risk.
    %QR_EN%echo  Warning: the folder is synced with OneDrive. The installation creates thousands of files ^(about 700 MB^)
    %QR_EN%echo  that OneDrive would upload to the cloud. Better: move the folder to Downloads or to C:\quant_risk.
    echo.
)
:onedrive_done
if not exist "%QR_UV%" goto no_uv
>>"%QR_LOG%" echo %date% %time%  START_AICI: prima pornire; uv venv
%QR_RO%echo [1/3] Pregatesc Python 3.12 (il caut pe calculator; daca lipseste, il descarc: circa 21 MB) ...
%QR_EN%echo [1/3] Preparing Python 3.12 (looking for it on the computer; if missing, downloading it: about 21 MB) ...
"%QR_UV%" venv "%QR_VENV%" --python 3.12 --clear >>"%QR_LOG%" 2>&1
if not errorlevel 1 goto python_ok
>>"%QR_LOG%" echo %date% %time%  START_AICI: a doua incercare, cu Python descarcat de uv
"%QR_UV%" venv "%QR_VENV%" --python 3.12 --clear --managed-python >>"%QR_LOG%" 2>&1
if errorlevel 1 goto python_failed
:python_ok
%QR_RO%echo       Python 3.12 pregatit.
%QR_EN%echo       Python 3.12 ready.
set "QR_FIRST=1"

:run
"%QR_PY%" "%QR_APP%\tools\installer.py" %*
if errorlevel 1 goto failed
if /i "%~1"=="--doctor" goto end_ok
endlocal
exit /b 0

:doctor_without_env
rem fara mediul aplicatiei: un Python 3.12 gasit de uv (doar citit) ruleaza verificarea; altfel una minima
set "QR_DOCPY="
if exist "%QR_UV%" for /f "delims=" %%P in ('call "%QR_UV%" python find 3.12 --system 2^>nul') do set "QR_DOCPY=%%P"
if defined QR_DOCPY (
    "%QR_DOCPY%" "%QR_APP%\tools\installer.py" --doctor
    goto end_ok
)
set "QR_DOC=%QR_ROOT%\doctor.txt"
> "%QR_DOC%" echo # quant_risk --doctor (fara Python / without Python: verificare minima / minimal check)
>>"%QR_DOC%" ver
>>"%QR_DOC%" echo Python 3.12: negasit pe calculator si nedescarcat inca / not found on the computer and not downloaded yet
if exist "%QR_UV%" ("%QR_UV%" --version >>"%QR_DOC%" 2>&1) else (>>"%QR_DOC%" echo uv: LIPSESTE / MISSING - program\uv)
for %%U in (https://pypi.org/simple/pip/ https://files.pythonhosted.org/ https://releases.astral.sh/ https://github.com/ https://query1.finance.yahoo.com/) do (
    "%SystemRoot%\System32\curl.exe" -s -o nul -m 10 %%U >nul 2>&1 && (>>"%QR_DOC%" echo %%U : raspunde / responds) || (>>"%QR_DOC%" echo %%U : NU raspunde / NOT responding)
)
type "%QR_DOC%"
echo.
%QR_RO%echo Am scris doctor.txt langa START_AICI.bat. Pentru o problema, deschide un issue si descrie ce ai facut; poti copia din doctor.txt (nu contine cai sau nume).
%QR_EN%echo I wrote doctor.txt next to START_AICI.bat. For a problem, open an issue and describe what you did; you can copy from doctor.txt (it has no paths or names).
goto end_ok

:not_extracted
echo.
%QR_RO%echo  Nu gasesc programul langa acest fisier. Probabil l-ai pornit direct din arhiva .zip.
%QR_RO%echo  Dezarhiveaza mai intai tot pachetul: clic dreapta pe fisierul .zip - "Extrage tot...",
%QR_RO%echo  apoi deschide folderul extras si da dublu-click pe START_AICI.bat de acolo.
%QR_EN%echo  The program is not next to this file. You probably started it straight from the .zip archive.
%QR_EN%echo  First extract the whole package: right-click the .zip file - "Extract All...",
%QR_EN%echo  then open the extracted folder and double-click START_AICI.bat there.
goto end_pause

:not_writable
echo.
%QR_RO%echo  Nu pot scrie in folderul programului (de exemplu in "Program Files" sau pe un stick protejat).
%QR_RO%echo  Muta folderul in Documente, Descarcari sau C:\quant_risk, apoi porneste din nou START_AICI.bat.
%QR_EN%echo  I cannot write to the program folder (for example in "Program Files" or on a protected USB stick).
%QR_EN%echo  Move the folder to Documents, Downloads or C:\quant_risk, then start START_AICI.bat again.
goto end_pause

:no_uv
echo.
%QR_RO%echo  Nu gasesc uv (nici program\uv\uv.exe, nici in PATH).
%QR_RO%echo  Din sursa (git clone): instaleaza uv - https://docs.astral.sh/uv/ - apoi deschide o fereastra noua
%QR_RO%echo  de terminal si porneste din nou START_AICI.bat.
%QR_RO%echo  Din pachetul beta: program\uv\uv.exe lipseste (pachetul e incomplet sau antivirusul l-a mutat in carantina).
%QR_RO%echo  Dezarhiveaza din nou tot pachetul; daca se repeta, verifica antivirusul.
%QR_EN%echo  uv was not found (neither program\uv\uv.exe nor in PATH).
%QR_EN%echo  From the source (git clone): install uv - https://docs.astral.sh/uv/ - then open a new terminal window
%QR_EN%echo  and start START_AICI.bat again.
%QR_EN%echo  From the beta package: program\uv\uv.exe is missing (the package is incomplete or the antivirus quarantined it).
%QR_EN%echo  Extract the whole package again; if it happens again, check the antivirus.
>>"%QR_LOG%" echo %date% %time%  START_AICI: lipseste uv.exe
goto end_pause

:python_failed
echo.
%QR_RO%echo  Nu am putut pregati Python 3.12. Cel mai des: fara internet sau acces blocat (retea de firma,
%QR_RO%echo  proxy, antivirus). Ce s-a descarcat deja se pastreaza: porneste din nou START_AICI.bat cand ai internet.
%QR_RO%echo  Detalii: data\logs\install.log. Verificare completa: START_AICI.bat --doctor
%QR_EN%echo  I could not prepare Python 3.12. Most often: no internet or blocked access (company network,
%QR_EN%echo  proxy, antivirus). What was already downloaded is kept: start START_AICI.bat again when you are online.
%QR_EN%echo  Details: data\logs\install.log. Full check: START_AICI.bat --doctor
goto end_pause

:failed
echo.
%QR_RO%echo  Pornirea nu a reusit: vezi mesajul de mai sus. Detalii in data\logs\install.log;
%QR_RO%echo  verificare completa: START_AICI.bat --doctor
%QR_EN%echo  The start did not succeed: see the message above. Details in data\logs\install.log;
%QR_EN%echo  full check: START_AICI.bat --doctor

:end_pause
if not defined QR_NO_PAUSE pause
endlocal
exit /b 1

:end_ok
if not defined QR_NO_PAUSE pause
endlocal
exit /b 0
