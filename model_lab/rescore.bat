@echo off
chcp 65001 >nul
cd /d "%~dp0"
title ReplyBot - pereschet testa
echo.
echo  ReplyBot: pereschet proshlogo testa po novym pravilam (BEZ zaprosov, besplatno)
echo.
where py >nul 2>nul && (set PY=py) || (set PY=python)
%PY% lab.py --rescore %*
echo.
if exist "results\report.html" start "" "results\report.html"
pause
