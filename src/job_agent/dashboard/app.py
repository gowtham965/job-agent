import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from pydantic import BaseModel

from job_agent.answers import JobAnswers, check_against_bank, load_bank, load_job_answers, save_job_answers
from job_agent.config import DASHBOARD_PORT, Paths
from job_agent.referrals import ELIGIBLE_JOB_STATUSES, Drafts, follow_up_due
from job_agent.store import ContactNotFound, InvalidTransition, JobNotFound, Store

STATIC = Path(__file__).parent / "static"
# Jobs no longer pursued; their contacts are hidden from the Referrals tab.
CLOSED_STATUSES = ("skipped", "rejected", "expired")
# Applied jobs stay in Referrals (contacts may still reply) but are no longer held.
APPLIED_STATUSES = ("filled", "submitted")


class SkipIn(BaseModel):
    reason: str = ""


class RetailorIn(BaseModel):
    note: str


class StatusIn(BaseModel):
    status: str


class ApproveAllIn(BaseModel):
    ids: list[int]


def create_app(paths: Paths, port: int = DASHBOARD_PORT, allow_test_host: bool = False) -> FastAPI:
    app = FastAPI(title="job-agent")
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}", "127.0.0.1", "localhost"}
    if allow_test_host:
        allowed_hosts.add("testserver")

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        # DNS-rebinding guard: only answer requests addressed to the loopback host.
        if request.headers.get("host", "").lower() not in allowed_hosts:
            return PlainTextResponse("forbidden host", status_code=403)
        # Cross-site request guard: a custom header forces a CORS preflight, which we never grant.
        if request.method != "GET" and request.headers.get("x-job-agent") != "1":
            return PlainTextResponse("missing X-Job-Agent header", status_code=403)
        return await call_next(request)

    def _job(store: Store, job_id: int):
        try:
            return store.get(job_id)
        except JobNotFound:
            raise HTTPException(404, f"job {job_id} not found")

    def _transition(job_id: int, status: str, **kw) -> dict:
        with Store(paths.db) as s:
            _job(s, job_id)
            try:
                return asdict(s.set_status(job_id, status, **kw))
            except InvalidTransition as e:
                raise HTTPException(409, str(e))

    def _contact(store: Store, contact_id: int):
        try:
            return store.get_contact(contact_id)
        except ContactNotFound:
            raise HTTPException(404, f"contact {contact_id} not found")

    @app.get("/", response_class=HTMLResponse)
    def index():
        return (STATIC / "index.html").read_text(encoding="utf-8")

    @app.get("/api/counts")
    def counts():
        with Store(paths.db) as s:
            return s.counts()

    @app.get("/api/jobs")
    def jobs(status: str = "ready"):
        with Store(paths.db) as s:
            return [asdict(j) for j in s.list(status)]

    @app.get("/api/jobs/{job_id}")
    def job(job_id: int):
        with Store(paths.db) as s:
            j = _job(s, job_id)
        d = paths.job_dir(job_id)
        return {
            "job": asdict(j),
            "jd": (d / "jd.md").read_text(encoding="utf-8") if (d / "jd.md").exists() else "",
            "report": json.loads((d / "report.json").read_text(encoding="utf-8")) if (d / "report.json").exists() else None,
            "answers": load_job_answers(d / "answers.json").model_dump() if (d / "answers.json").exists() else None,
            "has_pdf": (d / "resume.pdf").exists(),
        }

    @app.get("/api/jobs/{job_id}/resume.pdf")
    def resume_pdf(job_id: int):
        with Store(paths.db) as s:
            _job(s, job_id)  # 404 before job_dir() creates a folder
        pdf = paths.job_dir(job_id) / "resume.pdf"
        if not pdf.exists():
            raise HTTPException(404, "no resume rendered yet")
        return FileResponse(pdf, media_type="application/pdf")

    @app.put("/api/jobs/{job_id}/answers")
    def put_answers(job_id: int, body: JobAnswers):
        with Store(paths.db) as s:
            if _job(s, job_id).status != "ready":
                raise HTTPException(409, "answers can only be edited while the job is ready")
        errors = check_against_bank(body, load_bank(paths.answers))
        if errors:
            raise HTTPException(422, errors)
        save_job_answers(paths.job_dir(job_id) / "answers.json", body)
        return {"ok": True}

    @app.post("/api/jobs/{job_id}/approve")
    def approve(job_id: int):
        return _transition(job_id, "approved")

    @app.post("/api/jobs/approve-all")
    def approve_all(body: ApproveAllIn):
        # Approves exactly the ids the user was shown, and only those still `ready`;
        # jobs that arrived or changed after the list loaded are left alone.
        approved, skipped = [], []
        with Store(paths.db) as s:
            for job_id in body.ids:
                try:
                    if s.get(job_id).status != "ready":
                        skipped.append(job_id)
                        continue
                    s.set_status(job_id, "approved")
                    approved.append(job_id)
                except (JobNotFound, InvalidTransition):
                    skipped.append(job_id)
        return {"approved": approved, "skipped": skipped}

    @app.post("/api/jobs/{job_id}/skip")
    def skip(job_id: int, body: SkipIn):
        return _transition(job_id, "skipped", reason=body.reason or None)

    @app.post("/api/jobs/{job_id}/retailor")
    def retailor(job_id: int, body: RetailorIn):
        job = _transition(job_id, "found", note=body.note)
        report = paths.job_dir(job_id) / "report.json"
        if report.exists():  # the next render starts again at attempt 1
            report.replace(report.with_name("report.prev.json"))
        return job

    def _hold_json(s: Store, job_id: int, now: datetime) -> dict:
        status = s.get(job_id).status
        if status in APPLIED_STATUSES:
            return {"held": False, "ends_at": None, "reason": "applied"}
        if status not in ELIGIBLE_JOB_STATUSES:
            return {"held": False, "ends_at": None, "reason": "inactive"}
        return asdict(s.hold(job_id, now=now))

    @app.get("/api/referrals")
    def referrals():
        now = datetime.now(timezone.utc)
        with Store(paths.db) as s:
            # Closed jobs (skipped, rejected, expired) drop out of Referrals entirely.
            open_ = {c.job_id for c in s.list_contacts() if s.get(c.job_id).status not in CLOSED_STATUSES}
            by_job: dict[int, list] = {}
            for c in s.list_contacts():
                if c.job_id in open_:
                    by_job.setdefault(c.job_id, []).append(c)
            jobs = [
                {
                    "job": asdict(s.get(job_id)),
                    "hold": _hold_json(s, job_id, now),
                    "contacts": [{**asdict(c), "follow_up_due": follow_up_due(c.status, c.sent_at, bool(c.followed_up), now)}
                                 for c in cs],
                }
                for job_id, cs in by_job.items()
            ]
            due = [{**d, "job_title": s.get(d["job_id"]).title}
                   for d in s.contact_quota(now=now)["follow_ups_due"] if d["job_id"] in open_]
            ready = [
                {"id": c.id, "job_id": c.job_id, "name": c.name, "job_title": s.get(c.job_id).title,
                 "follow_up": c.follow_up}
                for c in s.list_contacts()
                if c.status == "sent" and c.follow_up is not None and c.job_id in open_
            ]
        return {"jobs": jobs, "follow_ups_due": due, "follow_ups_ready": ready}

    @app.put("/api/contacts/{contact_id}/drafts")
    def put_drafts(contact_id: int, body: Drafts):
        with Store(paths.db) as s:
            _contact(s, contact_id)
            try:
                return asdict(s.update_contact_drafts(contact_id, body))
            except InvalidTransition as e:
                raise HTTPException(409, str(e))
            except ValueError as e:
                raise HTTPException(422, str(e))

    @app.post("/api/contacts/{contact_id}/status")
    def post_contact_status(contact_id: int, body: StatusIn):
        with Store(paths.db) as s:
            _contact(s, contact_id)
            try:
                return asdict(s.set_contact_status(contact_id, body.status))
            except InvalidTransition as e:
                raise HTTPException(409, str(e))

    @app.post("/api/jobs/{job_id}/apply-now")
    def apply_now(job_id: int):
        with Store(paths.db) as s:
            _job(s, job_id)
            return asdict(s.set_hold_override(job_id))

    return app
