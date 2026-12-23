from __future__ import annotations

import hashlib
import imaplib
import re
import smtplib
import time
from email.message import EmailMessage
from pathlib import Path

from config import Config

DOCX_MIME = ("application", "vnd.openxmlformats-officedocument.wordprocessingml.document")
EMAIL_VALID_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def make_message_id(job_id: int, recipient: str, subject: str, body: str) -> str:
    """Deterministic RFC-2822 Message-ID for idempotency and audit tracking."""
    digest = hashlib.sha256(f"{job_id}|{recipient.lower()}|{subject}|{body}".encode("utf-8")).hexdigest()[:16]
    return f"<job-{job_id}-{digest}@local.jobagent>"


def hash_email_content(recipient: str, subject: str, body: str) -> str:
    return hashlib.sha256(f"{recipient.lower()}|{subject}|{body}".encode("utf-8")).hexdigest()[:24]


def build_email_message(
    sender: str,
    recipient: str,
    subject: str,
    body: str,
    attachment_path: Path | None = None,
    message_id: str | None = None,
) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = sender or "your.email@gmail.com"
    if recipient:
        msg["To"] = recipient.strip()
    msg["Subject"] = subject.strip()
    if message_id:
        msg["Message-ID"] = message_id
    msg.set_content(body.strip() + "\n")
    if attachment_path and attachment_path.is_file():
        msg.add_attachment(
            attachment_path.read_bytes(),
            maintype=DOCX_MIME[0],
            subtype=DOCX_MIME[1],
            filename=attachment_path.name,
        )
    return msg


def save_local_email(msg: EmailMessage, out_dir: Path, body: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    eml_path = out_dir / "email.eml"
    eml_path.write_bytes(msg.as_bytes())
    txt_path = out_dir / "email.txt"
    txt_path.write_text(
        f"To: {msg['To'] or ''}\nSubject: {msg['Subject']}\n\n{body.strip()}\n",
        encoding="utf-8",
    )
    return eml_path


def _detect_gmail_drafts_folder(imap: imaplib.IMAP4_SSL) -> str:
    status, mailboxes = imap.list()
    if status == "OK" and mailboxes:
        for line in mailboxes:
            decoded = line.decode("utf-8", errors="replace")
            if r"\Drafts" in decoded:
                parts = decoded.split(' "/" ')
                if len(parts) == 2:
                    return parts[1].strip().strip('"')
    return "[Gmail]/Drafts"


def save_gmail_draft(msg: EmailMessage, cfg: Config) -> str:
    if not (cfg.gmail_address and cfg.gmail_app_password):
        raise RuntimeError("GMAIL_ADDRESS and GMAIL_APP_PASSWORD must be set in .env to save Gmail drafts.")
    with imaplib.IMAP4_SSL("imap.gmail.com", 993) as imap:
        imap.login(cfg.gmail_address, cfg.gmail_app_password)
        folder = _detect_gmail_drafts_folder(imap)
        mailbox = f'"{folder}"' if " " in folder and not folder.startswith('"') else folder
        res, data = imap.append(
            mailbox,
            r"(\Draft)",
            imaplib.Time2Internaldate(time.time()),
            msg.as_bytes(),
        )
        if res != "OK":
            raise RuntimeError(f"Gmail IMAP draft append failed: {res} {data}")
    return folder


def send_smtp_email(msg: EmailMessage, cfg: Config) -> None:
    if not (cfg.gmail_address and cfg.gmail_app_password):
        raise RuntimeError("GMAIL_ADDRESS and GMAIL_APP_PASSWORD must be set in .env to send via SMTP.")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
        smtp.login(cfg.gmail_address, cfg.gmail_app_password)
        smtp.send_message(msg)


def dispatch_email(
    *,
    cfg: Config,
    recipient: str,
    subject: str,
    body: str,
    attachment_path: Path,
    out_dir: Path,
    mode: str,
    match_score: int,
    job_id: int = 0,
    already_sent: bool = False,
    company_on_cooldown: bool = False,
    confirm_send: bool = False,
    approved: bool = False,
    recipient_verified: bool = False,
    job_open: bool = True,
    truthful: bool = True,
    email_truthful: bool = True,
    one_page: bool = True,
    ats_score: int | None = None,
    sent_today: int = 0,
    attempt_count: int = 0,
    message_id: str | None = None,
) -> tuple[str, Path, str]:
    """Save locally and optionally save Gmail draft or send via SMTP with strict review-first gates.

    Returns (result_status, eml_path, detail_message).
    result_status is one of: 'local', 'drafted', 'sent', 'blocked'.
    """
    sender = cfg.gmail_address or "your.email@gmail.com"
    msg_id = message_id or make_message_id(job_id, recipient, subject, body)
    msg = build_email_message(sender, recipient, subject, body, attachment_path, message_id=msg_id)
    eml_path = save_local_email(msg, out_dir, body)

    if mode == "local":
        return "local", eml_path, f"Saved local email draft: {eml_path}"

    valid_recipient = bool(recipient and EMAIL_VALID_RE.match(recipient.strip()))

    if mode == "draft":
        if not (cfg.gmail_address and cfg.gmail_app_password):
            return "local", eml_path, "Gmail credentials not set; saved email locally as .eml/.txt."
        folder = save_gmail_draft(msg, cfg)
        return "drafted", eml_path, f"Saved draft with attachment in Gmail folder {folder}."

    if mode == "send":
        if not confirm_send:
            return "blocked", eml_path, "Send blocked: pass --send-now to confirm real SMTP sending."
        if not approved:
            return "blocked", eml_path, "Send blocked: job not explicitly approved. Run `python agent.py approve --job-id <ID>` first."
        if not recipient_verified:
            return "blocked", eml_path, "Send blocked: recipient email not verified. Run `python agent.py verify-recipient --job-id <ID>` first."
        if not job_open:
            return "blocked", eml_path, "Send blocked: job appears expired or closed."
        if not truthful:
            return "blocked", eml_path, "Send blocked: resume failed zero-hallucination truthfulness check."
        if not email_truthful:
            return "blocked", eml_path, "Send blocked: email body/subject failed truthfulness check."
        if not one_page:
            return "blocked", eml_path, "Send blocked: fresher resume exceeds 1 page."
        if ats_score is not None and ats_score < cfg.target_ats_score:
            return "blocked", eml_path, f"Send blocked: internal quality score {ats_score} < TARGET_ATS_SCORE {cfg.target_ats_score}."
        if not valid_recipient:
            return "blocked", eml_path, f"Send blocked: missing or invalid recruiter email ('{recipient}')."
        if recipient.lower().endswith(".example.com"):
            return "blocked", eml_path, "Send blocked: sample/example.com address."
        if match_score < cfg.min_match_score:
            return "blocked", eml_path, f"Send blocked: match score {match_score} < MIN_MATCH_SCORE {cfg.min_match_score}."
        if already_sent:
            return "blocked", eml_path, "Send blocked: an attempt for this job is already sent or pending (idempotency guard)."
        if company_on_cooldown:
            return "blocked", eml_path, f"Send blocked: company/domain contacted within last {cfg.company_cooldown_days} days."
        if sent_today >= cfg.daily_send_limit:
            return "blocked", eml_path, f"Send blocked: daily send limit ({cfg.daily_send_limit}) reached."
        if attempt_count >= cfg.max_send_attempts:
            return "blocked", eml_path, f"Send blocked: max send attempts ({cfg.max_send_attempts}) reached."
        send_smtp_email(msg, cfg)
        return "sent", eml_path, f"Sent email with updated resume to {recipient} (Message-ID: {msg_id})."

    raise ValueError(f"Unknown email mode '{mode}'.")
