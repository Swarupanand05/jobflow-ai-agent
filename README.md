# .NET / C# / SQL / React / MERN Fresher & Intern Job Agent

A standalone, **review-first** Python CLI agent that discovers fresher & internship roles, scores fit across structured criteria, tailors readable 1-page-targeted `.docx` resumes **truthfully**, analyzes every JD with an interview prep guide, tracks applications & send attempts in SQLite, and prepares **Gmail Drafts** — requiring **explicit recipient verification and per-job approval** before any SMTP email is ever sent.

## Key Safeguards
- **Review-First Workflow:** `find` → `analyze` (creates drafts only, sets `ready_for_review`) → `verify-recipient` → `approve` → `email --mode send --send-now`. Startup scheduling **never** auto-sends emails.
- **Recipient Verification:** Rejects `noreply@`, `privacy@`, `legal@`, `support@`, and ATS/vendor domains. Requires explicit manual verification, company domain match, or `"apply by email"` / `"send your resume"` label context.
- **Internal Resume Quality Score (NOT an External ATS Guarantee):** Evaluates structure, single-column hygiene, readable **`>= 9.0pt`** body font, 1-page fit (uses **LibreOffice PDF page count** when installed, otherwise clearly labeled heuristic estimate), and truthful JD keyword alignment. Always preview the `.docx`/PDF before sending.
- **Prompt-Injection & Fact-Grounding Defenses:** Wraps untrusted JDs in `<untrusted_job_description>` tags, validates every LLM response schema (with 1 repair retry), isolates per-job batch errors, and audits **both the resume and the generated email** for unverified skills or numbers.
- **Email Idempotency & Limits:** Tracks every attempt in `email_attempts` with deterministic `Message-ID`, blocks resends while `pending`/`sent` (safe against SMTP timeouts), enforces daily send caps (`DAILY_SEND_LIMIT=5`), company/domain cooldowns (`COMPANY_COOLDOWN_DAYS=30`), and max attempts (`MAX_SEND_ATTEMPTS=2`).
- **Privacy & Retention:** `.gitignore` protects `.env`, `data/jobs.db`, `data/profile.json`, `data/base_resume.docx`, and `output/`. Run `python agent.py clean --days 30` to prune old generated files.

## Setup
1. Install dependency (only `python-docx`; everything else is Python stdlib):
   ```powershell
   pip install -r requirements.txt
   ```
2. Initialize workspace & edit `.env`:
   ```powershell
   python agent.py init
   ```
   - Local Ollama (offline): `ollama pull qwen2.5:7b` (or `llama3.2:3b`). With `LLM_PROVIDER=auto`, cloud keys are used if set, otherwise local Ollama.
   - India job search (recommended): free `ADZUNA_APP_ID` + `ADZUNA_APP_KEY` from `developer.adzuna.com`.
   - Gmail Drafts / SMTP: `GMAIL_ADDRESS` + 16-char Google **App Password** (keep `SEND_MODE=draft`).

## Usage
```powershell
# 1) Discover jobs & check source health
python agent.py find
python agent.py health

# 2) Analyze pending JDs -> generates tailored .docx, prep.md, and drafts (ready_for_review)
python agent.py analyze --limit 5

# 3) Review, verify recipient, approve, and explicitly send
python agent.py list
python agent.py verify-recipient --job-id 1 --email hr@company.com --source manual
python agent.py approve --job-id 1
python agent.py email --job-id 1 --mode send --send-now

# 4) Track, export, and clean old outputs
python agent.py status --job-id 1 --set applied
python agent.py export
python agent.py clean --days 30 --dry-run
```

## Background Automation (Startup & Every 5 Minutes — Draft-Only)
- **At Login:** [run_on_startup.bat](run_on_startup.bat) (`DotNetJobAgent_OnLogon`).
- **Every 5 Minutes:** [run_every_5min.bat](run_every_5min.bat) (`DotNetJobAgent_Every5Min`) calls `python agent.py tick --limit 5`:
  1. Single-instance lockfile (`data/agent.lock`) prevents overlapping runs.
  2. Watches `data/inbox/` for newly dropped `.txt` / `.md` / `.json` JDs and processes them on the very next 5-minute tick (archives processed files to `data/inbox/processed/`).
  3. Polls external job APIs at most once per `FETCH_INTERVAL_MINUTES=30` so free API quotas aren't exhausted or `429`-banned.
  4. Tailors readable `.docx` resumes per JD, audits truthfulness, and saves ready-to-send emails into **Gmail Drafts ONLY** — never auto-sends.
```powershell
powershell -ExecutionPolicy Bypass -File "f:\job agent\setup_schedule_5min.ps1"
Get-Content "f:\job agent\output\scheduler.log" -Tail 40
Unregister-ScheduledTask -TaskName 'DotNetJobAgent_Every5Min' -Confirm:$false
```

## Run Tests
```powershell
python -m unittest test_agent.py -v
```
