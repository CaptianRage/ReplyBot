@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title ReplyBot 1.0.10 - ustanovka
echo.
echo  ==========================================
echo    ReplyBot 1.0.10 - ustanovka v odin klik
echo  ==========================================
echo.

rem ---------- 1. Python (luchshe 3.12: dlya nego est vse biblioteki) ----------
set PY=
for %%V in (3.12 3.13 3.11 3.10) do (
  if not defined PY (
    py -%%V -c "import sys" >nul 2>nul && set PY=py -%%V
  )
)
if defined PY goto have_py
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if not errorlevel 1 set PY=py -3
if defined PY goto have_py
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if not errorlevel 1 set PY=python
if defined PY goto have_py
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if defined PY goto have_py

echo  Python ne nayden - stavlyu Python 3.12 (1-3 minuty)...
where winget >nul 2>nul
if errorlevel 1 goto no_winget
winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if defined PY goto have_py

:no_winget
echo.
echo  Ne poluchilos postavit Python avtomaticheski.
echo  Seychas otkroetsya sayt python.org: skachay Python 3.12 dlya Windows,
echo  pri ustanovke POSTAV GALOCHKU "Add python.exe to PATH",
echo  potom snova zapusti INSTALL.bat
start "" "https://www.python.org/downloads/windows/"
echo.
pause
exit /b 1

:have_py
echo  Python:
%PY% --version
echo.

rem ---------- 2. biblioteki ----------
echo  [1/3] Osnovnye biblioteki (nuzhen internet)...
%PY% -m pip install --disable-pip-version-check --upgrade pip >nul 2>nul
%PY% -m pip install --disable-pip-version-check mss requests pynput Pillow
if errorlevel 1 goto pip_fail
echo.
echo  [2/3] OCR i okno (v pervyy raz 2-5 minut)...
%PY% -m pip install --disable-pip-version-check "rapidocr>=3.0" onnxruntime pytesseract
if errorlevel 1 echo  !! OCR ne vstal - bot vse ravno rabotaet: model chitaet chat po snimku.
%PY% -m pip install --disable-pip-version-check pywebview pystray
if errorlevel 1 echo  !! Novoe okno ne vstalo - budet obychnoe okno, ono tozhe rabochee.
goto pip_ok
:pip_fail
echo.
echo  !! Osnovnye biblioteki ne ustanovilis. Prover internet i zapusti INSTALL.bat eshche raz.
echo     Esli ne pomogaet - prishli tekst vyshe.
pause
exit /b 1
:pip_ok
echo.

rem ---------- 3. nastroyka: config, proverka, yarlyk ----------
echo  [3/3] Nastroyka...
%PY% replybot.py --install
echo.
echo  ==========================================
echo    Gotovo!
echo  ==========================================
echo   1. Zapuskay yarlyk "ReplyBot" na rabochem stole
echo      (ili dvoynoy klik po ReplyBot.pyw v etoy papke).
echo   2. Poyavitsya rozovyy kruzhok. Klikni po nemu i vydeli chat.
echo   3. V okne bota nazhmi shesterenku vverhu, vstav klyuch Venice
echo      ili OpenRouter, nazhmi "Sokhranit", potom "Proverit".
echo.
choice /c YN /m " Zapustit ReplyBot seychas"
if errorlevel 2 goto end
%PY% replybot.py --launch
:end
echo.
pause
