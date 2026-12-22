@echo off
chcp 65001 >nul
cd /d "%~dp0"
title ReplyBot - test foto
echo.
echo  ReplyBot: test TOLKO foto (foto + zadanie v odnom zaprose, kak v bote)
echo  Foto beru iz papki model_lab\photos
if not exist photos mkdir photos
echo.
where py >nul 2>nul && (set PY=py) || (set PY=python)
%PY% -c "import requests, PIL" 2>nul || %PY% -m pip install requests Pillow
%PY% lab.py --only photo %*
echo.
if exist "results\report.html" start "" "results\report.html"
pause
