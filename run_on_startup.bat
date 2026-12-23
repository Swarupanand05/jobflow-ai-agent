@echo off
cd /d "f:\job agent"
if not exist "output" mkdir "output"

echo. >> "output\startup.log"
echo ==== [%DATE% %TIME%] Job Agent Startup Run (Review-First Mode) ==== >> "output\startup.log"

REM Wait briefly for Wi-Fi / internet and Ollama service to start after login
timeout /t 45 /nobreak >nul

REM Safe default: discover, analyze, tailor resumes, and create drafts ONLY (never auto-send on startup).
python agent.py find >> "output\startup.log" 2>&1
python agent.py analyze --limit 5 --email-mode draft >> "output\startup.log" 2>&1
python agent.py export >> "output\startup.log" 2>&1

echo ==== [%DATE% %TIME%] Finished (approve jobs manually before sending) ==== >> "output\startup.log"
