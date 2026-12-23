from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
INBOX_DIR = DATA_DIR / "inbox"
OUTPUT_DIR = BASE_DIR / "output"
DB_PATH = DATA_DIR / "jobs.db"
PROFILE_PATH = DATA_DIR / "profile.json"
BASE_RESUME_PATH = DATA_DIR / "base_resume.docx"
ENV_PATH = BASE_DIR / ".env"

VALID_SEND_MODES = {"local", "draft", "send"}


def load_dotenv(path: Path = ENV_PATH) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _split_csv(value: str) -> list[str]:
    return [item.strip().lower() for item in value.split(",") if item.strip()]


@dataclass
class Config:
    llm_provider: str = "auto"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str = "https://api.openai.com/v1"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = ""
    ollama_fallback: bool = True

    gmail_address: str = ""
    gmail_app_password: str = ""
    send_mode: str = "draft"

    min_match_score: int = 70
    target_ats_score: int = 90
    min_intern_stipend_inr: int = 15000
    min_fresher_ctc_lpa: float = 4.0

    # Safety & retention controls
    daily_send_limit: int = 5
    company_cooldown_days: int = 30
    max_send_attempts: int = 2
    max_job_age_days: int = 30
    resume_retention_days: int = 30
    fetch_interval_minutes: int = 30
    approved_domains: list[str] = field(default_factory=list)

    locations: list[str] = field(
        default_factory=lambda: [
            "pune",
            "mumbai",
            "thane",
            "hyderabad",
            "remote",
            "work from home",
            "wfh",
            "hybrid",
        ]
    )
    keywords: list[str] = field(
        default_factory=lambda: [
            "dotnet",
            ".net",
            "c#",
            "csharp",
            "sql",
            "asp.net",
            "web api",
            "entity framework",
            "ef core",
            "sql server",
            "ms sql",
            "mvc",
            "blazor",
            "linq",
            "ado.net",
            "react",
            "reactjs",
            "react.js",
            "mern",
            "mongodb",
            "express",
            "express.js",
            "node.js",
            "nodejs",
            "angular",
        ]
    )

    adzuna_app_id: str = ""
    adzuna_app_key: str = ""
    adzuna_country: str = "in"
    jsearch_rapidapi_key: str = ""
    jsearch_rapidapi_host: str = "jsearch.p.rapidapi.com"


def load_config(env_path: Path = ENV_PATH) -> Config:
    load_dotenv(env_path)
    send_mode = os.getenv("SEND_MODE", "draft").strip().lower()
    if send_mode not in VALID_SEND_MODES:
        raise ValueError(f"Invalid SEND_MODE '{send_mode}'. Use one of: {sorted(VALID_SEND_MODES)}")

    cfg = Config(
        llm_provider=os.getenv("LLM_PROVIDER", "auto").strip().lower(),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip(),
        openai_api_key=os.getenv("OPENAI_API_KEY", "").strip(),
        openai_model=os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip(),
        openai_base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/"),
        ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").strip().rstrip("/"),
        ollama_model=os.getenv("OLLAMA_MODEL", "").strip(),
        ollama_fallback=os.getenv("OLLAMA_FALLBACK", "true").strip().lower() in {"1", "true", "yes"},
        gmail_address=os.getenv("GMAIL_ADDRESS", "").strip(),
        gmail_app_password=os.getenv("GMAIL_APP_PASSWORD", "").replace(" ", "").strip(),
        send_mode=send_mode,
        min_match_score=int(os.getenv("MIN_MATCH_SCORE", "70")),
        target_ats_score=int(os.getenv("TARGET_ATS_SCORE", "90")),
        min_intern_stipend_inr=int(os.getenv("MIN_INTERN_STIPEND_INR", "15000")),
        min_fresher_ctc_lpa=float(os.getenv("MIN_FRESHER_CTC_LPA", "4.0")),
        daily_send_limit=int(os.getenv("DAILY_SEND_LIMIT", "5")),
        company_cooldown_days=int(os.getenv("COMPANY_COOLDOWN_DAYS", "30")),
        max_send_attempts=int(os.getenv("MAX_SEND_ATTEMPTS", "2")),
        max_job_age_days=int(os.getenv("MAX_JOB_AGE_DAYS", "30")),
        resume_retention_days=int(os.getenv("RESUME_RETENTION_DAYS", "30")),
        fetch_interval_minutes=int(os.getenv("FETCH_INTERVAL_MINUTES", "30")),
        approved_domains=_split_csv(os.getenv("APPROVED_DOMAINS", "")),
        adzuna_app_id=os.getenv("ADZUNA_APP_ID", "").strip(),
        adzuna_app_key=os.getenv("ADZUNA_APP_KEY", "").strip(),
        adzuna_country=os.getenv("ADZUNA_COUNTRY", "in").strip().lower(),
        jsearch_rapidapi_key=os.getenv("JSEARCH_RAPIDAPI_KEY", "").strip(),
        jsearch_rapidapi_host=os.getenv("JSEARCH_RAPIDAPI_HOST", "jsearch.p.rapidapi.com").strip(),
    )
    if os.getenv("LOCATIONS"):
        cfg.locations = _split_csv(os.getenv("LOCATIONS", ""))
    if os.getenv("KEYWORDS"):
        cfg.keywords = _split_csv(os.getenv("KEYWORDS", ""))
    return cfg
