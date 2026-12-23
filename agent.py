from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import ats
import db
import llm
import mailer
import resume
import sources
from config import (
    BASE_DIR,
    BASE_RESUME_PATH,
    DATA_DIR,
    DB_PATH,
    ENV_PATH,
    INBOX_DIR,
    OUTPUT_DIR,
    PROFILE_PATH,
    load_config,
)


def _slug(text: str, max_len: int = 40) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", text).strip("_").lower()
    return (s[:max_len].strip("_")) or "job"


def _load_profile(path: Path = PROFILE_PATH) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(
            f"Profile not found at {path}. Run `python agent.py init` and update data/profile.json."
        )
    return json.loads(path.read_text(encoding="utf-8"))


def _write_prep_markdown(job: dict[str, Any], analysis: dict[str, Any], out_path: Path) -> Path:
    prep = analysis.get("prep_guide") or {}
    tailored = analysis.get("tailored_resume") or {}
    ats_report = analysis.get("ats_report") or {}
    email_audit = analysis.get("email_audit") or {}
    bd = ats_report.get("breakdown") or {}

    def bullets(items: list[Any] | None) -> str:
        if not items:
            return "- (none)"
        return "\n".join(f"- {item}" for item in items)

    plan_lines = []
    for day, tasks in (prep.get("three_day_plan") or {}).items():
        plan_lines.append(f"### {day}")
        plan_lines.append(bullets(tasks))
    plan_md = "\n\n".join(plan_lines) if plan_lines else "- Customize after reading JD."

    ats_md = ""
    if ats_report:
        truth_status = "PASS (0 fabricated claims)" if ats_report.get("truthful", True) else (
            f"FAIL — skills={ats_report.get('fabricated_skills')}, numbers={ats_report.get('fabricated_numbers')}"
        )
        em_status = "PASS (0 fabricated claims)" if email_audit.get("email_truthful", True) else (
            f"FAIL — skills={email_audit.get('email_fabricated_skills')}, numbers={email_audit.get('email_fabricated_numbers')}"
        )
        ats_md = f"""## Internal Resume Quality Audit (Heuristic — NOT an External ATS Guarantee)
- **Internal Quality Score:** {ats_report.get('quality_score', ats_report.get('ats_score', '?'))}/100 ({'PASS >= ' + str(ats_report.get('target_score', 90)) if ats_report.get('passes_target') else 'NEEDS REVIEW'})
- **Resume Truthfulness Check:** {truth_status}
- **Email Truthfulness Check:** {em_status}
- **1-Page Check:** {'YES' if ats_report.get('one_page') else 'NO'} ({ats_report.get('estimated_pages', '?')} pages via `{ats_report.get('page_count_method', 'estimate_heuristic')}`, {ats_report.get('table_count', 0)} tables)
- **Raw JD Keyword Coverage:** {ats_report.get('raw_jd_keyword_coverage_pct', '?')}% (excludes missing skills not in your profile so resume stays honest)
- **Breakdown:** Format {bd.get('format_and_parsability')} | 1-Page {bd.get('one_page_fit')} | Truthful Keywords {bd.get('truthful_jd_keywords')} | Impact {bd.get('impact_and_completeness')} | Hygiene {bd.get('readability_and_hygiene')}
- **Truthful Keywords Included:** {', '.join(ats_report.get('eligible_keywords_included') or []) or 'None'}
- **Truthful Keywords Missed:** {', '.join(ats_report.get('eligible_keywords_missed') or []) or 'None'}
- **Honest Gaps (not in your profile):** {', '.join(ats_report.get('honest_gap_keywords_not_in_profile') or []) or 'None'}
- **Issues:** {'; '.join(ats_report.get('issues') or []) or 'None'}
- **Tips:** {'; '.join(ats_report.get('tips') or []) or 'None'}

"""

    rec_flag = "VERIFIED" if job.get("recipient_verified") else "UNVERIFIED — manual check required"
    md = f"""# Interview Prep: {job.get('company')} — {job.get('title')}

- **JD Match Score:** {analysis.get('match_score', '?')}/100 ({analysis.get('fit_verdict', 'unknown')})
- **Internal Resume Quality Score:** {ats_report.get('quality_score', ats_report.get('ats_score', '?'))}/100 ({'1 page' if ats_report.get('one_page') else 'over 1 page'}, `{ats_report.get('page_count_method', 'estimate_heuristic')}`)
- **Location / Mode:** {job.get('location')} ({job.get('work_mode')})
- **Type:** {job.get('job_type')}
- **Compensation:** {job.get('compensation')} ({'disclosed' if job.get('comp_disclosed') else 'UNDISCLOSED'}) — {analysis.get('compensation_assessment', '')}
- **Experience Fit:** {analysis.get('experience_fit', '')}
- **Recruiter Email:** {job.get('recruiter_email') or 'Not found in JD'} ({rec_flag}, source: `{job.get('recipient_source') or 'none'}`)
- **Apply URL:** {job.get('url') or 'Not provided'}

{ats_md}## JD Summary
{analysis.get('jd_summary', '')}

## Skill Match Analysis
- **Matched Skills:** {', '.join(analysis.get('matched_skills') or []) or 'None'}
- **Missing / Gap Skills (study these honestly):** {', '.join(analysis.get('missing_skills') or []) or 'None'}

## Resume Tailoring Notes
{bullets(tailored.get('tailoring_notes'))}

## Company & Role Focus
{prep.get('company_focus', '')}

### Role Expectations
{bullets(prep.get('role_expectations'))}

## Technical Topics to Revise (.NET / C# / React / API)
{bullets(prep.get('technical_topics'))}

## SQL Practice Topics
{bullets(prep.get('sql_practice_topics'))}

## Likely Interview Questions
{bullets(prep.get('interview_questions'))}

## Questions About Your Resume Projects
{bullets(prep.get('project_questions'))}

## 3-Day Preparation Plan
{plan_md}
"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(md.strip() + "\n", encoding="utf-8")
    return out_path


def _print_jobs(rows: list[dict[str, Any]]) -> None:
    if not rows:
        print("No jobs found.")
        return
    print(f"{'ID':>3}  {'Score':>5}  {'Status':<16}  {'Ver':<3}  {'App':<3}  {'Pay':<16}  {'Company':<22}  Title")
    print("-" * 114)
    for r in rows:
        score = f"{r['match_score']}" if r.get("match_score") is not None else "-"
        ver = "YES" if r.get("recipient_verified") else "no"
        app = "YES" if r.get("approved_at") else "no"
        print(
            f"{r['id']:>3}  {score:>5}  {(r.get('status') or '')[:16]:<16}  "
            f"{ver:<3}  {app:<3}  {(r.get('compensation') or '')[:16]:<16}  "
            f"{(r.get('company') or '')[:22]:<22}  {r.get('title') or ''}"
        )


def cmd_init(args: argparse.Namespace) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    db.connect(DB_PATH).close()

    env_example = BASE_DIR / ".env.example"
    if not ENV_PATH.is_file() and env_example.is_file():
        shutil.copy(env_example, ENV_PATH)
        print(f"Created {ENV_PATH.name} from .env.example (fill in API key & Gmail App Password).")

    profile_example = DATA_DIR / "profile.example.json"
    if not PROFILE_PATH.is_file() and profile_example.is_file():
        shutil.copy(profile_example, PROFILE_PATH)
        print(f"Created {PROFILE_PATH} from profile.example.json (edit with your real details).")

    if BASE_RESUME_PATH.is_file() and args.parse_resume:
        cfg = load_config()
        if args.provider:
            cfg.llm_provider = args.provider
        raw_text = resume.read_docx_text(BASE_RESUME_PATH)
        parsed = llm.extract_profile_from_text(raw_text, cfg)
        PROFILE_PATH.write_text(json.dumps(parsed, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Parsed {BASE_RESUME_PATH} into {PROFILE_PATH} — review it to verify every detail.")
    elif BASE_RESUME_PATH.is_file():
        print(f"Found {BASE_RESUME_PATH}. Run `python agent.py init --parse-resume` after adding your LLM key to auto-fill profile.json.")
    print("Initialization complete.")


def cmd_find(args: argparse.Namespace) -> None:
    cfg = load_config()
    conn = db.connect(DB_PATH)
    raw_jobs: list[dict[str, Any]] = []

    if args.sample:
        sample_path = DATA_DIR / "sample_jds.json"
        raw_jobs.extend(sources.import_from_file(sample_path))
        print(f"Loaded {len(raw_jobs)} sample jobs from {sample_path.name}.")
    else:
        queries = args.queries or [
            ".net fresher",
            "dotnet developer",
            "c# intern",
            "sql developer fresher",
            "react developer fresher",
            "mern stack intern",
        ]
        if cfg.adzuna_app_id and cfg.adzuna_app_key:
            adz_total = 0
            adz_err = ""
            for q in queries:
                for loc in ["Pune", "Mumbai", "Hyderabad", ""]:
                    try:
                        found = sources.fetch_adzuna(cfg, q, loc)
                        raw_jobs.extend(found)
                        adz_total += len(found)
                        print(f"[Adzuna] '{q}' ({loc or 'India'}): {len(found)} results")
                    except Exception as exc:
                        adz_err = str(exc)
                        print(f"[Adzuna] Error for '{q}' ({loc}): {exc}")
            db.log_source_health(conn, "adzuna", adz_total, ok=(adz_total > 0 or not adz_err), error=adz_err)
        else:
            print("[Adzuna] Skipped (set ADZUNA_APP_ID & ADZUNA_APP_KEY in .env for best India coverage).")

        if cfg.jsearch_rapidapi_key:
            js_total = 0
            js_err = ""
            for q in queries:
                try:
                    found = sources.fetch_jsearch(cfg, f"{q} India Pune Mumbai Thane Hyderabad remote")
                    raw_jobs.extend(found)
                    js_total += len(found)
                    print(f"[JSearch] '{q}': {len(found)} results")
                except Exception as exc:
                    js_err = str(exc)
                    print(f"[JSearch] Error for '{q}': {exc}")
            db.log_source_health(conn, "jsearch", js_total, ok=(js_total > 0 or not js_err), error=js_err)
        else:
            print("[JSearch] Skipped (optional JSEARCH_RAPIDAPI_KEY not set).")

        if not args.no_public:
            for label, fn in [("RemoteOK", sources.fetch_remoteok), ("Arbeitnow", sources.fetch_arbeitnow)]:
                try:
                    found = fn(cfg)
                    raw_jobs.extend(found)
                    db.log_source_health(conn, label.lower(), len(found), ok=True)
                    print(f"[{label}] fetched {len(found)} postings")
                except Exception as exc:
                    db.log_source_health(conn, label.lower(), 0, ok=False, error=str(exc))
                    print(f"[{label}] Error: {exc}")

    kept = inserted = skipped = 0
    for job in raw_jobs:
        keep, reason, enriched = sources.prefilter_job(job, cfg)
        if not keep:
            skipped += 1
            if args.verbose:
                print(f"  [SKIP] {job.get('company')} - {job.get('title')}: {reason}")
            continue
        kept += 1
        job_id, is_new = db.upsert_job(conn, enriched)
        if is_new:
            inserted += 1
            rec_tag = f"email={enriched['recruiter_email']} ({enriched['recipient_source']})" if enriched["recruiter_email"] else "no email"
            print(f"  [NEW #{job_id}] {enriched['company']} | {enriched['title']} | {enriched['location']} | {enriched['compensation']} | {rec_tag}")

    print(f"\nSummary: {len(raw_jobs)} scanned, {kept} matched filters ({inserted} new), {skipped} skipped.")


def cmd_import(args: argparse.Namespace) -> None:
    cfg = load_config()
    conn = db.connect(DB_PATH)
    meta = {
        "company": args.company or "Unknown Company",
        "title": args.title or "Untitled Role",
        "location": args.location or "",
        "compensation": args.compensation or "",
        "recruiter_email": args.email or "",
        "recipient_verified": bool(args.email),
        "recipient_source": "manual" if args.email else "",
        "url": args.url or "",
    }
    if args.file:
        items = sources.import_from_file(Path(args.file), meta)
    elif args.url:
        meta["jd_text"] = sources.fetch_url_text(args.url)
        meta["source"] = "url"
        items = [meta]
    else:
        raise ValueError("Provide either --file or --url.")

    for item in items:
        keep, reason, enriched = sources.prefilter_job(item, cfg)
        if not keep and not args.force:
            print(f"Skipped (use --force to import anyway): {item.get('company')} - {item.get('title')} ({reason})")
            continue
        job_id, is_new = db.upsert_job(conn, enriched)
        tag = "Imported" if is_new else "Already exists"
        ver = "verified" if enriched["recipient_verified"] else "unverified"
        print(f"{tag} as job #{job_id}: {enriched['company']} — {enriched['title']} ({enriched['job_type']}, {enriched['compensation']}, recipient: {ver})")


def _run_analysis_for_job(conn, cfg, profile, job: dict[str, Any], offline: bool, email_mode: str, send_now: bool) -> None:
    job_id = int(job["id"])
    print(f"\nAnalyzing #{job_id}: {job['company']} — {job['title']} ...")
    analysis = llm.offline_analyze(profile, job) if offline else llm.analyze_and_tailor(profile, job, cfg)

    out_dir = OUTPUT_DIR / f"{job_id}_{_slug(job['company'])}_{_slug(job['title'], 25)}"
    out_dir.mkdir(parents=True, exist_ok=True)

    safe_name = _slug(profile.get("name") or "candidate", 25)
    resume_path = out_dir / f"{safe_name}_{_slug(job['company'], 20)}_resume.docx"
    resume.build_tailored_docx(profile, analysis.get("tailored_resume") or {}, resume_path)

    ats_report = ats.score_resume(
        docx_path=resume_path,
        profile=profile,
        jd_text=job.get("jd_text") or "",
        target_score=cfg.target_ats_score,
    )
    if not offline and not ats_report["passes_target"]:
        print(f"  Initial quality score {ats_report['quality_score']}/100 ({ats_report['estimated_pages']}p) < {cfg.target_ats_score}; refining once...")
        refined = llm.refine_tailored_for_ats(profile, job, analysis, ats_report, cfg)
        candidate_docx = out_dir / f"{safe_name}_{_slug(job['company'], 20)}_resume_v2.docx"
        resume.build_tailored_docx(profile, refined, candidate_docx)
        refined_report = ats.score_resume(
            docx_path=candidate_docx,
            profile=profile,
            jd_text=job.get("jd_text") or "",
            target_score=cfg.target_ats_score,
        )
        if refined_report["truthful"] and (not ats_report["truthful"] or refined_report["quality_score"] >= ats_report["quality_score"]):
            analysis["tailored_resume"] = refined
            candidate_docx.replace(resume_path)
            ats_report = refined_report
        else:
            candidate_docx.unlink(missing_ok=True)

    email_data = analysis.get("email") or {}
    email_audit = ats.verify_email_truthfulness(
        profile,
        email_data.get("subject") or "",
        email_data.get("body") or "",
        job_title=job.get("title") or "",
    )

    analysis["ats_report"] = ats_report
    analysis["email_audit"] = email_audit
    analysis_path = out_dir / "jd_analysis.json"
    analysis_path.write_text(json.dumps(analysis, indent=2, ensure_ascii=False), encoding="utf-8")

    prep_path = _write_prep_markdown(job, analysis, out_dir / "prep.md")

    score = int(analysis.get("match_score") or 0)
    recipient = (job.get("recruiter_email") or "").strip()

    # Analyze defaults to review-first: NEVER sends unless explicitly approved via `approve` AND `--email-mode send --send-now`.
    effective_mode = "draft" if email_mode == "send" and not job.get("approved_at") else email_mode
    mail_status, eml_path, mail_msg = mailer.dispatch_email(
        cfg=cfg,
        recipient=recipient,
        subject=email_data.get("subject") or f"Application for {job['title']}",
        body=email_data.get("body") or "",
        attachment_path=resume_path,
        out_dir=out_dir,
        mode=effective_mode,
        match_score=score,
        job_id=job_id,
        already_sent=db.has_sent_or_pending_attempt(conn, job_id),
        company_on_cooldown=db.company_recently_contacted(conn, recipient, job["company"], cfg.company_cooldown_days),
        confirm_send=send_now,
        approved=bool(job.get("approved_at")),
        recipient_verified=bool(job.get("recipient_verified")),
        truthful=bool(ats_report.get("truthful", True)),
        email_truthful=bool(email_audit.get("email_truthful", True)),
        one_page=bool(ats_report.get("one_page", True)),
        ats_score=int(ats_report.get("quality_score") or 0),
        sent_today=db.count_sent_today(conn),
        attempt_count=db.count_job_attempts(conn, job_id),
    )

    if mail_status == "sent":
        new_status = "sent"
    elif mail_status == "drafted":
        new_status = "drafted"
    elif score < cfg.min_match_score and analysis.get("fit_verdict") == "skip":
        new_status = "skipped"
    else:
        # Saved locally only (no Gmail creds yet) — review before drafting/sending.
        new_status = "ready_for_review"

    db.update_job(
        conn,
        job_id,
        status=new_status,
        match_score=score,
        analysis_json=analysis,
        resume_path=str(resume_path),
        prep_path=str(prep_path),
        email_path=str(eml_path),
        notes=mail_msg,
    )
    print(f"  Score:   {score}/100 ({analysis.get('fit_verdict')}) -> {new_status}")
    print(f"  Quality: {ats_report['quality_score']}/100 (internal heuristic, {ats_report['estimated_pages']}p via {ats_report['page_count_method']})")
    print(f"  Truth:   resume={'PASS' if ats_report.get('truthful') else 'FAIL'}, email={'PASS' if email_audit.get('email_truthful') else 'FAIL'}")
    print(f"  Resume:  {resume_path}")
    print(f"  Prep:    {prep_path}")
    print(f"  Email:   [{mail_status}] {mail_msg}")


def cmd_analyze(args: argparse.Namespace) -> None:
    cfg = load_config()
    if args.provider:
        cfg.llm_provider = args.provider
    profile = _load_profile()
    conn = db.connect(DB_PATH)
    email_mode = args.email_mode or ("draft" if cfg.send_mode == "send" else cfg.send_mode)

    if args.job_id:
        job = db.get_job(conn, args.job_id)
        if not job:
            raise SystemExit(f"Job #{args.job_id} not found.")
        targets = [job]
    else:
        targets = db.get_jobs(conn, status="new", limit=args.limit)

    if not targets:
        print("No jobs pending analysis. Run `python agent.py find` (or `--sample`) first.")
        return

    failures = 0
    for job in targets:
        try:
            _run_analysis_for_job(conn, cfg, profile, job, args.offline, email_mode, args.send_now)
        except Exception as exc:
            # Per-job exception isolation: one broken API response must never kill the batch.
            failures += 1
            db.update_job(conn, int(job["id"]), notes=f"Analysis error: {str(exc)[:300]}")
            print(f"  [ERROR] Job #{job['id']} ({job['company']}): {exc}")
    if failures:
        print(f"\nCompleted with {failures} job error(s); remaining jobs processed normally.")


def cmd_verify_recipient(args: argparse.Namespace) -> None:
    conn = db.connect(DB_PATH)
    job = db.get_job(conn, args.job_id)
    if not job:
        raise SystemExit(f"Job #{args.job_id} not found.")
    email = (args.email or job.get("recruiter_email") or "").strip()
    if not email or not mailer.EMAIL_VALID_RE.match(email):
        raise SystemExit(f"Invalid email address: '{email}'. Provide a valid --email.")
    db.update_job(
        conn,
        args.job_id,
        recruiter_email=email,
        recipient_verified=True,
        recipient_source=args.source,
        notes=f"Recipient verified ({args.source}): {email}",
    )
    print(f"Verified recipient for job #{args.job_id}: {email} (source: {args.source})")


def cmd_approve(args: argparse.Namespace) -> None:
    cfg = load_config()
    conn = db.connect(DB_PATH)
    job = db.get_job(conn, args.job_id)
    if not job:
        raise SystemExit(f"Job #{args.job_id} not found.")
    if not job.get("analysis_json") or not job.get("resume_path"):
        raise SystemExit(f"Job #{args.job_id} is not analyzed yet.")
    if not job.get("recipient_verified"):
        raise SystemExit(f"Recipient not verified. Run `python agent.py verify-recipient --job-id {args.job_id}` first.")

    analysis = json.loads(job["analysis_json"])
    ats_report = analysis.get("ats_report") or {}
    email_audit = analysis.get("email_audit") or {}
    if not ats_report.get("truthful", True):
        raise SystemExit("Cannot approve: resume failed truthfulness check.")
    if not email_audit.get("email_truthful", True):
        raise SystemExit("Cannot approve: email failed truthfulness check.")
    if not ats_report.get("one_page", True):
        raise SystemExit("Cannot approve: resume exceeds 1 page.")
    is_open, open_reason = sources.is_job_still_open(job, cfg.max_job_age_days)
    if not is_open:
        db.update_job(conn, args.job_id, status="expired", notes=open_reason)
        raise SystemExit(f"Cannot approve: {open_reason}")

    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    db.update_job(conn, args.job_id, status="approved", approved_at=ts, notes=f"Approved for send at {ts}")
    print(f"Approved job #{args.job_id} ({job['company']} -> {job['recruiter_email']}) at {ts}")


def cmd_email(args: argparse.Namespace) -> None:
    cfg = load_config()
    conn = db.connect(DB_PATH)
    job = db.get_job(conn, args.job_id)
    if not job:
        raise SystemExit(f"Job #{args.job_id} not found.")
    if not job.get("analysis_json") or not job.get("resume_path"):
        raise SystemExit(f"Job #{args.job_id} has not been analyzed yet. Run `python agent.py analyze --job-id {args.job_id}` first.")

    analysis = json.loads(job["analysis_json"])
    email_data = analysis.get("email") or {}
    subject = email_data.get("subject") or f"Application for {job['title']}"
    body = email_data.get("body") or ""

    recipient = (args.to or job.get("recruiter_email") or "").strip()
    rec_verified = bool(job.get("recipient_verified"))
    if args.to and args.to.strip().lower() != (job.get("recruiter_email") or "").strip().lower():
        # Changing recipient invalidates prior verification & approval!
        db.update_job(
            conn,
            args.job_id,
            recruiter_email=recipient,
            recipient_verified=False,
            recipient_source="changed_unverified",
            approved_at="",
            status="ready_for_review",
        )
        rec_verified = False
        job["approved_at"] = ""

    mode = args.mode or cfg.send_mode
    resume_path = Path(job["resume_path"])
    ats_report = analysis.get("ats_report") or {}
    email_audit = analysis.get("email_audit") or ats.verify_email_truthfulness(
        _load_profile(), subject, body, job_title=job.get("title") or ""
    )
    is_open, _ = sources.is_job_still_open(job, cfg.max_job_age_days) if mode == "send" else (True, "open")

    msg_id = mailer.make_message_id(args.job_id, recipient, subject, body)
    email_hash = mailer.hash_email_content(recipient, subject, body)
    already_sent_or_pending = db.has_sent_or_pending_attempt(conn, args.job_id)
    on_cooldown = db.company_recently_contacted(conn, recipient, job["company"], cfg.company_cooldown_days)
    sent_today = db.count_sent_today(conn)
    attempt_count = db.count_job_attempts(conn, args.job_id)

    attempt_id = None
    if mode == "send" and args.send_now and job.get("approved_at") and rec_verified and is_open and not already_sent_or_pending and not on_cooldown:
        # Write immutable 'pending' record BEFORE SMTP connect so a timeout never causes a blind resend.
        attempt_id = db.record_email_attempt(
            conn,
            job_id=args.job_id,
            recipient=recipient,
            company=job["company"],
            message_id=msg_id,
            result="pending",
            resume_path=str(resume_path),
            email_hash=email_hash,
            approved_at=job.get("approved_at") or "",
        )

    try:
        mail_status, eml_path, mail_msg = mailer.dispatch_email(
            cfg=cfg,
            recipient=recipient,
            subject=subject,
            body=body,
            attachment_path=resume_path,
            out_dir=resume_path.parent,
            mode=mode,
            match_score=int(job.get("match_score") or 0),
            job_id=args.job_id,
            already_sent=already_sent_or_pending,
            company_on_cooldown=on_cooldown,
            confirm_send=args.send_now,
            approved=bool(job.get("approved_at")),
            recipient_verified=rec_verified,
            job_open=is_open,
            truthful=bool(ats_report.get("truthful", True)),
            email_truthful=bool(email_audit.get("email_truthful", True)),
            one_page=bool(ats_report.get("one_page", True)),
            ats_score=ats_report.get("quality_score", ats_report.get("ats_score")),
            sent_today=sent_today,
            attempt_count=attempt_count,
            message_id=msg_id,
        )
    except Exception as exc:
        if attempt_id is not None:
            # Timeout after SMTP accept stays 'pending' to prevent duplicate resend; auth/conn errors marked 'failed'.
            is_timeout = isinstance(exc, TimeoutError) or "timed out" in str(exc).lower()
            db.update_email_attempt(conn, attempt_id, "pending" if is_timeout else "failed", str(exc))
        raise

    if attempt_id is not None:
        db.update_email_attempt(conn, attempt_id, "sent" if mail_status == "sent" else "blocked", "" if mail_status == "sent" else mail_msg)

    if mail_status == "sent":
        db.update_job(conn, args.job_id, status="sent", email_path=str(eml_path), notes=mail_msg)
    elif mail_status == "drafted":
        db.update_job(conn, args.job_id, email_path=str(eml_path), notes=mail_msg)
    else:
        db.update_job(conn, args.job_id, email_path=str(eml_path), notes=mail_msg)
    print(f"[{mail_status}] {mail_msg}")


def cmd_list(args: argparse.Namespace) -> None:
    conn = db.connect(DB_PATH)
    _print_jobs(db.get_jobs(conn, status=args.status))


def cmd_health(args: argparse.Namespace) -> None:
    conn = db.connect(DB_PATH)
    rows = db.get_source_health(conn)
    if not rows:
        print("No source health records yet. Run `python agent.py find` first.")
        return
    print(f"{'Source':<14} {'OK':<4} {'Fetched':>7}  {'Last Run (UTC)':<21}  Error")
    print("-" * 80)
    for r in rows:
        print(f"{r['source']:<14} {'YES' if r['ok'] else 'NO':<4} {r['fetched_count']:>7}  {r['last_run_at']:<21}  {r['error']}")


def cmd_clean(args: argparse.Namespace) -> None:
    cfg = load_config()
    conn = db.connect(DB_PATH)
    days = args.days if args.days is not None else cfg.resume_retention_days
    removed = db.cleanup_old_outputs(conn, OUTPUT_DIR, retention_days=days, dry_run=args.dry_run)
    action = "Would remove" if args.dry_run else "Removed"
    print(f"{action} {len(removed)} old output folder(s) (retention: {days} days).")
    for folder in removed:
        print(f"  - {folder}")


def cmd_status(args: argparse.Namespace) -> None:
    conn = db.connect(DB_PATH)
    if not db.get_job(conn, args.job_id):
        raise SystemExit(f"Job #{args.job_id} not found.")
    db.update_job(conn, args.job_id, status=args.set, notes=args.note or "")
    print(f"Updated job #{args.job_id} -> {args.set}")


def cmd_export(args: argparse.Namespace) -> None:
    conn = db.connect(DB_PATH)
    out_path = db.export_csv(conn, Path(args.out))
    print(f"Exported tracker to {out_path}")


def _should_fetch_sources(conn, interval_minutes: int) -> bool:
    rows = db.get_source_health(conn)
    if not rows:
        return True
    now = datetime.now(timezone.utc)
    for r in rows:
        try:
            last = datetime.fromisoformat(str(r["last_run_at"]).replace("Z", "+00:00"))
            if last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            if (now - last).total_seconds() >= interval_minutes * 60:
                return True
        except Exception:
            return True
    return False


def _ingest_inbox(conn, cfg, inbox_dir: Path = INBOX_DIR) -> int:
    """Import any JD files dropped into data/inbox/ and archive them into data/inbox/processed/."""
    inbox_dir.mkdir(parents=True, exist_ok=True)
    processed_dir = inbox_dir / "processed"
    files = [
        p for p in sorted(inbox_dir.iterdir())
        if p.is_file() and p.suffix.lower() in {".json", ".txt", ".md"}
    ]
    if not files:
        return 0
    processed_dir.mkdir(parents=True, exist_ok=True)
    imported = 0
    for fpath in files:
        try:
            items = sources.import_from_file(fpath, {"title": fpath.stem.replace("_", " "), "company": "Inbox Import"})
            for item in items:
                keep, reason, enriched = sources.prefilter_job(item, cfg)
                if keep:
                    _, is_new = db.upsert_job(conn, enriched)
                    if is_new:
                        imported += 1
                else:
                    print(f"  [INBOX SKIP] {fpath.name}: {reason}")
            dest = processed_dir / f"{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{fpath.name}"
            shutil.move(str(fpath), str(dest))
        except Exception as exc:
            print(f"  [INBOX ERROR] {fpath.name}: {exc}")
    return imported


def _acquire_lock(lock_path: Path, stale_minutes: int = 15) -> bool:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    if lock_path.is_file():
        age_sec = datetime.now(timezone.utc).timestamp() - lock_path.stat().st_mtime
        if age_sec < stale_minutes * 60:
            return False
        lock_path.unlink(missing_ok=True)
    try:
        fd = lock_path.open("x", encoding="utf-8")
        fd.write(datetime.now(timezone.utc).isoformat(timespec="seconds"))
        fd.close()
        return True
    except FileExistsError:
        return False


def cmd_tick(args: argparse.Namespace) -> None:
    """Single safe scheduler iteration: lockfile -> inbox -> rate-limited find -> draft-only analyze -> export."""
    lock_path = DATA_DIR / "agent.lock"
    if not _acquire_lock(lock_path):
        print("Another agent tick is already running; skipping to prevent overlap.")
        return

    try:
        cfg = load_config()
        conn = db.connect(DB_PATH)
        inbox_new = _ingest_inbox(conn, cfg)
        if inbox_new:
            print(f"[Inbox] Imported {inbox_new} new job(s).")

        if args.force_fetch or _should_fetch_sources(conn, cfg.fetch_interval_minutes):
            find_args = argparse.Namespace(queries=None, sample=False, no_public=False, verbose=False)
            cmd_find(find_args)
        else:
            print(f"[Find] Skipped external fetch (last run < {cfg.fetch_interval_minutes} min ago — API rate-limit guard).")

        # Draft-only safety: scheduled ticks NEVER auto-send emails.
        an_args = argparse.Namespace(
            job_id=None,
            limit=args.limit,
            offline=args.offline,
            provider=args.provider,
            email_mode="draft",
            send_now=False,
        )
        cmd_analyze(an_args)
        db.export_csv(conn, OUTPUT_DIR / "tracker.csv")
    finally:
        lock_path.unlink(missing_ok=True)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=".NET / C# / SQL / React / MERN Fresher & Intern Job Agent")
    sub = p.add_subparsers(dest="command", required=True)

    s_init = sub.add_parser("init", help="Initialize folders, DB, .env, and profile.json")
    s_init.add_argument("--parse-resume", action="store_true", help="Parse data/base_resume.docx via LLM into profile.json")
    s_init.add_argument("--provider", choices=["auto", "ollama", "gemini", "openai"], help="Override LLM_PROVIDER")
    s_init.set_defaults(func=cmd_init)

    s_find = sub.add_parser("find", help="Search job sources and save matching fresher/intern roles")
    s_find.add_argument("--queries", nargs="*", help="Custom search queries")
    s_find.add_argument("--sample", action="store_true", help="Load sample JDs for offline testing")
    s_find.add_argument("--no-public", action="store_true", help="Skip RemoteOK/Arbeitnow feeds")
    s_find.add_argument("--verbose", action="store_true", help="Print skipped jobs and reasons")
    s_find.set_defaults(func=cmd_find)

    s_imp = sub.add_parser("import", help="Import a JD from a .txt/.md/.json file or public URL")
    s_imp.add_argument("--file", help="Path to JD text/markdown or JSON file")
    s_imp.add_argument("--url", help="Public job posting URL (no bot-gate bypass)")
    s_imp.add_argument("--company")
    s_imp.add_argument("--title")
    s_imp.add_argument("--location")
    s_imp.add_argument("--compensation")
    s_imp.add_argument("--email", help="Recruiter email address (marked manually verified)")
    s_imp.add_argument("--force", action="store_true", help="Skip pre-filter checks")
    s_imp.set_defaults(func=cmd_import)

    s_an = sub.add_parser("analyze", help="Analyze JDs, tailor resume, write prep.md, create drafts (ready_for_review)")
    s_an.add_argument("--job-id", type=int, help="Analyze a single job ID")
    s_an.add_argument("--limit", type=int, default=5, help="Max pending jobs to analyze (default: 5)")
    s_an.add_argument("--offline", action="store_true", help="Use local heuristic fallback (no LLM API call)")
    s_an.add_argument("--provider", choices=["auto", "ollama", "gemini", "openai"], help="Override LLM_PROVIDER")
    s_an.add_argument("--email-mode", choices=["local", "draft", "send"], help="Override SEND_MODE from .env")
    s_an.add_argument("--send-now", action="store_true", help="Only valid when job is already approved")
    s_an.set_defaults(func=cmd_analyze)

    s_vr = sub.add_parser("verify-recipient", help="Verify a job's recruiter email before approval")
    s_vr.add_argument("--job-id", type=int, required=True)
    s_vr.add_argument("--email", help="Recruiter email to set and verify")
    s_vr.add_argument("--source", default="manual", choices=["manual", "domain_match", "jd_label"])
    s_vr.set_defaults(func=cmd_verify_recipient)

    s_ap = sub.add_parser("approve", help="Approve a reviewed job for real SMTP sending")
    s_ap.add_argument("--job-id", type=int, required=True)
    s_ap.set_defaults(func=cmd_approve)

    s_em = sub.add_parser("email", help="Create Gmail draft or send email for an approved job")
    s_em.add_argument("--job-id", type=int, required=True)
    s_em.add_argument("--to", help="Override recipient (invalidates prior verification/approval)")
    s_em.add_argument("--mode", choices=["local", "draft", "send"])
    s_em.add_argument("--send-now", action="store_true")
    s_em.set_defaults(func=cmd_email)

    s_ls = sub.add_parser("list", help="List tracked jobs")
    s_ls.add_argument("--status")
    s_ls.set_defaults(func=cmd_list)

    s_hl = sub.add_parser("health", help="Show job source fetch health logs")
    s_hl.set_defaults(func=cmd_health)

    s_cl = sub.add_parser("clean", help="Remove old generated resume/email outputs past retention period")
    s_cl.add_argument("--days", type=int, help="Override RESUME_RETENTION_DAYS from .env")
    s_cl.add_argument("--dry-run", action="store_true", help="Preview folders without deleting")
    s_cl.set_defaults(func=cmd_clean)

    s_st = sub.add_parser("status", help="Update job status")
    s_st.add_argument("--job-id", type=int, required=True)
    s_st.add_argument(
        "--set",
        required=True,
        choices=["new", "analyzed", "ready_for_review", "approved", "drafted", "sent", "applied", "interview", "rejected", "expired", "skipped"],
    )
    s_st.add_argument("--note")
    s_st.set_defaults(func=cmd_status)

    s_ex = sub.add_parser("export", help="Export tracker to CSV")
    s_ex.add_argument("--out", default=str(OUTPUT_DIR / "tracker.csv"))
    s_ex.set_defaults(func=cmd_export)

    s_tk = sub.add_parser("tick", help="Run one safe background cycle (lockfile, inbox, rate-limited find, draft-only analyze)")
    s_tk.add_argument("--limit", type=int, default=5)
    s_tk.add_argument("--offline", action="store_true")
    s_tk.add_argument("--provider", choices=["auto", "ollama", "gemini", "openai"])
    s_tk.add_argument("--force-fetch", action="store_true", help="Bypass fetch interval rate-limit guard")
    s_tk.set_defaults(func=cmd_tick)

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
