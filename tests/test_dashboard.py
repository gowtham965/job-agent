import json

import pytest
from fastapi.testclient import TestClient

from conftest import write_yaml
from job_agent.dashboard.app import create_app
from job_agent.store import Store


@pytest.fixture
def client(home):
    write_yaml(home.answers, {"notice_period": "Immediate"})
    with Store(home.db) as s:
        s.add_job(site="linkedin", url="https://x.com/1", company="Acme", title="AI Engineer", tier="good_fit")
        s.set_status(1, "ready")
    d = home.job_dir(1)
    (d / "jd.md").write_text("Need Python & LangGraph", encoding="utf-8")
    (d / "report.json").write_text(json.dumps({"ok": True, "matched": ["Python"], "missing": []}), encoding="utf-8")
    (d / "answers.json").write_text(json.dumps({"answers": [
        {"question": "Notice?", "answer": "Immediate", "source": "bank", "bank_key": "notice_period"},
        {"question": "Why us?", "answer": "RAG work.", "source": "drafted"},
    ]}), encoding="utf-8")
    (d / "resume.pdf").write_bytes(b"%PDF-1.4 fake")
    return TestClient(create_app(home))


def test_index_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "job-agent" in r.text


def test_list_and_detail(client):
    jobs = client.get("/api/jobs?status=ready").json()
    assert [j["id"] for j in jobs] == [1]
    d = client.get("/api/jobs/1").json()
    assert d["jd"].startswith("Need Python")
    assert d["report"]["matched"] == ["Python"]
    assert d["answers"]["answers"][1]["source"] == "drafted"
    assert d["has_pdf"] is True


def test_pdf_served(client):
    r = client.get("/api/jobs/1/resume.pdf")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"


def test_missing_job_404(client):
    assert client.get("/api/jobs/42").status_code == 404


def test_edit_answers_rejects_bank_mismatch(client):
    body = {"answers": [{"question": "Notice?", "answer": "60 days", "source": "bank", "bank_key": "notice_period"}]}
    assert client.put("/api/jobs/1/answers", json=body).status_code == 422
    body["answers"][0].update(answer="Immediate")
    body["answers"].append({"question": "Why us?", "answer": "Edited.", "source": "drafted", "edited": True})
    assert client.put("/api/jobs/1/answers", json=body).status_code == 200
    assert client.get("/api/jobs/1").json()["answers"]["answers"][1]["answer"] == "Edited."


def test_approve_then_cannot_approve_again(client):
    assert client.post("/api/jobs/1/approve").json()["status"] == "approved"
    assert client.post("/api/jobs/1/approve").status_code == 409


def test_retailor_sets_note_and_returns_to_found(client):
    r = client.post("/api/jobs/1/retailor", json={"note": "emphasise LangGraph"})
    assert r.json()["status"] == "found" and r.json()["note"] == "emphasise LangGraph"


def test_counts(client):
    assert client.get("/api/counts").json() == {"ready": 1}


def test_jobs_list_includes_ats_score(client, home):
    with Store(home.db) as s:
        s.set_ats(1, 82)
    assert client.get("/api/jobs?status=ready").json()[0]["ats_score"] == 82
