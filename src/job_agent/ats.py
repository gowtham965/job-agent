import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from pypdf import PdfReader

from job_agent import config
from job_agent.keywords import match_detail, match_pct
from job_agent.profile import Profile
from job_agent.resume import Resume
from job_agent.terms import contains_term
from job_agent.verify import numbers_in, profile_text

SECTION_HEADINGS = {
    "summary": "Summary",
    "skills": "Skills",
    "projects": "Projects",
    "experience": "Experience",
    "education": "Education",
}
TITLE_STOPWORDS = {"senior", "sr", "junior", "jr", "lead", "staff", "principal", "intern", "internship",
                   "trainee", "fresher", "graduate", "i", "ii", "iii"}
WEIGHTS = {"keywords": 0.60, "title": 0.15, "parse": 0.15, "metrics": 0.10}


@dataclass
class AtsReport:
    score: int
    keyword_pct: float | None
    matched: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    addable: list[str] = field(default_factory=list)  # missing JD terms that profile.yaml does contain
    title_match: bool = False
    parse_issues: list[str] = field(default_factory=list)
    metric_bullets_pct: float = 0.0

    @property
    def below_target(self) -> bool:
        return self.score < config.ATS_TARGET

    def to_dict(self) -> dict:
        d = asdict(self)
        d["below_target"] = self.below_target
        return d


def pdf_text(pdf_path: Path) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(str(pdf_path)).pages)


def _squash(text: str) -> str:
    return " ".join(text.split())


def find_parse_issues(text: str, profile: Profile, resume: Resume) -> list[str]:
    flat = _squash(text).lower()
    issues = []
    for label, value in (("name", profile.contact.name), ("email", profile.contact.email), ("phone", profile.contact.phone)):
        if value and _squash(value).lower() not in flat:
            issues.append(f"{label} not found in PDF text")
    lines = [_squash(line).lower() for line in text.splitlines()]
    positions = []
    for section in resume.section_order:
        if (section == "projects" and not resume.projects) or (section == "experience" and not resume.work):
            continue
        heading = SECTION_HEADINGS[section]
        if heading.lower() in lines:
            positions.append(lines.index(heading.lower()))
        else:
            issues.append(f"heading '{heading}' not found on its own line in PDF text")
    if positions != sorted(positions):
        issues.append("section headings are out of order in PDF text")
    return issues


def title_words(job_title: str) -> list[str]:
    core = re.split(r"\s+[-–|]\s+|\(|,", job_title)[0]
    return [w for w in core.split() if w.lower().strip(".") not in TITLE_STOPWORDS]


def title_matches(job_title: str, summary: str) -> bool:
    words = title_words(job_title)
    return bool(words) and all(contains_term(summary, w) for w in words)


def metric_bullets_pct(resume: Resume) -> float:
    bullets = [b.text for p in resume.projects for b in p.bullets] + [b.text for w in resume.work for b in w.bullets]
    if not bullets:
        return 0.0
    return round(100 * sum(1 for t in bullets if numbers_in(t)) / len(bullets), 1)


def score_ats(profile: Profile, resume: Resume, job_title: str, jd_text: str, pdf_path: Path,
              vocab: list[str]) -> AtsReport:
    text = pdf_text(pdf_path)
    matched, missing = match_detail(jd_text, _squash(text), vocab)
    keyword_pct = match_pct(matched, missing)
    ptext = profile_text(profile)
    addable = [t for t in missing if contains_term(ptext, t)]
    title = title_matches(job_title, resume.summary)
    issues = find_parse_issues(text, profile, resume)
    metrics = metric_bullets_pct(resume)
    parts = {
        "keywords": 1.0 if keyword_pct is None else keyword_pct / 100,
        "title": 1.0 if title else 0.0,
        "parse": max(0.0, 1 - 0.25 * len(issues)),
        "metrics": min(1.0, metrics / 50),
    }
    score = round(100 * sum(WEIGHTS[k] * v for k, v in parts.items()))
    return AtsReport(score, keyword_pct, matched, missing, addable, title, issues, metrics)
