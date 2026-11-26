import json
import re

import pytest
from fastapi.testclient import TestClient

from conftest import write_yaml
from job_agent.dashboard.app import STATIC, create_app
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
    return TestClient(create_app(home, allow_test_host=True), headers={"X-Job-Agent": "1"})


@pytest.fixture
def bare_client(client, home):
    """Same app and data, but without the X-Job-Agent header."""
    return TestClient(create_app(home, allow_test_host=True))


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


def test_post_without_header_is_forbidden_and_job_unchanged(bare_client, home):
    assert bare_client.post("/api/jobs/1/approve").status_code == 403
    with Store(home.db) as s:
        assert s.get(1).status == "ready"


def test_post_with_header_allowed(client):
    assert client.post("/api/jobs/1/approve").status_code == 200


def test_get_with_foreign_host_forbidden(client):
    assert client.get("/api/counts", headers={"Host": "evil.example"}).status_code == 403


def test_local_hosts_allowed_without_test_flag(home):
    c = TestClient(create_app(home), headers={"X-Job-Agent": "1"})
    assert c.get("/api/counts").status_code == 403  # "testserver" is not allowed by default
    for host in ("127.0.0.1:8765", "localhost:8765", "127.0.0.1", "localhost"):
        assert c.get("/api/counts", headers={"Host": host}).status_code == 200
    assert c.get("/api/counts", headers={"Host": "127.0.0.1:9999"}).status_code == 403


XSS = ["<script>alert(1)</script>", "<img src=x onerror=alert(1)>"]


def test_xss_payloads_returned_raw_and_index_escapes(home):
    with Store(home.db) as s:
        s.add_job(site="other", url="https://x.com/xss", company=XSS[1], title=XSS[0], tier="good_fit")
    (home.job_dir(1) / "jd.md").write_text(" ".join(XSS), encoding="utf-8")
    c = TestClient(create_app(home, allow_test_host=True), headers={"X-Job-Agent": "1"})
    d = c.get("/api/jobs/1").json()
    assert d["job"]["title"] == XSS[0] and d["job"]["company"] == XSS[1]
    assert d["jd"] == " ".join(XSS)
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for field in ("title", "company", "answer", "reason", "note"):
        uses = list(re.finditer(r"\b\w+\.%s\b" % field, html))
        assert uses, field
        for m in uses:
            escaped = html[:m.start()].endswith("esc(")
            # a truthiness check (`x.reason ? ...`) or a comparison/assignment is not an HTML sink
            not_a_sink = re.match(r"\s*(\?|!==|=[^=])", html[m.end():])
            assert escaped or not_a_sink, (field, html[m.start() - 20:m.end() + 10])
    assert "${jd}" not in html
    assert re.search(r"highlight\(jd,", html)  # jd goes through highlight(), which calls esc() first
    assert "let html = esc(text);" in html


def test_retailor_resets_render_attempts(client, home):
    from job_agent.pipeline import _previous_attempt

    d = home.job_dir(1)
    (d / "report.json").write_text(json.dumps({"ok": False, "attempt": 3}), encoding="utf-8")
    assert client.post("/api/jobs/1/retailor", json={"note": "shorter summary"}).status_code == 200
    assert not (d / "report.json").exists()
    assert json.loads((d / "report.prev.json").read_text(encoding="utf-8"))["attempt"] == 3
    assert _previous_attempt(d / "report.json") == 0


def test_needs_attention_can_be_skipped_or_retailored_but_not_approved(client, home):
    with Store(home.db) as s:
        for n in (2, 3):
            s.add_job(site="naukri", url=f"https://x.com/{n}", company=f"Co{n}", title="ML Engineer", tier="good_fit")
            s.set_status(n, "needs_attention")
    assert client.post("/api/jobs/2/skip", json={"reason": "layout never fit"}).status_code == 200
    assert client.post("/api/jobs/3/retailor", json={"note": "drop the second project"}).status_code == 200
    with Store(home.db) as s:
        assert s.get(2).status == "skipped" and s.get(3).status == "found"
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert 'const actionable = ["ready", "needs_attention"].includes(job.status);' in html
    assert 'const editable = job.status === "ready";' in html
    assert re.search(r'\$\{editable \? `<button class="approve" id="approve">Approve</button>` : ""\}', html)


def test_unknown_job_creates_no_folder(client, home):
    assert client.get("/api/jobs/999/resume.pdf").status_code == 404
    assert client.get("/api/jobs/999").status_code == 404
    assert not (home.out / "0999").exists()


def test_submitted_tab_shows_date_and_expired_tab_exists():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert '["expired","Expired"]' in html
    assert 'tab === "submitted"' in html and "j.updated_at" in html


def test_approve_all_approves_only_listed_ready_jobs(client, home):
    with Store(home.db) as s:
        s.add_job(site="naukri", url="https://x.com/2", company="Beta", title="ML Engineer", tier="good_fit")
        s.set_status(2, "ready")
        s.add_job(site="naukri", url="https://x.com/3", company="Gamma", title="AI Intern", tier="good_fit")
        s.set_status(3, "ready")
        s.add_job(site="naukri", url="https://x.com/4", company="Delta", title="DS", tier="good_fit")
        s.set_status(4, "needs_attention")
    r = client.post("/api/jobs/approve-all", json={"ids": [1, 2, 4, 99]})
    assert r.status_code == 200
    assert r.json() == {"approved": [1, 2], "skipped": [4, 99]}
    with Store(home.db) as s:
        assert [s.get(i).status for i in (1, 2, 3, 4)] == ["approved", "approved", "ready", "needs_attention"]


def test_approve_all_needs_header(bare_client):
    assert bare_client.post("/api/jobs/approve-all", json={"ids": [1]}).status_code == 403
