from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from config import Config
from db import canonicalize_url, email_domain

USER_AGENT = "Mozilla/5.0 (compatible; DotNetJobAgent/1.0)"

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
IGNORE_EMAIL_PREFIXES = (
    "noreply@", "no-reply@", "donotreply@", "mailer-daemon@", "privacy@", "legal@",
    "dpo@", "abuse@", "security@", "billing@", "sales@", "media@", "press@", "support@",
)
IGNORE_EMAIL_DOMAINS = {
    "example.com", "greenhouse.io", "lever.co", "workday.com", "myworkdayjobs.com",
    "naukri.com", "indeed.com", "linkedin.com", "glassdoor.com", "internshala.com",
    "sentry.io", "w3.org",
}
IGNORE_EMAIL_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js")
APPLY_LABEL_RE = re.compile(
    r"(apply\s+by\s+email|send\s+(?:your\s+)?(?:resume|cv)|share\s+(?:your\s+)?(?:resume|cv)|email\s+(?:your\s+)?(?:resume|cv)|apply\s+at|drop\s+(?:your\s+)?(?:resume|cv)|hr\s+email|careers\s+email)",
    re.I,
)

SENIOR_TITLE_RE = re.compile(
    r"\b(senior|sr\.?|lead|principal|staff|architect|manager|director|vp|head of|sde[\s\-]*[23ii]+)\b",
    re.I,
)
EXP_YEARS_RE = re.compile(r"\b([3-9]|1[0-9])\s*\+?\s*(?:to\s*\d+\s*)?(?:years?|yrs?)\b", re.I)
INTERN_RE = re.compile(r"\b(intern|internship|trainee|apprentice)\b", re.I)
FRESHER_RE = re.compile(
    r"\b(fresher|entry[\s\-]*level|graduate|junior|jr\.?|associate|0[\s\-]*[\–\-to]*\s*[12]\s*(?:years?|yrs?))\b",
    re.I,
)
CLOSED_JOB_RE = re.compile(
    r"\b(position\s+(?:has\s+been\s+)?closed|no\s+longer\s+accepting\s+applications|job\s+(?:is\s+)?expired|applications?\s+closed|role\s+filled)\b",
    re.I,
)
BOND_RE = re.compile(r"\b(service\s+agreement|bond\s+of|\d+[\s\-]*year(?:s)?\s+bond|training\s+bond)\b", re.I)
SHIFT_RE = re.compile(r"\b(night\s+shift|rotational\s+shift|us\s+shift|uk\s+shift)\b", re.I)
IMMEDIATE_RE = re.compile(r"\b(immediate\s+joiner|join\s+immediately|immediate\s+start)\b", re.I)
DEGREE_RE = re.compile(r"\b(b\.?\s?tech|b\.?\s?e\.?|bca|mca|b\.?\s?sc|m\.?\s?sc|computer\s+science)\b", re.I)

LPA_RE = re.compile(r"\b(\d{1,2}(?:\.\d{1,2})?)\s*(?:[-–to]+\s*(\d{1,2}(?:\.\d{1,2})?))?\s*(?:lpa|lakhs?\s*(?:per\s*annum|p\.?a\.?)?|l\.p\.a\.?)\b", re.I)
# Require currency symbol/prefix AND monthly qualifier to avoid matching phone numbers or years as stipend.
STIPEND_RE = re.compile(
    r"(?:rs\.?|inr|₹)\s*([\d,]{4,6})(?:\s*[-–to]+\s*(?:rs\.?|inr|₹)?\s*([\d,]{4,6}))?\s*(?:/\s*mo(?:nth)?|per\s*month|monthly|\bpm\b)",
    re.I,
)
CAPTCHA_HINTS = ("cf-chl", "captcha", "verify you are human", "attention required", "access denied")

TARGET_CITIES = ("pune", "mumbai", "thane", "hyderabad", "navi mumbai")
FOREIGN_LOC_HINTS = (
    "germany", "munich", "münchen", "berlin", "frankfurt", "hamburg", "stuttgart",
    "cologne", "köln", "düsseldorf", "dusseldorf", "hannover", "nuremberg", "leipzig",
    "dresden", "bonn", "essen", "dortmund", "bremen",
    "netherlands", "amsterdam", "alkmaar", "rotterdam",
    "mexico", "north america", "united states", "usa", "canada", "uk",
    "united kingdom", "london", "france", "paris", "spain", "poland",
    "austria", "switzerland", "zurich", "europe", "emea", "australia",
)
RETRYABLE_HTTP_CODES = {429, 500, 502, 503, 504}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = False
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript"}:
            self._skip = True
        elif tag in {"p", "br", "li", "div", "tr", "h1", "h2", "h3", "h4"}:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"}:
            self._skip = False

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self._parts.append(data)

    def text(self) -> str:
        joined = unescape("".join(self._parts))
        return re.sub(r"[ \t]+\n", "\n", re.sub(r"\n{3,}", "\n\n", joined)).strip()


def strip_html(raw: str) -> str:
    if not raw or "<" not in raw:
        return (raw or "").strip()
    parser = _TextExtractor()
    parser.feed(raw)
    return parser.text()


def _base_domain_from_url(url: str) -> str:
    if not url:
        return ""
    try:
        host = urllib.parse.urlsplit(url).netloc.lower().removeprefix("www.")
        return host.split(":", 1)[0]
    except Exception:
        return ""


def _domains_match(em_dom: str, target_dom: str) -> bool:
    if not em_dom or not target_dom:
        return False
    em_dom = em_dom.lower()
    target_dom = target_dom.lower().removeprefix("www.")
    return em_dom == target_dom or em_dom.endswith("." + target_dom)


def extract_verified_email(
    text: str,
    company_url: str = "",
    approved_domains: list[str] | None = None,
) -> tuple[str, str, bool]:
    """Return (email, source_kind, verified).

    source_kind: 'jd_label' | 'domain_match' | 'unverified_jd' | ''
    Never treats privacy/legal/no-reply/vendor/ATS addresses as valid recipients.
    """
    url_dom = _base_domain_from_url(company_url)
    approved = [d.lower().removeprefix("www.") for d in (approved_domains or []) if d]
    best_unverified = ""

    for m in EMAIL_RE.finditer(text or ""):
        addr = m.group(0)
        low = addr.lower()
        dom = email_domain(low)
        if low.startswith(IGNORE_EMAIL_PREFIXES) or low.endswith(IGNORE_EMAIL_EXTS):
            continue
        if dom in IGNORE_EMAIL_DOMAINS or any(dom.endswith("." + bad) for bad in IGNORE_EMAIL_DOMAINS):
            continue

        window_before = (text or "")[max(0, m.start() - 90) : m.start()]
        has_apply_label = APPLY_LABEL_RE.search(window_before) is not None
        dom_matches = _domains_match(dom, url_dom) or any(_domains_match(dom, a) for a in approved)

        if has_apply_label:
            return addr, "jd_label", True
        if dom_matches and not best_unverified:
            return addr, "domain_match", True
        if not best_unverified:
            best_unverified = addr

    if best_unverified:
        return best_unverified, "unverified_jd", False
    return "", "", False


def extract_email(text: str) -> str:
    """Backward-compatible wrapper returning only verified or candidate non-blocked email."""
    addr, _, _ = extract_verified_email(text)
    return addr


def _keyword_in_text(keyword: str, haystack: str) -> bool:
    kw = keyword.lower().strip()
    if not kw:
        return False
    if re.search(r"[^a-z0-9\s]", kw):
        pattern = r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])"
    else:
        pattern = r"\b" + re.escape(kw) + r"\b"
    return re.search(pattern, haystack) is not None


def detect_work_mode(location: str, text: str) -> str:
    combo = f"{location}\n{text}".lower()
    if re.search(r"\bhybrid\b", combo):
        return "hybrid"
    if re.search(r"\b(remote|work from home|wfh)\b", combo):
        return "remote"
    if location.strip():
        return "onsite"
    return "unknown"


def detect_job_type(title: str, jd_text: str) -> str:
    t = title.lower()
    body = jd_text.lower()
    if INTERN_RE.search(t):
        return "intern"
    if SENIOR_TITLE_RE.search(t):
        return "experienced"
    if FRESHER_RE.search(t):
        return "fresher"
    if INTERN_RE.search(body[:500]) and not EXP_YEARS_RE.search(body):
        return "intern"
    if FRESHER_RE.search(body):
        return "fresher"
    if EXP_YEARS_RE.search(body):
        return "experienced"
    return "unknown"


def evaluate_compensation(text: str, job_type: str, cfg: Config) -> tuple[str, bool | None]:
    """Return (display_hint, meets_floor_or_None_if_undisclosed)."""
    if not text:
        return "Not disclosed", None

    if job_type == "intern":
        if re.search(r"\bunpaid\b", text, re.I):
            return "Unpaid", False
        m = STIPEND_RE.search(text)
        if m:
            low = int(m.group(1).replace(",", ""))
            high = int(m.group(2).replace(",", "")) if m.group(2) else low
            if 1000 <= high <= 200000:
                label = f"Rs {low:,}/month" if low == high else f"Rs {low:,}-{high:,}/month"
                return label, high >= cfg.min_intern_stipend_inr

    m_lpa = LPA_RE.search(text)
    if m_lpa:
        low = float(m_lpa.group(1))
        high = float(m_lpa.group(2)) if m_lpa.group(2) else low
        if 0.5 <= high <= 80.0:
            label = f"{low:g} LPA" if low == high else f"{low:g}-{high:g} LPA"
            if job_type == "intern":
                return f"PPO {label}", None
            return label, high >= cfg.min_fresher_ctc_lpa

    m_st = STIPEND_RE.search(text)
    if m_st:
        low = int(m_st.group(1).replace(",", ""))
        high = int(m_st.group(2).replace(",", "")) if m_st.group(2) else low
        if 1000 <= high <= 200000:
            label = f"Rs {low:,}/month" if low == high else f"Rs {low:,}-{high:,}/month"
            return label, high >= cfg.min_intern_stipend_inr

    return "Not disclosed", None


def _location_allowed(location: str, work_mode: str, jd_head: str, target_locs: list[str]) -> bool:
    loc_low = location.lower()
    if any(city in loc_low for city in TARGET_CITIES):
        return True
    if any(f in loc_low for f in FOREIGN_LOC_HINTS) and not any(ok in loc_low for ok in ("india", "worldwide", "anywhere")):
        return False
    if work_mode == "remote" and any(k in target_locs for k in ("remote", "work from home", "wfh")):
        if any(f in jd_head for f in ("us only", "usa only", "eu only", "germany only", "uk only", "north america only")):
            return False
        return True
    return any(loc in loc_low for loc in target_locs if loc not in ("hybrid",))


def _parse_iso_date(raw: str) -> datetime | None:
    s = (raw or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def is_expired_job(posted_at: str, jd_text: str, max_age_days: int = 30) -> tuple[bool, str]:
    if CLOSED_JOB_RE.search(jd_text or ""):
        return True, "JD indicates role is closed/expired"
    dt = _parse_iso_date(posted_at)
    if dt is not None:
        age = (datetime.now(timezone.utc) - dt).days
        if age > max_age_days:
            return True, f"Posting is {age} days old (> {max_age_days} days)"
    return False, ""


def compute_structured_score(
    *,
    title: str,
    jd: str,
    location: str,
    work_mode: str,
    job_type: str,
    comp_ok: bool | None,
    posted_at: str,
    matched_kws: list[str],
    title_kws: list[str],
    cfg: Config,
) -> dict[str, Any]:
    """Independent sub-scores (0-100 total) plus extracted JD flags."""
    title_score = 20 if title_kws else 8
    exp_score = 20 if job_type in {"intern", "fresher"} else (10 if job_type == "unknown" else 0)
    loc_score = 15 if any(c in location.lower() for c in TARGET_CITIES) else (12 if work_mode == "remote" else 0)
    comp_score = 15 if comp_ok is True else (8 if comp_ok is None else 0)  # undisclosed penalized vs verified good pay
    dt = _parse_iso_date(posted_at)
    if dt is None:
        fresh_score = 6
    else:
        age = (datetime.now(timezone.utc) - dt).days
        fresh_score = 10 if age <= 7 else (7 if age <= 14 else (4 if age <= 30 else 0))
    skills_score = min(20, len(matched_kws) * 5)

    total = title_score + exp_score + loc_score + comp_score + fresh_score + skills_score
    return {
        "total": total,
        "title_score": title_score,
        "experience_score": exp_score,
        "location_score": loc_score,
        "compensation_score": comp_score,
        "freshness_score": fresh_score,
        "skills_score": skills_score,
        "comp_disclosed": comp_ok is not None,
        "immediate_joiner": bool(IMMEDIATE_RE.search(jd)),
        "degree_mentioned": bool(DEGREE_RE.search(jd)),
        "shift_warning": SHIFT_RE.search(jd).group(0) if SHIFT_RE.search(jd) else "",
        "bond_warning": BOND_RE.search(jd).group(0) if BOND_RE.search(jd) else "",
    }


def prefilter_job(job: dict[str, Any], cfg: Config) -> tuple[bool, str, dict[str, Any]]:
    title = (job.get("title") or "").strip()
    jd = strip_html(job.get("jd_text") or "")
    location = (job.get("location") or "").strip()
    comp_raw = (job.get("compensation") or "").strip()
    url = canonicalize_url(job.get("url") or "")
    posted_at = (job.get("posted_at") or "").strip()

    job_type = job.get("job_type") or "unknown"
    if job_type == "unknown":
        job_type = detect_job_type(title, jd)

    work_mode = job.get("work_mode") or "unknown"
    if work_mode == "unknown":
        work_mode = detect_work_mode(location, jd)

    comp_label, comp_ok = evaluate_compensation(f"{comp_raw}\n{jd}", job_type, cfg)
    if comp_raw and comp_label == "Not disclosed":
        comp_label = comp_raw

    # Preserve explicit manual recipient verification if already set; otherwise verify strictly.
    if job.get("recruiter_email") and job.get("recipient_verified"):
        email = job["recruiter_email"].strip()
        rec_source = job.get("recipient_source") or "manual"
        rec_verified = True
    elif job.get("recruiter_email"):
        addr = job["recruiter_email"].strip()
        dom = email_domain(addr)
        url_dom = _base_domain_from_url(url)
        dom_ok = _domains_match(dom, url_dom) or any(_domains_match(dom, a) for a in cfg.approved_domains)
        if addr.lower().startswith(IGNORE_EMAIL_PREFIXES) or dom in IGNORE_EMAIL_DOMAINS:
            email, rec_source, rec_verified = "", "", False
        elif dom_ok:
            email, rec_source, rec_verified = addr, "domain_match", True
        else:
            email, rec_source, rec_verified = addr, "unverified_import", False
    else:
        email, rec_source, rec_verified = extract_verified_email(jd, url, cfg.approved_domains)

    title_low = title.lower()
    haystack = f"{title_low}\n{jd.lower()}"
    matched_kws = [kw for kw in cfg.keywords if _keyword_in_text(kw, haystack)]
    title_kws = [kw for kw in cfg.keywords if _keyword_in_text(kw, title_low)]

    breakdown = compute_structured_score(
        title=title,
        jd=jd,
        location=location,
        work_mode=work_mode,
        job_type=job_type,
        comp_ok=comp_ok,
        posted_at=posted_at,
        matched_kws=matched_kws,
        title_kws=title_kws,
        cfg=cfg,
    )
    expired, exp_reason = is_expired_job(posted_at, jd, cfg.max_job_age_days)

    expires_at = ""
    dt_posted = _parse_iso_date(posted_at)
    if dt_posted:
        expires_at = (dt_posted + timedelta(days=cfg.max_job_age_days)).isoformat(timespec="seconds")

    enriched = {
        **job,
        "url": url,
        "jd_text": jd,
        "job_type": job_type,
        "work_mode": work_mode,
        "compensation": comp_label,
        "comp_disclosed": comp_ok is not None,
        "recruiter_email": email,
        "recipient_source": rec_source,
        "recipient_verified": rec_verified,
        "posted_at": posted_at,
        "expires_at": expires_at,
        "score_breakdown_json": breakdown,
    }

    if expired:
        return False, exp_reason, enriched
    if not matched_kws:
        return False, "No target stack (.NET / C# / SQL / React / MERN) keyword match", enriched
    if not title_kws and len(matched_kws) < 2:
        return False, f"Weak keyword match (only '{matched_kws[0]}' in JD, not in title)", enriched
    if job_type == "experienced":
        return False, "Experienced / senior role (not fresher or intern)", enriched
    if not _location_allowed(location, work_mode, jd[:400].lower(), cfg.locations):
        return False, f"Location '{location or 'unspecified'}' outside target list", enriched
    if comp_ok is False:
        return False, f"Compensation below minimum floor ({comp_label})", enriched

    return True, f"Score {breakdown['total']}/100 | Keywords: {', '.join(matched_kws[:5])}", enriched


def _http_get_json(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: int = 20,
    max_retries: int = 3,
    backoff_base: float = 1.0,
) -> Any:
    """GET JSON with exponential backoff on HTTP 429/5xx and transient network errors."""
    last_exc: Exception | None = None
    for attempt in range(max_retries):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code in RETRYABLE_HTTP_CODES and attempt < max_retries - 1:
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                delay = float(retry_after) if (retry_after and retry_after.isdigit()) else backoff_base * (2 ** attempt)
                time.sleep(min(delay, 30.0))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            if attempt < max_retries - 1:
                time.sleep(backoff_base * (2 ** attempt))
                continue
            raise
    raise RuntimeError(f"GET failed after {max_retries} attempts: {last_exc}")


def fetch_remoteok(cfg: Config) -> list[dict[str, Any]]:
    """Public JSON feed (no API key required; mostly global remote roles)."""
    data = _http_get_json("https://remoteok.com/api")
    jobs: list[dict[str, Any]] = []
    if not isinstance(data, list):
        return jobs
    for item in data[1:]:
        if not isinstance(item, dict) or not item.get("position"):
            continue
        tags = " ".join(item.get("tags") or [])
        desc = strip_html(item.get("description") or "")
        jobs.append(
            {
                "source": "remoteok",
                "title": item.get("position", ""),
                "company": item.get("company", ""),
                "location": item.get("location") or "Remote",
                "work_mode": "remote",
                "url": item.get("url") or item.get("apply_url") or "",
                "posted_at": item.get("date") or "",
                "jd_text": f"{desc}\n\nTags: {tags}",
                "compensation": "",
            }
        )
    return jobs


def fetch_arbeitnow(cfg: Config) -> list[dict[str, Any]]:
    """Public JSON feed (no API key required; keeps remote or India listings only)."""
    data = _http_get_json("https://www.arbeitnow.com/api/job-board-api")
    jobs: list[dict[str, Any]] = []
    for item in data.get("data") or []:
        if not isinstance(item, dict):
            continue
        loc = item.get("location") or ("Remote" if item.get("remote") else "")
        if not item.get("remote") and "india" not in loc.lower():
            continue
        created = item.get("created_at")
        posted_at = ""
        if isinstance(created, (int, float)):
            posted_at = datetime.fromtimestamp(created, tz=timezone.utc).isoformat(timespec="seconds")
        jobs.append(
            {
                "source": "arbeitnow",
                "title": item.get("title", ""),
                "company": item.get("company_name", ""),
                "location": loc,
                "work_mode": "remote" if item.get("remote") else "unknown",
                "url": item.get("url", ""),
                "posted_at": posted_at,
                "jd_text": strip_html(item.get("description") or ""),
                "compensation": "",
            }
        )
    return jobs


def fetch_adzuna(cfg: Config, query: str, location: str = "", pages: int = 2) -> list[dict[str, Any]]:
    """Requires free Adzuna API key; best built-in coverage for India."""
    if not (cfg.adzuna_app_id and cfg.adzuna_app_key):
        return []
    jobs: list[dict[str, Any]] = []
    for page in range(1, max(1, pages) + 1):
        params = {
            "app_id": cfg.adzuna_app_id,
            "app_key": cfg.adzuna_app_key,
            "results_per_page": 25,
            "what": query,
            "max_days_old": cfg.max_job_age_days,
            "content-type": "application/json",
        }
        if location:
            params["where"] = location
        url = f"https://api.adzuna.com/v1/api/jobs/{cfg.adzuna_country}/search/{page}?" + urllib.parse.urlencode(params)
        data = _http_get_json(url)
        results = data.get("results") or []
        if not results:
            break
        for item in results:
            sal_min = item.get("salary_min")
            sal_max = item.get("salary_max")
            comp = ""
            if sal_min or sal_max:
                lo = round((sal_min or sal_max) / 100000, 1)
                hi = round((sal_max or sal_min) / 100000, 1)
                comp = f"{lo:g}-{hi:g} LPA" if lo != hi else f"{lo:g} LPA"
            jobs.append(
                {
                    "source": "adzuna",
                    "title": item.get("title", ""),
                    "company": (item.get("company") or {}).get("display_name", "Unknown"),
                    "location": (item.get("location") or {}).get("display_name", ""),
                    "url": item.get("redirect_url", ""),
                    "posted_at": item.get("created") or "",
                    "jd_text": strip_html(item.get("description") or ""),
                    "compensation": comp,
                }
            )
    return jobs


def fetch_jsearch(cfg: Config, query: str) -> list[dict[str, Any]]:
    """Requires optional RapidAPI JSearch key (covers LinkedIn/Indeed/Glassdoor/etc.)."""
    if not cfg.jsearch_rapidapi_key:
        return []
    params = {"query": query, "page": "1", "num_pages": "2", "date_posted": "month"}
    url = f"https://{cfg.jsearch_rapidapi_host}/search?" + urllib.parse.urlencode(params)
    headers = {
        "x-rapidapi-key": cfg.jsearch_rapidapi_key,
        "x-rapidapi-host": cfg.jsearch_rapidapi_host,
    }
    data = _http_get_json(url, headers=headers)
    jobs: list[dict[str, Any]] = []
    for item in data.get("data") or []:
        city = item.get("job_city") or ""
        state = item.get("job_state") or ""
        country = item.get("job_country") or ""
        loc = ", ".join(p for p in [city, state, country] if p) or ("Remote" if item.get("job_is_remote") else "")
        jobs.append(
            {
                "source": "jsearch",
                "title": item.get("job_title", ""),
                "company": item.get("employer_name", "Unknown"),
                "location": loc,
                "work_mode": "remote" if item.get("job_is_remote") else "unknown",
                "url": item.get("job_apply_link") or item.get("job_google_link") or "",
                "posted_at": item.get("job_posted_at_datetime_utc") or "",
                "jd_text": strip_html(item.get("job_description") or ""),
                "compensation": "",
            }
        )
    return jobs


def is_job_still_open(job: dict[str, Any], max_age_days: int = 30) -> tuple[bool, str]:
    """Best-effort freshness check before sending an application."""
    expired, reason = is_expired_job(job.get("posted_at") or "", job.get("jd_text") or "", max_age_days)
    if expired:
        return False, reason
    url = (job.get("url") or "").strip()
    if url and "example.com" not in url.lower():
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method="HEAD")
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                if resp.status == 404 or resp.status == 410:
                    return False, f"Job URL returned HTTP {resp.status}"
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 410):
                return False, f"Job URL returned HTTP {exc.code}"
        except Exception:
            # Network hiccup or HEAD blocked — do not falsely close a valid job.
            pass
    return True, "open"


def fetch_url_text(url: str, timeout: int = 20) -> str:
    """Best-effort fetch of a public job posting URL. Refuses to bypass bot gates/CAPTCHAs."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Could not fetch URL (HTTP {exc.code}). Paste the JD text to a .txt file and import it.") from exc
    low = raw[:3000].lower()
    if any(hint in low for hint in CAPTCHA_HINTS):
        raise RuntimeError("Site blocked automated access (anti-bot/CAPTCHA). Copy the JD manually into a .txt file and run `import --file`.")
    return strip_html(raw)


def import_from_file(path: Path, meta: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    raw = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        data = json.loads(raw)
        if isinstance(data, dict):
            return [data]
        if isinstance(data, list):
            return data
        raise ValueError("JSON file must contain a job object or a list of job objects.")
    info = dict(meta or {})
    info["jd_text"] = raw
    info.setdefault("source", "manual")
    return [info]
