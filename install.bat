@echo off
rem Vechiul install.bat (pana la 0.9.1) e acum doar un alias: instalarea si pornirea sunt in START_AICI.bat
rem (un singur dublu-click; in pachet, START_AICI.bat sta langa folderul program\).
if exist "%~dp0START_AICI.bat" (
    call "%~dp0START_AICI.bat" %*
) else (
    call "%~dp0..\START_AICI.bat" %*
)
exit /b %errorlevel%
