import argparse
import json
import os
from dataclasses import asdict
from pathlib import Path

from pydantic import ValidationError

from job_agent.answers import JobAnswers, check_against_bank, load_bank, load_job_answers, save_job_answers
from job_agent.config import DASHBOARD_HOST, DASHBOARD_PORT, Paths
from job_agent.pipeline import ready_problems, run_render
from job_agent.referrals import CONTACT_STATUSES, ContactIn, auto_fill_reason
from job_agent.store import SITES, TIERS, TRANSITIONS, ContactNotFound, InvalidTransition, JobNotFound, Store


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str, ensure_ascii=False))


def cmd_add_job(args, paths, store):
    jd = Path(args.jd_file).read_text(encoding="utf-8")
    job_id, created = store.add_job(site=args.site, url=args.url, company=args.company, title=args.title,
                                    tier=args.tier, location=args.location, min_years=args.min_years)
    if created:
        (paths.job_dir(job_id) / "jd.md").write_text(jd, encoding="utf-8")
    _print({"id": job_id, "created": created})
    return 0


def cmd_reject(args, paths, store):
    _print({"ok": True, "job": asdict(store.set_status(args.id, "rejected", reason=args.reason))})
    return 0


EDITABLE = ("found", "needs_attention", "ready")


def _frozen(store, job_id) -> bool:
    status = store.get(job_id).status
    if status in EDITABLE:
        return False
    _print({"ok": False, "errors": [f"job {job_id} is {status}; artifacts are frozen"]})
    return True


def cmd_render(args, paths, store):
    if _frozen(store, args.id):
        return 1
    _print(run_render(paths, store, args.id))
    return 0


def cmd_set_answers(args, paths, store):
    if _frozen(store, args.id):
        return 1
    try:
        ja = JobAnswers.model_validate_json(Path(args.file).read_text(encoding="utf-8"))
    except ValidationError as e:
        _print({"ok": False, "errors": [str(e)]})
        return 1
    errors = check_against_bank(ja, load_bank(paths.answers))
    if not errors:
        save_job_answers(paths.job_dir(args.id) / "answers.json", ja)
    _print({"ok": not errors, "errors": errors})
    return 0 if not errors else 1


def cmd_mark(args, paths, store):
    if args.status == "approved" and store.get(args.id).status != "filled":
        # approval is the user's decision in the dashboard; the CLI only returns a declined `filled` job
        _print({"ok": False, "errors": [f"job {args.id}: only the user approves jobs (via the dashboard); "
                                        "`mark approved` is allowed only from filled"]})
        return 1
    if args.status == "ready":
        problems = ready_problems(paths, args.id)
        if problems:
            _print({"ok": False, "errors": problems})
            return 1
    if args.url is not None and args.status != "filled":
        _print({"ok": False, "errors": ["--url is only for `mark <id> filled` (the application page to review)"]})
        return 1
    job = store.set_status(args.id, args.status, reason=args.reason, filled_url=args.url)
    _print({"ok": True, "job": asdict(job)})
    return 0


def cmd_referrals_none(args, paths, store):
    _print({"ok": True, "job": asdict(store.set_no_referrals(args.id))})
    return 0


AUTO_APPROVE_TIERS = ("good_fit",)


def cmd_auto_approve(args, paths, store):
    # The user's standing rule: good_fit roles with a strong resume are approved unattended;
    # stretch/unclear (and anything below the ATS bar) stay `ready` for the user in the dashboard.
    approved, left = [], []
    for job in store.list("ready"):
        brief = {"id": job.id, "title": job.title, "company": job.company, "tier": job.tier, "ats_score": job.ats_score}
        if job.tier not in AUTO_APPROVE_TIERS:
            why = job.tier
        elif job.ats_score is None:
            why = "no ATS score"
        elif job.ats_score < args.min_ats:
            why = f"ATS {job.ats_score} < {args.min_ats}"
        else:
            problems = ready_problems(paths, job.id)
            why = "; ".join(problems) if problems else None
        if why:
            left.append({**brief, "why": why})
            continue
        store.set_status(job.id, "approved", reason=f"auto-approved ({job.tier}, ATS {job.ats_score})")
        approved.append(brief)
    _print({"approved": approved, "left_for_you": left})
    return 0


def cmd_list(args, paths, store):
    _print([asdict(j) for j in store.list(args.status)])
    return 0


def cmd_show(args, paths, store):
    job = store.get(args.id)
    d = paths.job_dir(args.id)
    _print({"job": asdict(job), "dir": str(d), "files": sorted(p.name for p in d.iterdir())})
    return 0


def cmd_next_approved(args, paths, store):
    ready, held = [], []
    for job in store.list("approved"):
        hold = store.hold(job.id)
        if hold.held:
            held.append({"id": job.id, "title": job.title, "company": job.company, "hold_ends_at": hold.ends_at})
            continue
        d = paths.job_dir(job.id)
        answers = load_job_answers(d / "answers.json").model_dump() if (d / "answers.json").exists() else None
        why = auto_fill_reason(hold, [c.status for c in store.list_contacts(job.id)], job.no_referrals_at is not None)
        ready.append({**asdict(job), "resume_pdf": str((d / "resume.pdf").resolve()),
                      "answers": answers, "hold_reason": hold.reason,
                      "auto_fill": why is not None, "auto_fill_reason": why})
    _print({"ready_to_fill": ready, "held": held})
    return 0


def cmd_status(args, paths, store):
    _print({"counts": store.counts(), "answers_blank": load_bank(paths.answers).blank_fields(),
            "profile_exists": paths.profile.exists()})
    return 0


def cmd_contact_quota(args, paths, store):
    _print(store.contact_quota())
    return 0


def cmd_contact_add(args, paths, store):
    contact = ContactIn.model_validate_json(Path(args.file).read_text(encoding="utf-8"))
    contact_id = store.add_contact(args.job_id, contact)
    _print({"ok": True, "contact_id": contact_id, "left_today": store.contact_quota()["left_today"]})
    return 0


def cmd_contact_status(args, paths, store):
    _print({"ok": True, "contact": asdict(store.set_contact_status(args.contact_id, args.status))})
    return 0


def cmd_contact_followup(args, paths, store):
    data = json.loads(Path(args.file).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError('expected a JSON object like {"follow_up": "..."}')
    if not isinstance(data.get("follow_up"), str):
        raise ValueError("follow_up must be a string")
    contact = store.set_follow_up(args.contact_id, data["follow_up"])
    _print({"ok": True, "contact": asdict(contact)})
    return 0


def cmd_contacts(args, paths, store):
    _print([asdict(c) for c in store.list_contacts(args.job)])
    return 0


def cmd_review(args, paths, store):
    from job_agent.profile import load_profile
    from job_agent.resume import ResumeValidationError, load_resume
    from job_agent.resume_review import review_resume

    profile = load_profile(str(paths.profile))
    if args.id:
        jobs = [store.get(args.id)]
    elif args.status or args.all:
        jobs = store.list(args.status)
    else:  # by default resumes that are not submitted yet (approved/filled can go back to ready to fix)
        jobs = [j for st in (*EDITABLE, "approved", "filled") for j in store.list(st)]
    results, counts = [], {"fix": 0, "check": 0}
    for job in jobs:
        d = paths.out / f"{job.id:04d}"  # not job_dir(): don't create folders for jobs without a resume
        if not (d / "resume.yaml").exists():
            continue
        entry = {"id": job.id, "company": job.company, "title": job.title, "status": job.status}
        try:
            findings = review_resume(profile, load_resume(str(d / "resume.yaml")), d / "resume.pdf")
        except ResumeValidationError as e:
            findings = [{"pass": "load", "severity": "fix", "message": str(e)}]
        for f in findings:
            counts[f["severity"]] += 1
        if findings or not args.only_issues:
            results.append({**entry, "findings": findings})
    _print({"summary": {"resumes": len(results) if not args.only_issues else None,
                        "with_fixes": sum(1 for r in results if any(f["severity"] == "fix" for f in r["findings"])),
                        **counts},
            "jobs": results})
    return 0


def cmd_skills_audit(args, paths, store):
    from job_agent.profile import load_profile
    from job_agent.resume import ResumeValidationError, load_resume
    from job_agent.skills_audit import audit_skills

    profile = load_profile(str(paths.profile))
    if args.id:
        jobs = [store.get(args.id)]
    elif args.status or args.all:
        jobs = store.list(args.status)
    else:  # by default only resumes that can still be changed
        jobs = [j for st in EDITABLE for j in store.list(st)]
    results, counts = [], {"fix": 0, "add": 0, "consider": 0, "info": 0}
    for job in jobs:
        d = paths.out / f"{job.id:04d}"  # not job_dir(): don't create folders for jobs without a resume
        if not (d / "resume.yaml").exists():
            continue
        entry = {"id": job.id, "company": job.company, "title": job.title, "status": job.status,
                 "editable": job.status in EDITABLE}
        try:
            resume = load_resume(str(d / "resume.yaml"))
        except ResumeValidationError as e:
            results.append({**entry, "error": str(e), "suggestions": []})
            continue
        jd = (d / "jd.md").read_text(encoding="utf-8") if (d / "jd.md").exists() else ""
        try:
            report = json.loads((d / "report.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            report = None
        suggestions = audit_skills(profile, resume, jd, job.title, report)
        for s in suggestions:
            counts[s["severity"]] += 1
        if suggestions or not args.only_issues:
            results.append({**entry, "suggestions": suggestions})
    _print({"summary": {"jobs_checked": sum(1 for j in jobs if (paths.out / f"{j.id:04d}" / "resume.yaml").exists()),
                        "jobs_with_fixes": sum(1 for r in results if any(s["severity"] == "fix" for s in r["suggestions"])),
                        **counts},
            "jobs": results})
    return 0


def cmd_career_sweep(args, paths, store):
    from job_agent.career_pages import load_companies, sweep

    companies = load_companies()
    if args.company:
        wanted = {c.lower() for c in args.company}
        companies = [c for c in companies if c["company"].lower() in wanted]
    jd_dir = Path(args.jd_dir) if args.jd_dir else None
    if jd_dir:
        jd_dir.mkdir(parents=True, exist_ok=True)
    known = {j.url for j in store.list()}
    _print(sweep(companies, days=args.days, known_urls=known, jd_dir=jd_dir))
    return 0


def cmd_serve(args, paths, store):
    import uvicorn

    from job_agent.dashboard.app import create_app

    _print({"ok": True, "url": f"http://{DASHBOARD_HOST}:{args.port}"})
    uvicorn.run(create_app(paths, port=args.port), host=DASHBOARD_HOST, port=args.port)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="job-agent")
    parser.add_argument("--home", default=os.environ.get("JOB_AGENT_HOME", "."))
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("add-job")
    p.add_argument("--site", required=True, choices=SITES)
    p.add_argument("--url", required=True)
    p.add_argument("--company", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--location")
    p.add_argument("--jd-file", required=True)
    p.add_argument("--min-years", type=int)
    p.add_argument("--tier", required=True, choices=TIERS)
    p.set_defaults(func=cmd_add_job)

    p = sub.add_parser("reject")
    p.add_argument("id", type=int)
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_reject)

    p = sub.add_parser("render")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_render)

    p = sub.add_parser("set-answers")
    p.add_argument("id", type=int)
    p.add_argument("--file", required=True)
    p.set_defaults(func=cmd_set_answers)

    p = sub.add_parser("mark")
    p.add_argument("id", type=int)
    p.add_argument("status", choices=sorted(TRANSITIONS))
    p.add_argument("--reason")
    p.add_argument("--url", help="with `filled`: the application page the browser ended on, for the user to review and submit")
    p.set_defaults(func=cmd_mark)

    p = sub.add_parser("referrals-none", help="record that the referral search found nobody to contact for a job")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_referrals_none)

    p = sub.add_parser("list")
    p.add_argument("--status", choices=sorted(TRANSITIONS))
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("show")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("auto-approve", help="approve ready good_fit jobs whose ATS score meets the bar")
    p.add_argument("--min-ats", type=int, default=70)
    p.set_defaults(func=cmd_auto_approve)

    sub.add_parser("next-approved").set_defaults(func=cmd_next_approved)
    sub.add_parser("status").set_defaults(func=cmd_status)

    sub.add_parser("contact-quota").set_defaults(func=cmd_contact_quota)

    p = sub.add_parser("contact-add")
    p.add_argument("job_id", type=int)
    p.add_argument("--file", required=True)
    p.set_defaults(func=cmd_contact_add)

    p = sub.add_parser("contact-status")
    p.add_argument("contact_id", type=int)
    p.add_argument("status", choices=CONTACT_STATUSES)
    p.set_defaults(func=cmd_contact_status)

    p = sub.add_parser("contact-followup")
    p.add_argument("contact_id", type=int)
    p.add_argument("--file", required=True)
    p.set_defaults(func=cmd_contact_followup)

    p = sub.add_parser("contacts")
    p.add_argument("--job", type=int)
    p.set_defaults(func=cmd_contacts)

    p = sub.add_parser("review", help="four-pass review of tailored resumes: skills, summary/projects, experience, PDF details")
    p.add_argument("--id", type=int)
    p.add_argument("--status", choices=sorted(TRANSITIONS))
    p.add_argument("--all", action="store_true", help="include submitted and closed jobs")
    p.add_argument("--only-issues", action="store_true", help="hide resumes with no findings")
    p.set_defaults(func=cmd_review)

    p = sub.add_parser("skills-audit", help="check the skills section of tailored resumes and suggest changes")
    p.add_argument("--id", type=int)
    p.add_argument("--status", choices=sorted(TRANSITIONS))
    p.add_argument("--all", action="store_true", help="include frozen resumes (approved, submitted, ...)")
    p.add_argument("--only-issues", action="store_true", help="hide resumes with no suggestions")
    p.set_defaults(func=cmd_skills_audit)

    p = sub.add_parser("career-sweep", help="read company career pages (data/career_pages.yaml) for new AI/ML jobs in India")
    p.add_argument("--days", type=int, default=7, help="only jobs posted in the last N days")
    p.add_argument("--jd-dir", help="save each match's job description here, for add-job --jd-file")
    p.add_argument("--company", action="append", help="limit to these companies (repeatable)")
    p.set_defaults(func=cmd_career_sweep)

    p = sub.add_parser("serve")
    p.add_argument("--port", type=int, default=DASHBOARD_PORT)
    p.set_defaults(func=cmd_serve)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    paths = Paths(Path(args.home).resolve())
    with Store(paths.db) as store:
        try:
            return args.func(args, paths, store)
        except JobNotFound as e:
            _print({"ok": False, "errors": [f"job {e} not found"]})
            return 2
        except ContactNotFound as e:
            _print({"ok": False, "errors": [f"contact {e} not found"]})
            return 2
        except (InvalidTransition, ValueError, OSError) as e:
            _print({"ok": False, "errors": [str(e)]})
            return 1
