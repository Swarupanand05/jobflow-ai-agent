from __future__ import annotations

import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from docx import Document

STANDARD_HEADINGS = {
    "PROFESSIONAL SUMMARY",
    "SUMMARY",
    "TECHNICAL SKILLS",
    "SKILLS",
    "EXPERIENCE",
    "WORK EXPERIENCE",
    "PROJECTS",
    "EDUCATION",
    "CERTIFICATIONS",
    "ACHIEVEMENTS",
}

ACTION_VERBS = {
    "achieved", "applied", "automated", "built", "created", "delivered", "designed",
    "developed", "enhanced", "grew", "implemented", "improved", "integrated", "led",
    "managed", "optimized", "participated", "reduced", "secured", "solved", "tracked",
    "worked", "wrote", "developing", "building", "streamlined", "architected",
}

TRACKED_KEYWORDS = [
    "C#", ".NET", "ASP.NET Core", "ASP.NET MVC", "Web API", "Entity Framework Core",
    "EF Core", "LINQ", "SQL Server", "T-SQL", "MySQL", "SQL", "ADO.NET", "MongoDB",
    "Redis", "SignalR", "Hangfire", "MinIO", "OOP", "DBMS", "DSA", "SOLID", "MVC",
    "REST", "RESTful", "JWT", "RBAC", "React", "React.js", "Angular", "Node.js", "Express", "Express.js", "MERN", "Flutter",
    "TypeScript", "Next.js", "Redux", "Tailwind",
    "Java", "JavaScript", "Python", "HTML", "CSS", "Bootstrap", "Git", "GitHub",
    "Visual Studio", "Postman", "Swagger", "xUnit", "NUnit", "Azure", "Docker",
    "Kubernetes", "AWS", "Microservices", "Agile", "Scrum", "CI/CD",
]

PLACEHOLDER_PATTERNS = ("your full name", "your.email@gmail.com", "+91-xxxxxxxxxx", "your college", "replace with your real")


def _word_boundary_match(term: str, text_low: str) -> bool:
    t = term.lower().strip()
    if not t:
        return False
    if re.search(r"[^a-z0-9\s]", t):
        pat = r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])"
    else:
        pat = r"\b" + re.escape(t) + r"\b"
    return re.search(pat, text_low) is not None


def _extract_metrics(text: str) -> set[str]:
    """Extract normalized standalone numbers/metrics (e.g., 15+, 20%, 10000+, 8.05)."""
    found: set[str] = set()
    for raw in re.findall(r"(?<![A-Za-z0-9])\d[\d,]*(?:\.\d+)?(?:[%+]|K\+?|M\+?)?(?![A-Za-z0-9])", text or "", re.I):
        norm = raw.replace(",", "").lower()
        found.add(norm)
    return found


def verify_truthfulness(profile: dict[str, Any], full_text: str) -> dict[str, Any]:
    """Programmatically catch hallucinated skills or fabricated numbers in a generated resume."""
    prof_blob = profile_text_blob(profile)
    # Include profile contact/education numbers too so phone/years/CGPA are recognized as real.
    prof_full_text = " ".join(
        [
            prof_blob,
            str(profile.get("phone") or ""),
            str(profile.get("email") or ""),
            str(profile.get("linkedin") or ""),
            str(profile.get("github") or ""),
            " ".join(
                f"{e.get('degree', '')} {e.get('institution', '')} {e.get('year', '')} {e.get('score', '')}"
                for e in (profile.get("education") or [])
            ),
            " ".join(
                f"{x.get('company', '')} {x.get('duration', '')}"
                for x in (profile.get("experience") or [])
            ),
        ]
    )
    resume_low = (full_text or "").lower()

    fabricated_skills = []
    for kw in TRACKED_KEYWORDS:
        if kw == "Express" and re.search(r"\bexpress\s+(?:my|our|interest|gratitude|thanks)\b", resume_low):
            # Ignore English verb "express my interest" in formal emails unless Express.js appears.
            if not re.search(r"\bexpress(?:\.js|js)\b", resume_low):
                continue
        if kw == "REST" and _word_boundary_match("RESTful", prof_blob):
            continue
        if _word_boundary_match(kw, resume_low) and not _word_boundary_match(kw, prof_blob):
            fabricated_skills.append(kw)

    prof_nums = _extract_metrics(prof_full_text)
    resume_nums = _extract_metrics(full_text)
    # Ignore bare single digits that come from normal prose phrasing like "1" vs "1+" when base exists.
    prof_bases = {n.rstrip("+%km") for n in prof_nums}
    fabricated_numbers = sorted(
        n for n in (resume_nums - prof_nums) if n.rstrip("+%km") not in prof_bases
    )

    is_truthful = len(fabricated_skills) == 0 and len(fabricated_numbers) == 0
    return {
        "truthful": is_truthful,
        "fabricated_skills": fabricated_skills,
        "fabricated_numbers": fabricated_numbers,
    }


def verify_email_truthfulness(profile: dict[str, Any], subject: str, body: str, job_title: str = "") -> dict[str, Any]:
    """Audit the generated email subject + body for hallucinated skills or numbers.

    Skips technology words that only appear because the email quotes the JD's own job_title.
    """
    combined = f"{subject or ''}\n{body or ''}"
    result = verify_truthfulness(profile, combined)
    title_low = (job_title or "").lower()
    filtered_skills = [
        sk for sk in result["fabricated_skills"]
        if not (title_low and _word_boundary_match(sk, title_low))
    ]
    return {
        "email_truthful": len(filtered_skills) == 0 and len(result["fabricated_numbers"]) == 0,
        "email_fabricated_skills": filtered_skills,
        "email_fabricated_numbers": result["fabricated_numbers"],
    }


def count_pdf_pages_from_bytes(pdf_bytes: bytes) -> int:
    """Count PDF pages directly from raw PDF bytes using /Type /Page objects."""
    matches = re.findall(rb"/Type\s*/Page(?![sA-Za-z])", pdf_bytes)
    return len(matches)


def count_rendered_pages(docx_path: Path) -> tuple[float, str]:
    """Return (page_count, method). Uses LibreOffice PDF export when installed, else heuristic estimate.

    method is 'pdf_libreoffice' or 'estimate_heuristic'.
    """
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if soffice:
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [soffice, "--headless", "--convert-to", "pdf", "--outdir", tmp, str(docx_path)],
                capture_output=True,
                timeout=30,
                check=False,
            )
            pdf_path = Path(tmp) / f"{docx_path.stem}.pdf"
            if proc.returncode == 0 and pdf_path.is_file():
                pages = count_pdf_pages_from_bytes(pdf_path.read_bytes())
                if pages >= 1:
                    return float(pages), "pdf_libreoffice"
    est_pages, _, _ = estimate_pages(docx_path)
    return est_pages, "estimate_heuristic"


def profile_text_blob(profile: dict[str, Any]) -> str:
    parts: list[str] = [
        str(profile.get("headline") or ""),
        str(profile.get("summary") or ""),
    ]
    for cat, skills in (profile.get("skills_by_category") or {}).items():
        parts.append(str(cat))
        parts.extend(str(s) for s in skills)
    for section in ("experience", "projects"):
        for item in profile.get(section) or []:
            parts.append(str(item.get("name") or item.get("role") or ""))
            parts.extend(str(t) for t in item.get("tech") or [])
            parts.extend(str(b) for b in item.get("bullets") or [])
    parts.extend(str(c) for c in profile.get("certifications") or [])
    parts.extend(str(a) for a in profile.get("achievements") or [])
    return "\n".join(parts).lower()


def estimate_pages(docx_path: Path) -> tuple[float, int, float]:
    """Estimate page fill on US Letter (strictest vs A4) using actual docx margins/fonts.

    Returns (estimated_pages_fraction, total_paragraphs, used_height_pt).
    # ponytail: calibrated Calibri line-height estimate; swap to LibreOffice PDF page count if exact layout engine is installed.
    """
    doc = Document(str(docx_path))
    sec = doc.sections[0]
    page_h_pt = float(sec.page_height.pt)
    page_w_pt = float(sec.page_width.pt)
    # Enforce check against the shorter of US Letter (792pt) and configured page height.
    effective_h_pt = min(page_h_pt, 792.0)
    usable_h_pt = effective_h_pt - float(sec.top_margin.pt) - float(sec.bottom_margin.pt)
    usable_w_pt = page_w_pt - float(sec.left_margin.pt) - float(sec.right_margin.pt)

    used_pt = 0.0
    non_empty = 0
    for p in doc.paragraphs:
        text = p.text.strip()
        if not text:
            continue
        non_empty += 1
        # Determine font size from first non-empty run or style fallback.
        font_pt = 9.0
        for r in p.runs:
            if r.text.strip() and r.font.size:
                font_pt = float(r.font.size.pt)
                break
        style_name = (p.style.name or "").lower()
        indent_pt = 16.0 if "bullet" in style_name else 0.0
        # Calibri average character width ~0.46 * font_pt (conservative so Word won't spill).
        chars_per_line = max(35, int((usable_w_pt - indent_pt) / (font_pt * 0.46)))
        lines = max(1, math.ceil(len(text) / chars_per_line))

        ls = p.paragraph_format.line_spacing
        if isinstance(ls, (int, float)):
            line_mult = float(ls) if ls <= 3 else float(ls) / font_pt
        else:
            line_mult = 1.08
        space_before = float(p.paragraph_format.space_before.pt) if p.paragraph_format.space_before else 0.0
        space_after = float(p.paragraph_format.space_after.pt) if p.paragraph_format.space_after else 0.0
        used_pt += space_before + (lines * font_pt * 1.15 * line_mult) + space_after

    est_pages = round(used_pt / max(usable_h_pt, 1.0), 2)
    return est_pages, non_empty, round(used_pt, 1)


def score_resume(
    *,
    docx_path: Path,
    profile: dict[str, Any],
    jd_text: str,
    target_score: int = 90,
) -> dict[str, Any]:
    """Deterministic ATS-friendliness & 1-page audit (0-100, strictly truthful)."""
    doc = Document(str(docx_path))
    paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    full_text = "\n".join(paragraphs)
    full_low = full_text.lower()
    prof_low = profile_text_blob(profile)
    jd_low = (jd_text or "").lower()

    issues: list[str] = []
    tips: list[str] = []

    # 1. Format, Contact & ATS Parsability (25 pts)
    fmt_pts = 0
    if len(doc.tables) == 0:
        fmt_pts += 6
    else:
        issues.append(f"Contains {len(doc.tables)} table(s); remove tables for strict ATS parsing.")

    if len(doc.inline_shapes) == 0:
        fmt_pts += 3
    else:
        issues.append("Contains embedded images/shapes; remove for ATS compatibility.")

    upper_lines = {p.upper().strip() for p in paragraphs}
    matched_headings = upper_lines & STANDARD_HEADINGS
    has_skills_heading = "SKILLS" in upper_lines
    if len(matched_headings) >= 5 and has_skills_heading:
        fmt_pts += 6
    elif len(matched_headings) >= 5:
        fmt_pts += 4
        issues.append("Rename skills heading to exact 'SKILLS' with bullet items for strict ATS parsers.")
    else:
        fmt_pts += min(4, len(matched_headings))
        issues.append("Use standard ATS headings (Summary, Skills, Work Experience, Projects, Education).")

    # Check contact block sits in body without pipe separators cramming fields together.
    top_lines = paragraphs[:8]
    contact_blob = "\n".join(top_lines)
    has_email = bool(re.search(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", contact_blob))
    has_phone = bool(re.search(r"\+?\d[\d\s\-]{8,}\d", contact_blob))
    has_links = "github" in contact_blob.lower() and "linkedin" in contact_blob.lower()
    contact_has_pipes = any("|" in line and ("@" in line or "linkedin" in line.lower()) for line in top_lines)

    if has_email and has_phone:
        fmt_pts += 4
    else:
        issues.append("Missing email or phone number in resume body (do not hide in header/footer).")
    if has_links:
        fmt_pts += 3
    else:
        tips.append("Include both GitHub and LinkedIn links in the contact block.")
    if not contact_has_pipes:
        fmt_pts += 3
    else:
        issues.append("Separate contact details into distinct labeled lines without '|' pipes.")

    # 2. Strict 1-Page Fit (20 pts) — uses rendered PDF when LibreOffice is installed, else heuristic estimate.
    est_pages, page_method = count_rendered_pages(docx_path)
    _, para_count, used_pt = estimate_pages(docx_path)
    if est_pages <= 1.0:
        page_pts = 20
    elif est_pages <= 1.08:
        page_pts = 10
        issues.append(f"Resume slightly exceeds 1 page ({est_pages} pages via {page_method}). Tighten bullets or spacing.")
    else:
        page_pts = 0
        issues.append(f"Resume exceeds 1 page ({est_pages} pages via {page_method}). Preview in Word/PDF before sending.")

    # 3. Truthful JD Keyword Alignment (30 pts)
    # Only score keywords that are genuinely present in the candidate's real profile.
    jd_kws = [kw for kw in TRACKED_KEYWORDS if _word_boundary_match(kw, jd_low)]
    eligible_kws = [kw for kw in jd_kws if _word_boundary_match(kw, prof_low)]
    unmatched_gap_kws = [kw for kw in jd_kws if kw not in eligible_kws]
    included_eligible = [kw for kw in eligible_kws if _word_boundary_match(kw, full_low)]
    missed_eligible = [kw for kw in eligible_kws if kw not in included_eligible]

    if eligible_kws:
        kw_ratio = len(included_eligible) / len(eligible_kws)
        kw_pts = round(kw_ratio * 30)
        if missed_eligible:
            issues.append(f"Truthful JD keywords missing from tailored resume: {', '.join(missed_eligible)}.")
    else:
        kw_pts = 28

    raw_jd_coverage_pct = round((len(included_eligible) / len(jd_kws)) * 100) if jd_kws else 100

    # 4. Impact & Completeness (15 pts)
    bullets = [p.text.strip() for p in doc.paragraphs if "bullet" in (p.style.name or "").lower() and p.text.strip()]
    # Measure action verbs & metrics inside Work Experience + Projects specifically (MyCVCreator-calibrated).
    section_map: dict[str, list[str]] = {}
    current_sec = "HEADER"
    for p in doc.paragraphs:
        txt = p.text.strip()
        if not txt:
            continue
        if txt.upper() in STANDARD_HEADINGS:
            current_sec = txt.upper()
            section_map.setdefault(current_sec, [])
            continue
        if "bullet" in (p.style.name or "").lower():
            section_map.setdefault(current_sec, []).append(txt)

    exp_proj_bullets = section_map.get("WORK EXPERIENCE", []) + section_map.get("EXPERIENCE", []) + section_map.get("PROJECTS", [])
    skills_bullets = section_map.get("SKILLS", []) + section_map.get("TECHNICAL SKILLS", [])
    action_pool = exp_proj_bullets or bullets
    action_hits = sum(1 for b in action_pool if b.split()[0].lower().strip(".,:") in ACTION_VERBS)
    action_ratio = (action_hits / len(action_pool)) if action_pool else 0.0
    impact_pts = 0
    if action_ratio >= 0.7:
        impact_pts += 5
    elif action_ratio >= 0.45:
        impact_pts += 3
        tips.append("Start more Experience/Project bullets with strong action verbs (Built, Implemented, Designed, Optimized).")
    else:
        impact_pts += 1
        issues.append("Too few Experience/Project bullets start with strong action verbs.")

    ep_metric_hits = len(re.findall(r"\b\d+(?:\.\d+)?(?:\+|%|K\+?|M\+?|LPA)?\b", " ".join(exp_proj_bullets)))
    if ep_metric_hits >= 4:
        impact_pts += 6
    elif ep_metric_hits >= 2:
        impact_pts += 4
        tips.append("Add more truthful scale/impact metrics inside Experience & Projects (e.g., endpoints, databases, platforms, grade).")
    else:
        impact_pts += 1
        issues.append("Experience & Projects lack quantified impact/scale metrics (use only real numbers).")

    core_ok = (
        "EDUCATION" in upper_lines
        and "PROJECTS" in upper_lines
        and ("SKILLS" in upper_lines and len(skills_bullets) >= 3)
    )
    if core_ok:
        impact_pts += 4
    else:
        if len(skills_bullets) < 3:
            issues.append("Format the SKILLS section with bulleted lines for reliable ATS keyword parsing.")
        impact_pts += 2

    # 5. Readability & Hygiene (10 pts)
    hyg_pts = 10
    if any(ph in full_low for ph in PLACEHOLDER_PATTERNS):
        hyg_pts -= 6
        issues.append("Resume contains placeholder text.")
    if ".." in full_text or " ," in full_text:
        hyg_pts -= 2
        issues.append("Formatting typo detected ('..' or stray space before comma).")
    if len(set(bullets)) < len(bullets):
        hyg_pts -= 2
        issues.append("Duplicate bullet detected.")
    long_bullets = [b for b in bullets if len(b.split()) > 32]
    if long_bullets:
        hyg_pts -= 2
        tips.append(f"{len(long_bullets)} bullet(s) exceed 32 words; tighten for recruiter scan speed.")
    hyg_pts = max(0, hyg_pts)

    total = max(0, min(100, fmt_pts + page_pts + kw_pts + impact_pts + hyg_pts))
    truth = verify_truthfulness(profile, full_text)
    if truth["fabricated_skills"]:
        issues.append(f"BLOCKED — Unverified skill(s) not in profile.json: {', '.join(truth['fabricated_skills'])}.")
    if truth["fabricated_numbers"]:
        issues.append(f"BLOCKED — Unverified number/metric(s) not in profile.json: {', '.join(truth['fabricated_numbers'])}.")

    return {
        "quality_score": total,
        "ats_score": total,  # backward-compatible alias (internal heuristic, NOT an external ATS guarantee)
        "score_label": "internal resume quality score (heuristic)",
        "passes_target": total >= target_score and est_pages <= 1.0 and truth["truthful"],
        "target_score": target_score,
        "truthful": truth["truthful"],
        "fabricated_skills": truth["fabricated_skills"],
        "fabricated_numbers": truth["fabricated_numbers"],
        "one_page": est_pages <= 1.0,
        "estimated_pages": est_pages,
        "page_count_method": page_method,
        "used_height_pt": used_pt,
        "paragraph_count": para_count,
        "table_count": len(doc.tables),
        "raw_jd_keyword_coverage_pct": raw_jd_coverage_pct,
        "eligible_keywords_included": included_eligible,
        "eligible_keywords_missed": missed_eligible,
        "honest_gap_keywords_not_in_profile": unmatched_gap_kws,
        "breakdown": {
            "format_and_parsability": f"{fmt_pts}/25",
            "one_page_fit": f"{page_pts}/20",
            "truthful_jd_keywords": f"{kw_pts}/30",
            "impact_and_completeness": f"{impact_pts}/15",
            "readability_and_hygiene": f"{hyg_pts}/10",
        },
        "issues": issues,
        "tips": tips,
    }
