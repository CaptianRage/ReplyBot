@echo off
rem ReplyBot without console window (use if double-click on ReplyBot.pyw does not work)
cd /d "%~dp0"
where pyw >nul 2>nul && (start "" pyw replybot.py) || (start "" pythonw replybot.py)
