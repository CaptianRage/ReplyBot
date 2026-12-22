@echo off
chcp 65001 >nul
cd /d "%~dp0"
title ReplyBot - test modeley Venice / OpenRouter
echo.
echo  ReplyBot: test modeley Venice / OpenRouter (otvety i foto)
echo  Klyuchi beru iz bota (shesterenka). Foto - iz papki model_lab\photos (1-3 shtuki)
echo.
where py >nul 2>nul && (set PY=py) || (set PY=python)
%PY% -c "import requests, PIL" 2>nul || %PY% -m pip install requests Pillow
%PY% lab.py %*
echo.
if exist "results\report.html" start "" "results\report.html"
pause
