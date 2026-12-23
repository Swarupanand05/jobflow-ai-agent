from __future__ import annotations

from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

ACCENT_HEX = "1F4E79"
ACCENT_RGB = RGBColor(0x1F, 0x4E, 0x79)
MUTED_RGB = RGBColor(0x4A, 0x55, 0x68)
BODY_FONT = "Calibri"

# Progressive 1-page compaction presets with READABLE >= 9.0pt body font floor.
LAYOUT_PRESETS = [
    {
        "top_bottom": 0.38,
        "left_right": 0.44,
        "name_pt": 15.0,
        "body_pt": 9.4,
        "sub_pt": 8.6,
        "heading_pt": 9.8,
        "line_spacing": 1.05,
        "sec_before": 4.0,
        "sec_after": 1.2,
        "bullet_after": 0.5,
        "max_proj_bullets": 4,
        "max_exp_bullets": 4,
        "max_projects": 3,
        "max_achievements": 4,
    },
    {
        "top_bottom": 0.32,
        "left_right": 0.38,
        "name_pt": 14.0,
        "body_pt": 9.1,
        "sub_pt": 8.3,
        "heading_pt": 9.4,
        "line_spacing": 1.02,
        "sec_before": 3.0,
        "sec_after": 0.8,
        "bullet_after": 0.2,
        "max_proj_bullets": 3,
        "max_exp_bullets": 3,
        "max_projects": 3,
        "max_achievements": 3,
    },
    {
        "top_bottom": 0.28,
        "left_right": 0.34,
        "name_pt": 13.5,
        "body_pt": 9.0,
        "sub_pt": 8.1,
        "heading_pt": 9.2,
        "line_spacing": 1.0,
        "sec_before": 2.4,
        "sec_after": 0.6,
        "bullet_after": 0.1,
        "max_proj_bullets": 2,
        "max_exp_bullets": 3,
        "max_projects": 2,
        "max_achievements": 2,
    },
]


def read_docx_text(path: Path) -> str:
    """Extract readable text from an existing .docx resume."""
    doc = Document(str(path))
    lines = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                lines.append(" | ".join(cells))
    return "\n".join(lines)


def _clean_text(text: str) -> str:
    """Normalize minor punctuation typos without altering meaning."""
    s = str(text or "").strip()
    s = s.replace("..", ".").replace(" ,", ",").replace("  ", " ")
    return s.rstrip(",").strip()


def _add_bottom_border(paragraph, color_hex: str = ACCENT_HEX, size: str = "6") -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    p_bdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), size)
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), color_hex)
    p_bdr.append(bottom)
    p_pr.append(p_bdr)


def _set_run_font(run, size: float, bold: bool = False, italic: bool = False, color: RGBColor | None = None) -> None:
    run.font.name = BODY_FONT
    run.font.size = Pt(size)
    run.bold = bold
    run.italic = italic
    if color:
        run.font.color.rgb = color


def _add_section_heading(doc: Document, title: str, preset: dict[str, Any]) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(preset["sec_before"])
    p.paragraph_format.space_after = Pt(preset["sec_after"])
    p.paragraph_format.line_spacing = 1.0
    p.paragraph_format.keep_with_next = True
    run = p.add_run(title.upper())
    _set_run_font(run, preset["heading_pt"], bold=True, color=ACCENT_RGB)
    _add_bottom_border(p, ACCENT_HEX, size="6")


def _add_bullet(doc: Document, text: str, preset: dict[str, Any]) -> None:
    p = doc.add_paragraph(style="List Bullet")
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(preset["bullet_after"])
    p.paragraph_format.line_spacing = preset["line_spacing"]
    run = p.add_run(_clean_text(text))
    _set_run_font(run, preset["body_pt"])


def _render_once(profile: dict[str, Any], tailored: dict[str, Any], out_path: Path, preset: dict[str, Any]) -> None:
    doc = Document()

    for section in doc.sections:
        # US Letter width/height guarantees 1-page fit on both US Letter and taller A4.
        section.page_width = Inches(8.5)
        section.page_height = Inches(11.0)
        section.top_margin = Inches(preset["top_bottom"])
        section.bottom_margin = Inches(preset["top_bottom"])
        section.left_margin = Inches(preset["left_right"])
        section.right_margin = Inches(preset["left_right"])

    normal = doc.styles["Normal"]
    normal.font.name = BODY_FONT
    normal.font.size = Pt(preset["body_pt"])

    # Header inside body (NOT Word header XML) so strict ATS parsers never miss contact details.
    name_p = doc.add_paragraph()
    name_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    name_p.paragraph_format.space_before = Pt(0)
    name_p.paragraph_format.space_after = Pt(0.5)
    name_p.paragraph_format.line_spacing = 1.0
    _set_run_font(name_p.add_run(_clean_text(profile.get("name") or "Candidate Name")), preset["name_pt"], bold=True, color=ACCENT_RGB)

    headline = _clean_text(tailored.get("headline") or profile.get("headline") or "")
    if headline:
        hl_p = doc.add_paragraph()
        hl_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        hl_p.paragraph_format.space_before = Pt(0)
        hl_p.paragraph_format.space_after = Pt(0.8)
        hl_p.paragraph_format.line_spacing = 1.0
        _set_run_font(hl_p.add_run(headline.replace(" | ", ", ")), preset["sub_pt"], italic=True, color=MUTED_RGB)

    # Distinct labeled contact lines (zero '|' pipes) with breathing room for clean ATS field extraction.
    contact_lines = [
        f"Email: {_clean_text(profile['email'])}" if profile.get("email") else "",
        f"Phone: {_clean_text(profile['phone'])}" if profile.get("phone") else "",
        f"Location: {_clean_text(profile['location'])}" if profile.get("location") else "",
        f"GitHub: {_clean_text(profile['github'])}" if profile.get("github") else "",
        f"LinkedIn: {_clean_text(profile['linkedin'])}" if profile.get("linkedin") else "",
    ]
    contact_lines = [line for line in contact_lines if line]
    for i, line in enumerate(contact_lines):
        c_p = doc.add_paragraph()
        c_p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        c_p.paragraph_format.space_before = Pt(0)
        c_p.paragraph_format.space_after = Pt(1.8 if i == len(contact_lines) - 1 else 0.6)
        c_p.paragraph_format.line_spacing = 1.05
        if ":" in line:
            label, val = line.split(":", 1)
            _set_run_font(c_p.add_run(f"{label}: "), preset["sub_pt"] - 0.2, bold=True, color=MUTED_RGB)
            _set_run_font(c_p.add_run(val.strip()), preset["sub_pt"] - 0.2, color=MUTED_RGB)
        else:
            _set_run_font(c_p.add_run(line), preset["sub_pt"] - 0.2, color=MUTED_RGB)
        if i == len(contact_lines) - 1:
            _add_bottom_border(c_p, "CBD5E0", size="4")

    # Summary
    summary = _clean_text(tailored.get("summary") or profile.get("summary") or "")
    if summary:
        _add_section_heading(doc, "Summary", preset)
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(1.0)
        p.paragraph_format.line_spacing = preset["line_spacing"]
        _set_run_font(p.add_run(summary), preset["body_pt"])

    # Dedicated bulleted SKILLS section (exact heading + bullets scored higher by ATS checkers)
    skills_map = tailored.get("skills_by_category") or profile.get("skills_by_category") or {}
    if skills_map:
        _add_section_heading(doc, "Skills", preset)
        for category, items in skills_map.items():
            if not items:
                continue
            p = doc.add_paragraph(style="List Bullet")
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(preset["bullet_after"] * 0.6)
            p.paragraph_format.line_spacing = preset["line_spacing"]
            _set_run_font(p.add_run(f"{_clean_text(category)}: "), preset["body_pt"], bold=True)
            _set_run_font(p.add_run(", ".join(_clean_text(i) for i in items if str(i).strip())), preset["body_pt"])

    # Work Experience
    experience = tailored.get("experience") or profile.get("experience") or []
    if experience:
        _add_section_heading(doc, "Work Experience", preset)
        for exp in experience:
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(1.6)
            p.paragraph_format.space_after = Pt(0.3)
            p.paragraph_format.line_spacing = 1.0
            p.paragraph_format.keep_with_next = True
            role = _clean_text(exp.get("role") or "Role")
            company = _clean_text(exp.get("company") or "")
            dur = _clean_text(exp.get("duration") or "")
            header = f"{role}, {company}" if company else role
            _set_run_font(p.add_run(header), preset["body_pt"] + 0.3, bold=True)
            if dur:
                _set_run_font(p.add_run(f" ({dur})"), preset["sub_pt"], italic=True, color=MUTED_RGB)
            for b in (exp.get("bullets") or [])[: preset["max_exp_bullets"]]:
                _add_bullet(doc, str(b), preset)

    # Projects
    projects = (tailored.get("projects") or profile.get("projects") or [])[: preset["max_projects"]]
    if projects:
        _add_section_heading(doc, "Projects", preset)
        for proj in projects:
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(1.6)
            p.paragraph_format.space_after = Pt(0.3)
            p.paragraph_format.line_spacing = 1.0
            p.paragraph_format.keep_with_next = True
            _set_run_font(p.add_run(_clean_text(proj.get("name") or "Project")), preset["body_pt"] + 0.3, bold=True)
            tech = proj.get("tech") or []
            if tech:
                _set_run_font(p.add_run(f" — Tech: {', '.join(_clean_text(t) for t in tech)}"), preset["sub_pt"], italic=True, color=MUTED_RGB)
            for b in (proj.get("bullets") or [])[: preset["max_proj_bullets"]]:
                _add_bullet(doc, str(b), preset)

    # Education (clean comma-separated lines without '|' pipes)
    education = profile.get("education") or []
    if education:
        _add_section_heading(doc, "Education", preset)
        for edu in education:
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(0.6)
            p.paragraph_format.space_after = Pt(0.4)
            p.paragraph_format.line_spacing = 1.0
            deg = _clean_text(edu.get("degree") or "")
            inst = _clean_text(edu.get("institution") or "")
            year = _clean_text(edu.get("year") or "")
            score = _clean_text(edu.get("score") or "")
            _set_run_font(p.add_run(deg), preset["body_pt"], bold=True)
            tail = ", ".join(x for x in [inst, year, score] if x)
            if tail:
                _set_run_font(p.add_run(f" — {tail}"), preset["sub_pt"], color=MUTED_RGB)

    # Achievements & Certifications (bulleted, no '|' pipes)
    achievements = (tailored.get("achievements") or profile.get("achievements") or [])[: preset["max_achievements"]]
    if achievements:
        _add_section_heading(doc, "Achievements", preset)
        for item in achievements:
            _add_bullet(doc, str(item), preset)

    certs = tailored.get("certifications") or profile.get("certifications") or []
    if certs:
        _add_section_heading(doc, "Certifications", preset)
        for cert in certs:
            _add_bullet(doc, str(cert), preset)

    doc.save(str(out_path))


def build_tailored_docx(profile: dict[str, Any], tailored: dict[str, Any], out_path: Path) -> Path:
    """Create a readable (>= 9.0pt body), single-column, 1-page-targeted .docx resume.

    Progressively compacts spacing & secondary bullet count until estimated fill <= 0.96
    of a US Letter page (never drops body font below 9.0pt).
    """
    from ats import estimate_pages

    out_path.parent.mkdir(parents=True, exist_ok=True)
    for preset in LAYOUT_PRESETS:
        _render_once(profile, tailored, out_path, preset)
        est_pages, _, _ = estimate_pages(out_path)
        if est_pages <= 0.96:
            break

    if not out_path.is_file() or out_path.stat().st_size == 0:
        raise RuntimeError(f"Failed to write resume file: {out_path}")
    return out_path
