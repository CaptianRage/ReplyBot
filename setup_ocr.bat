@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === ReplyBot: установка всего нужного ===
where py >nul 2>nul && (set PY=py) || (set PY=python)
%PY% -m pip install --upgrade mss requests pynput Pillow pytesseract rapidocr onnxruntime pywebview pystray
%PY% replybot.py --setup-ocr
echo.
pause
