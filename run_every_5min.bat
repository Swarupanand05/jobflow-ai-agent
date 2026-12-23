@echo off
cd /d "f:\job agent"
if not exist "output" mkdir "output"

echo. >> "output\scheduler.log"
echo ==== [%DATE% %TIME%] 5-Minute Job Agent Tick (Draft-Only Mode) ==== >> "output\scheduler.log"

REM Safe background cycle: lockfile -> data\inbox\ -> rate-limited find -> tailor .docx -> Gmail Drafts ONLY (never auto-sends).
python agent.py tick --limit 5 >> "output\scheduler.log" 2>&1
