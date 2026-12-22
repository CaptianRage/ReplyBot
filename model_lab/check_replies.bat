@echo off
chcp 65001 >nul
cd /d "%~dp0"
title ReplyBot - proverka otvetov na chatah
echo.
echo  ReplyBot: bot celikom (snimok - OCR - model) na 8 vydumannyh chatah v stile tvoih saytov
echo  Model i klyuchi beru iz bota. Stoit menshe centa.
echo.
where py >nul 2>nul && (set PY=py) || (set PY=python)
%PY% lab.py --scenes %*
echo.
if exist "results\scenes_report.html" start "" "results\scenes_report.html"
pause
