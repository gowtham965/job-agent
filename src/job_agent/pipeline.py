import json
import re

from job_agent.answers import check_against_bank, load_bank, load_job_answers
from job_agent.ats import score_ats
from job_agent.config import Paths
from job_agent.keywords import vocabulary
from job_agent.lint import lint_resume
from job_agent.profile import ProfileValidationError, load_profile
from job_agent.render import render_resume
from job_agent.resume import ResumeValidationError, load_resume
from job_agent.resume_review import review_resume
from job_agent.skills_audit import audit_skills
from job_agent.store import Store
from job_agent.verify import jd_term_violations, verify


def _previous_attempt(report_path) -> int:
    if not report_path.exists():
        return 0
    try:
        return int(json.loads(report_path.read_text(encoding="utf-8")).get("attempt", 0))
    except (ValueError, json.JSONDecodeError):
        return 0


def run_render(paths: Paths, store: Store, job_id: int) -> dict:
    job = store.get(job_id)
    job_dir = paths.job_dir(job_id)
    report_path = job_dir / "report.json"
    report = {
        "job_id": job_id, "attempt": _previous_attempt(report_path) + 1, "ok": False, "errors": [],
        "verify": [], "lint": [], "layout": None, "match_pct": None, "matched": [], "missing": [], "ats": None,
        "skills_audit": [], "review": [],
    }
    try:
        profile = load_profile(str(paths.profile))
        resume = load_resume(str(job_dir / "resume.yaml"))
    except (ProfileValidationError, ResumeValidationError) as e:
        report["errors"].append(str(e))
    else:
        jd_path = job_dir / "jd.md"
        jd = jd_path.read_text(encoding="utf-8") if jd_path.exists() else ""
        violations = verify(profile, resume).violations
        # a term verify() already reported (as a skill or tech term) is not repeated as a JD term
        seen = {q.lower() for v in violations for q in re.findall(r"'([^']+)'", v)}
        violations += [v for v in jd_term_violations(profile, resume, jd) if v.split("'")[1].lower() not in seen]
        report["verify"] = violations
        report["lint"] = lint_resume(resume)
        if not report["verify"]:
            try:
                layout = render_resume(profile, resume, job_dir)
                report["layout"] = layout.to_dict()
                ats = score_ats(profile, resume, job.title, jd, job_dir / "resume.pdf", vocabulary(profile))
                report.update(matched=ats.matched, missing=ats.missing, match_pct=ats.keyword_pct, ats=ats.to_dict())
                store.set_match(job_id, ats.keyword_pct)
                store.set_ats(job_id, ats.score)
                report["ok"] = layout.ok
                # suggestions only, never blocking
                report["skills_audit"] = audit_skills(profile, resume, jd, job.title, report)
                # four-pass review: skills, summary/projects, experience, PDF details and links
                report["review"] = review_resume(profile, resume, job_dir / "resume.pdf")
            except Exception as e:  # e.g. Chromium missing or a corrupt PDF: report it, keep the JSON contract
                report["ok"] = False
                report["errors"].append(f"render failed: {type(e).__name__}: {e}")
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def ready_problems(paths: Paths, job_id: int) -> list[str]:
    job_dir = paths.job_dir(job_id)
    problems = []
    report_path = job_dir / "report.json"
    try:
        report_ok = bool(json.loads(report_path.read_text(encoding="utf-8")).get("ok"))
    except (OSError, ValueError, AttributeError):  # missing or corrupt report
        report_ok = False
    if not report_ok:
        problems.append("latest render report is missing or not ok; run `job-agent render` until ok")
    answers_path = job_dir / "answers.json"
    if not answers_path.exists():
        problems.append("answers.json missing; run `job-agent set-answers`")
    else:
        problems += check_against_bank(load_job_answers(answers_path), load_bank(paths.answers))
    return problems
