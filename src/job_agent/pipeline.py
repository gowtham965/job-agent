import json

from job_agent.answers import check_against_bank, load_bank, load_job_answers
from job_agent.config import Paths
from job_agent.keywords import match_detail, match_pct, vocabulary
from job_agent.lint import lint_resume
from job_agent.profile import ProfileValidationError, load_profile
from job_agent.render import render_resume
from job_agent.resume import ResumeValidationError, load_resume, resume_text
from job_agent.store import Store
from job_agent.verify import verify


def _previous_attempt(report_path) -> int:
    if not report_path.exists():
        return 0
    try:
        return int(json.loads(report_path.read_text(encoding="utf-8")).get("attempt", 0))
    except (ValueError, json.JSONDecodeError):
        return 0


def run_render(paths: Paths, store: Store, job_id: int) -> dict:
    store.get(job_id)
    job_dir = paths.job_dir(job_id)
    report_path = job_dir / "report.json"
    report = {
        "job_id": job_id, "attempt": _previous_attempt(report_path) + 1, "ok": False, "errors": [],
        "verify": [], "lint": [], "layout": None, "match_pct": None, "matched": [], "missing": [],
    }
    try:
        profile = load_profile(str(paths.profile))
        resume = load_resume(str(job_dir / "resume.yaml"))
    except (ProfileValidationError, ResumeValidationError) as e:
        report["errors"].append(str(e))
    else:
        result = verify(profile, resume)
        report["verify"] = result.violations
        report["lint"] = lint_resume(resume)
        if result.ok:
            layout = render_resume(profile, resume, job_dir)
            report["layout"] = layout.to_dict()
            jd_path = job_dir / "jd.md"
            jd = jd_path.read_text(encoding="utf-8") if jd_path.exists() else ""
            matched, missing = match_detail(jd, resume_text(resume), vocabulary(profile))
            report.update(matched=matched, missing=missing, match_pct=match_pct(matched, missing))
            store.set_match(job_id, report["match_pct"])
            report["ok"] = layout.ok
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def ready_problems(paths: Paths, job_id: int) -> list[str]:
    job_dir = paths.job_dir(job_id)
    problems = []
    report_path = job_dir / "report.json"
    if not report_path.exists() or not json.loads(report_path.read_text(encoding="utf-8")).get("ok"):
        problems.append("latest render report is missing or not ok; run `job-agent render` until ok")
    answers_path = job_dir / "answers.json"
    if not answers_path.exists():
        problems.append("answers.json missing; run `job-agent set-answers`")
    else:
        problems += check_against_bank(load_job_answers(answers_path), load_bank(paths.answers))
    return problems
