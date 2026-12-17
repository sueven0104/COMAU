@echo off
setlocal
pushd "%~dp0" || exit /b 1
title QuoteIntel - %1
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m app.launcher %1
) else (
    where py.exe >nul 2>nul
    if errorlevel 1 (
        python -m app.launcher %1
    ) else (
        py -3 -m app.launcher %1
    )
)
set "result=%errorlevel%"
popd
if not defined QUOTEINTEL_NO_BROWSER (
    if not "%result%"=="0" pause
    if "%result%"=="0" if "%1"=="reset" pause
)
exit /b %result%
