from __future__ import annotations

import csv
import hashlib
import json
import re
import shutil
import sqlite3
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_key TEXT UNIQUE NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual',
    title TEXT NOT NULL,
    company TEXT NOT NULL,
    location TEXT NOT NULL DEFAULT '',
    work_mode TEXT NOT NULL DEFAULT 'unknown',
    job_type TEXT NOT NULL DEFAULT 'unknown',
    compensation TEXT NOT NULL DEFAULT 'Not disclosed',
    comp_disclosed INTEGER NOT NULL DEFAULT 0,
    url TEXT NOT NULL DEFAULT '',
    recruiter_email TEXT NOT NULL DEFAULT '',
    recipient_verified INTEGER NOT NULL DEFAULT 0,
    recipient_source TEXT NOT NULL DEFAULT '',
    jd_text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new',
    match_score INTEGER,
    score_breakdown_json TEXT,
    analysis_json TEXT,
    resume_path TEXT,
    prep_path TEXT,
    email_path TEXT,
    posted_at TEXT NOT NULL DEFAULT '',
    expires_at TEXT NOT NULL DEFAULT '',
    approved_at TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS email_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL,
    recipient TEXT NOT NULL,
    company_norm TEXT NOT NULL,
    domain TEXT NOT NULL,
    message_id TEXT UNIQUE NOT NULL,
    attempted_at TEXT NOT NULL,
    result TEXT NOT NULL,
    smtp_error TEXT NOT NULL DEFAULT '',
    resume_path TEXT NOT NULL DEFAULT '',
    email_hash TEXT NOT NULL DEFAULT '',
    approved_at TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (job_id) REFERENCES jobs(id)
);

CREATE TABLE IF NOT EXISTS source_health (
    source TEXT PRIMARY KEY,
    last_run_at TEXT NOT NULL,
    fetched_count INTEGER NOT NULL DEFAULT 0,
    ok INTEGER NOT NULL DEFAULT 1,
    error TEXT NOT NULL DEFAULT ''
);
"""

MIGRATION_COLUMNS = {
    "comp_disclosed": "INTEGER NOT NULL DEFAULT 0",
    "recipient_verified": "INTEGER NOT NULL DEFAULT 0",
    "recipient_source": "TEXT NOT NULL DEFAULT ''",
    "score_breakdown_json": "TEXT",
    "posted_at": "TEXT NOT NULL DEFAULT ''",
    "expires_at": "TEXT NOT NULL DEFAULT ''",
    "approved_at": "TEXT NOT NULL DEFAULT ''",
}

TRACKING_QUERY_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "mc_cid", "mc_eid", "ref", "trk", "source", "gh_src",
    "lever-source", "currentjobid",
}


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _now() -> str:
    return _now_dt().isoformat(timespec="seconds")


def canonicalize_url(url: str) -> str:
    """Strip tracking query params, fragments, and trailing slashes for reliable dedupe."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urllib.parse.urlsplit(raw)
    if not parsed.scheme or not parsed.netloc:
        return raw.lower().rstrip("/")
    params = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_QUERY_PARAMS and not k.lower().startswith("utm_")
    ]
    params.sort()
    clean_query = urllib.parse.urlencode(params)
    clean_path = re.sub(r"/{2,}", "/", parsed.path).rstrip("/")
    return urllib.parse.urlunsplit(
        (parsed.scheme.lower(), parsed.netloc.lower().removeprefix("www."), clean_path, clean_query, "")
    )


def normalize_company(company: str) -> str:
    s = re.sub(r"\b(pvt\.?|private|ltd\.?|limited|inc\.?|llc|solutions|technologies|india)\b", "", (company or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", s).strip() or (company or "").strip().lower()


def email_domain(addr: str) -> str:
    addr = (addr or "").strip().lower()
    return addr.split("@", 1)[1] if "@" in addr else ""


def make_job_key(job: dict[str, Any]) -> str:
    url = canonicalize_url(job.get("url") or "")
    raw = url if url else "|".join(
        [
            normalize_company(job.get("company") or ""),
            (job.get("title") or "").strip().lower(),
            (job.get("location") or "").strip().lower(),
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _migrate_jobs_table(conn: sqlite3.Connection) -> None:
    existing_cols = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    for col, col_def in MIGRATION_COLUMNS.items():
        if col not in existing_cols:
            conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} {col_def}")
    conn.commit()


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migrate_jobs_table(conn)
    return conn


def upsert_job(conn: sqlite3.Connection, job: dict[str, Any]) -> tuple[int, bool]:
    """Insert job if new, return (id, inserted)."""
    canon_url = canonicalize_url(job.get("url") or "")
    job_with_canon = {**job, "url": canon_url}
    key = make_job_key(job_with_canon)
    existing = conn.execute("SELECT id FROM jobs WHERE job_key = ?", (key,)).fetchone()
    if existing:
        return int(existing["id"]), False

    now = _now()
    breakdown = job.get("score_breakdown_json")
    if breakdown is not None and not isinstance(breakdown, str):
        breakdown = json.dumps(breakdown, ensure_ascii=False)

    cur = conn.execute(
        """
        INSERT INTO jobs (
            job_key, source, title, company, location, work_mode, job_type,
            compensation, comp_disclosed, url, recruiter_email, recipient_verified,
            recipient_source, jd_text, status, score_breakdown_json, posted_at,
            expires_at, notes, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            key,
            job.get("source") or "manual",
            (job.get("title") or "Untitled Role").strip(),
            (job.get("company") or "Unknown Company").strip(),
            (job.get("location") or "").strip(),
            (job.get("work_mode") or "unknown").strip().lower(),
            (job.get("job_type") or "unknown").strip().lower(),
            (job.get("compensation") or "Not disclosed").strip(),
            1 if job.get("comp_disclosed") else 0,
            canon_url,
            (job.get("recruiter_email") or "").strip(),
            1 if job.get("recipient_verified") else 0,
            (job.get("recipient_source") or "").strip(),
            (job.get("jd_text") or "").strip(),
            job.get("status") or "new",
            breakdown,
            (job.get("posted_at") or "").strip(),
            (job.get("expires_at") or "").strip(),
            job.get("notes") or "",
            now,
            now,
        ),
    )
    conn.commit()
    return int(cur.lastrowid), True


def get_job(conn: sqlite3.Connection, job_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return dict(row) if row else None


def get_jobs(
    conn: sqlite3.Connection,
    status: str | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    query = "SELECT * FROM jobs"
    params: list[Any] = []
    if status:
        query += " WHERE status = ?"
        params.append(status)
    query += " ORDER BY COALESCE(match_score, -1) DESC, id DESC"
    if limit:
        query += " LIMIT ?"
        params.append(limit)
    rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


def update_job(conn: sqlite3.Connection, job_id: int, **fields: Any) -> None:
    allowed = {
        "status",
        "match_score",
        "score_breakdown_json",
        "analysis_json",
        "resume_path",
        "prep_path",
        "email_path",
        "recruiter_email",
        "recipient_verified",
        "recipient_source",
        "compensation",
        "comp_disclosed",
        "posted_at",
        "expires_at",
        "approved_at",
        "notes",
    }
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return
    for jkey in ("analysis_json", "score_breakdown_json"):
        if jkey in updates and updates[jkey] is not None and not isinstance(updates[jkey], str):
            updates[jkey] = json.dumps(updates[jkey], ensure_ascii=False)
    for bkey in ("recipient_verified", "comp_disclosed"):
        if bkey in updates:
            updates[bkey] = 1 if updates[bkey] else 0
    updates["updated_at"] = _now()
    set_clause = ", ".join(f"{k} = ?" for k in updates)
    conn.execute(f"UPDATE jobs SET {set_clause} WHERE id = ?", [*updates.values(), job_id])
    conn.commit()


def record_email_attempt(
    conn: sqlite3.Connection,
    *,
    job_id: int,
    recipient: str,
    company: str,
    message_id: str,
    result: str,
    resume_path: str = "",
    email_hash: str = "",
    approved_at: str = "",
    smtp_error: str = "",
) -> int:
    cur = conn.execute(
        """
        INSERT INTO email_attempts (
            job_id, recipient, company_norm, domain, message_id, attempted_at,
            result, smtp_error, resume_path, email_hash, approved_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            job_id,
            recipient.strip().lower(),
            normalize_company(company),
            email_domain(recipient),
            message_id,
            _now(),
            result,
            smtp_error[:500],
            resume_path,
            email_hash,
            approved_at,
        ),
    )
    conn.commit()
    return int(cur.lastrowid)


def update_email_attempt(conn: sqlite3.Connection, attempt_id: int, result: str, smtp_error: str = "") -> None:
    conn.execute(
        "UPDATE email_attempts SET result = ?, smtp_error = ? WHERE id = ?",
        (result, smtp_error[:500], attempt_id),
    )
    conn.commit()


def count_sent_today(conn: sqlite3.Connection) -> int:
    today_prefix = _now_dt().strftime("%Y-%m-%d")
    row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM email_attempts WHERE result = 'sent' AND attempted_at LIKE ?",
        (f"{today_prefix}%",),
    ).fetchone()
    # Also count legacy jobs marked 'sent' today before email_attempts existed.
    legacy = conn.execute(
        """
        SELECT COUNT(*) AS cnt FROM jobs j
        WHERE j.status = 'sent' AND j.updated_at LIKE ?
          AND NOT EXISTS (SELECT 1 FROM email_attempts a WHERE a.job_id = j.id AND a.result = 'sent')
        """,
        (f"{today_prefix}%",),
    ).fetchone()
    return int(row["cnt"]) + int(legacy["cnt"])


def count_job_attempts(conn: sqlite3.Connection, job_id: int) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM email_attempts WHERE job_id = ? AND result IN ('pending', 'sent', 'failed')",
        (job_id,),
    ).fetchone()
    return int(row["cnt"])


def has_sent_or_pending_attempt(conn: sqlite3.Connection, job_id: int) -> bool:
    """Idempotency guard: prevent resend if an attempt is already sent or timed out in-flight ('pending')."""
    row = conn.execute(
        "SELECT id FROM email_attempts WHERE job_id = ? AND result IN ('pending', 'sent') LIMIT 1",
        (job_id,),
    ).fetchone()
    return row is not None


def company_recently_contacted(
    conn: sqlite3.Connection,
    recipient: str,
    company: str,
    cooldown_days: int = 30,
) -> bool:
    """Block outreach to same normalized company, same email domain (non-freemail), or same address within cooldown."""
    comp_norm = normalize_company(company)
    dom = email_domain(recipient)
    freemail = {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "icloud.com", "protonmail.com"}
    cutoff = (_now_dt() - timedelta(days=cooldown_days)).isoformat(timespec="seconds")

    if recipient:
        row = conn.execute(
            "SELECT id FROM email_attempts WHERE recipient = ? AND result IN ('pending', 'sent') AND attempted_at >= ? LIMIT 1",
            (recipient.strip().lower(), cutoff),
        ).fetchone()
        if row:
            return True
    if comp_norm:
        row = conn.execute(
            "SELECT id FROM email_attempts WHERE company_norm = ? AND result IN ('pending', 'sent') AND attempted_at >= ? LIMIT 1",
            (comp_norm, cutoff),
        ).fetchone()
        if row:
            return True
    if dom and dom not in freemail:
        row = conn.execute(
            "SELECT id FROM email_attempts WHERE domain = ? AND result IN ('pending', 'sent') AND attempted_at >= ? LIMIT 1",
            (dom, cutoff),
        ).fetchone()
        if row:
            return True

    # Backward compatibility with legacy jobs marked 'sent' before email_attempts existed.
    legacy = conn.execute(
        "SELECT company, recruiter_email, updated_at FROM jobs WHERE status = 'sent' AND updated_at >= ?",
        (cutoff,),
    ).fetchall()
    for r in legacy:
        if normalize_company(r["company"]) == comp_norm:
            return True
        if recipient and (r["recruiter_email"] or "").strip().lower() == recipient.strip().lower():
            return True
        if dom and dom not in freemail and email_domain(r["recruiter_email"] or "") == dom:
            return True
    return False


def already_emailed_recipient(conn: sqlite3.Connection, recipient: str, company: str) -> bool:
    """Backward-compatible wrapper around company_recently_contacted."""
    return company_recently_contacted(conn, recipient, company, cooldown_days=3650)


def log_source_health(conn: sqlite3.Connection, source: str, fetched_count: int, ok: bool, error: str = "") -> None:
    conn.execute(
        """
        INSERT INTO source_health (source, last_run_at, fetched_count, ok, error)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(source) DO UPDATE SET
            last_run_at = excluded.last_run_at,
            fetched_count = excluded.fetched_count,
            ok = excluded.ok,
            error = excluded.error
        """,
        (source, _now(), int(fetched_count), 1 if ok else 0, (error or "")[:400]),
    )
    conn.commit()


def get_source_health(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM source_health ORDER BY source").fetchall()
    return [dict(r) for r in rows]


def cleanup_old_outputs(conn: sqlite3.Connection, output_dir: Path, retention_days: int = 30, dry_run: bool = False) -> list[Path]:
    """Delete generated output folders for terminal jobs older than retention_days."""
    cutoff = (_now_dt() - timedelta(days=retention_days)).isoformat(timespec="seconds")
    rows = conn.execute(
        """
        SELECT id, resume_path FROM jobs
        WHERE status IN ('skipped', 'rejected', 'expired', 'sent')
          AND updated_at < ?
          AND resume_path IS NOT NULL
        """,
        (cutoff,),
    ).fetchall()
    removed: list[Path] = []
    for r in rows:
        folder = Path(r["resume_path"]).parent
        if folder.is_dir() and output_dir.resolve() in folder.resolve().parents:
            removed.append(folder)
            if not dry_run:
                shutil.rmtree(folder, ignore_errors=True)
                update_job(conn, int(r["id"]), resume_path="", email_path="", prep_path="")
    return removed


def export_csv(conn: sqlite3.Connection, out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    rows = get_jobs(conn)
    cols = [
        "id",
        "status",
        "match_score",
        "recipient_verified",
        "recipient_source",
        "approved_at",
        "title",
        "company",
        "location",
        "work_mode",
        "job_type",
        "compensation",
        "comp_disclosed",
        "posted_at",
        "recruiter_email",
        "url",
        "resume_path",
        "prep_path",
        "email_path",
        "source",
        "notes",
        "updated_at",
    ]
    with out_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=cols)
        writer.writeheader()
        for r in rows:
            writer.writerow({c: r.get(c, "") for c in cols})
    return out_path
