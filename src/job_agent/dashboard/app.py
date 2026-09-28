import json
from dataclasses import asdict
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from pydantic import BaseModel

from job_agent.answers import JobAnswers, check_against_bank, load_bank, load_job_answers, save_job_answers
from job_agent.config import DASHBOARD_PORT, Paths
from job_agent.store import InvalidTransition, JobNotFound, Store

STATIC = Path(__file__).parent / "static"


class SkipIn(BaseModel):
    reason: str = ""


class RetailorIn(BaseModel):
    note: str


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

    return app
