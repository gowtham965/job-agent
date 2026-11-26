import json

import pytest

from conftest import write_yaml
from job_agent.cli import main
from job_agent.pipeline import ready_problems, run_render
from job_agent.store import Store


def _run(capsys, home, *args):
    code = main(["--home", str(home.root), *args])
    return code, json.loads(capsys.readouterr().out)


def _add_job(capsys, home, tmp_path, url="https://www.linkedin.com/jobs/view/1/"):
    jd = tmp_path / "jd.txt"
    jd.write_text("AI Engineer. Python, LangGraph, RAG, Kubernetes. 0-1 years.", encoding="utf-8")
    return _run(capsys, home, "add-job", "--site", "linkedin", "--url", url, "--company", "Acme",
                "--title", "AI Engineer", "--jd-file", str(jd), "--min-years", "0", "--tier", "good_fit")


def test_add_job_writes_jd_and_dedupes(capsys, home, tmp_path):
    code, out = _add_job(capsys, home, tmp_path)
    assert code == 0 and out == {"id": 1, "created": True}
    assert "LangGraph" in (home.job_dir(1) / "jd.md").read_text()
    _, again = _add_job(capsys, home, tmp_path, url="https://www.linkedin.com/jobs/view/1/?refId=zz")
    assert again == {"id": 1, "created": False}


def test_render_missing_resume_reports_error_not_traceback(capsys, home, tmp_path):
    _add_job(capsys, home, tmp_path)
    code, report = _run(capsys, home, "render", "1")
    assert code == 0
    assert report["ok"] is False
    assert "Could not read resume" in report["errors"][0]


def test_render_malformed_resume_reports_error(capsys, home, tmp_path):
    _add_job(capsys, home, tmp_path)
    (home.job_dir(1) / "resume.yaml").write_text("summary: [unclosed", encoding="utf-8")
    _, report = _run(capsys, home, "render", "1")
    assert report["ok"] is False and "Invalid YAML" in report["errors"][0]


def test_render_stops_on_verify_failure_without_pdf(capsys, home, tmp_path, resume_data):
    _add_job(capsys, home, tmp_path)
    resume_data["skills"][0]["items"].append("Kubernetes")
    write_yaml(home.job_dir(1) / "resume.yaml", resume_data)
    _, report = _run(capsys, home, "render", "1")
    assert report["ok"] is False
    assert any("Kubernetes" in v for v in report["verify"])
    assert not any("job description" in v for v in report["verify"])  # JD names it too; not reported twice
    assert report["layout"] is None
    assert report["ats"] is None
    assert not (home.job_dir(1) / "resume.pdf").exists()


@pytest.mark.browser
def test_render_full_pipeline_counts_attempts(capsys, home, tmp_path, resume_data):
    _add_job(capsys, home, tmp_path)
    write_yaml(home.job_dir(1) / "resume.yaml", resume_data)
    _, first = _run(capsys, home, "render", "1")
    _, second = _run(capsys, home, "render", "1")
    assert first["attempt"] == 1 and second["attempt"] == 2
    assert first["verify"] == []
    assert first["layout"]["pages"] == 1
    assert "LangGraph" in first["matched"] and "Kubernetes" in first["missing"]
    assert first["ats"]["parse_issues"] == []
    assert first["ats"]["title_match"] is True  # job title "AI Engineer" vs summary "AI/ML engineer ..."
    assert 0 < first["ats"]["score"] <= 100
    # the review reads the real PDF: contact details, education and both links are all there
    assert [f for f in first["review"] if f["pass"] == "details"] == []
    with Store(home.db) as s:
        assert s.get(1).match_pct == first["match_pct"]
        assert s.get(1).ats_score == first["ats"]["score"]


def test_mark_ready_refused_without_ok_report_and_answers(capsys, home, tmp_path):
    _add_job(capsys, home, tmp_path)
    code, out = _run(capsys, home, "mark", "1", "ready")
    assert code == 1
    assert any("report" in e for e in out["errors"])


def test_ready_problems_clear_when_report_ok_and_answers_valid(home, tmp_path):
    with Store(home.db) as s:
        s.add_job(site="naukri", url="https://naukri.com/1", company="A", title="B", tier="good_fit")
    d = home.job_dir(1)
    (d / "report.json").write_text(json.dumps({"ok": True}), encoding="utf-8")
    (d / "answers.json").write_text(json.dumps({"answers": []}), encoding="utf-8")
    assert ready_problems(home, 1) == []


def test_set_answers_validates_against_bank(capsys, home, tmp_path):
    _add_job(capsys, home, tmp_path)
    write_yaml(home.answers, {"notice_period": "Immediate"})
    f = tmp_path / "a.json"
    f.write_text(json.dumps({"answers": [
        {"question": "Notice?", "answer": "30 days", "source": "bank", "bank_key": "notice_period"}
    ]}), encoding="utf-8")
    code, out = _run(capsys, home, "set-answers", "1", "--file", str(f))
    assert code == 1 and out["ok"] is False
    assert not (home.job_dir(1) / "answers.json").exists()


def test_invalid_transition_and_missing_job(capsys, home, tmp_path):
    _add_job(capsys, home, tmp_path)
    code, out = _run(capsys, home, "mark", "1", "submitted")
    assert code == 1 and "cannot go from" in out["errors"][0]
    code, out = _run(capsys, home, "reject", "99", "--reason", "x")
    assert code == 2


def test_status_and_list(capsys, home, tmp_path):
    _add_job(capsys, home, tmp_path)
    _, counts = _run(capsys, home, "status")
    assert counts["counts"] == {"found": 1}
    _, jobs = _run(capsys, home, "list", "--status", "found")
    assert jobs[0]["company"] == "Acme"


def test_add_job_with_missing_jd_file_prints_json(capsys, home, tmp_path):
    code, out = _run(capsys, home, "add-job", "--site", "linkedin", "--url", "https://example.com/1",
                     "--company", "Test", "--title", "Role", "--jd-file", str(tmp_path / "nonexistent.txt"),
                     "--min-years", "0", "--tier", "good_fit")
    assert code == 1
    assert out["ok"] is False
    assert len(out["errors"]) > 0


def test_set_answers_with_missing_file_prints_json(capsys, home, tmp_path):
    _add_job(capsys, home, tmp_path)
    code, out = _run(capsys, home, "set-answers", "1", "--file", str(tmp_path / "nonexistent.json"))
    assert code == 1
    assert out["ok"] is False
    assert len(out["errors"]) > 0


def test_render_blocks_jd_sourced_invented_term(capsys, home, tmp_path, resume_data):
    jd = tmp_path / "jd2.txt"
    jd.write_text("ML Engineer. Build ranking models with XGBoost for Zomato scale traffic.", encoding="utf-8")
    _run(capsys, home, "add-job", "--site", "linkedin", "--url", "https://www.linkedin.com/jobs/view/2/",
         "--company", "Zomato", "--title", "ML Engineer", "--jd-file", str(jd), "--tier", "unclear")
    resume_data["summary"] = "AI/ML engineer who builds RAG systems in Python for Zomato scale traffic."
    write_yaml(home.job_dir(1) / "resume.yaml", resume_data)
    _, report = _run(capsys, home, "render", "1")
    assert report["ok"] is False
    assert any("'Zomato' comes from the job description" in v for v in report["verify"])
    assert report["layout"] is None
    assert not (home.job_dir(1) / "resume.pdf").exists()


def _force_status(home, job_id, *path):
    with Store(home.db) as s:
        for status in path:
            s.set_status(job_id, status)


def test_render_refused_on_approved_job(capsys, home, tmp_path, resume_data):
    _add_job(capsys, home, tmp_path)
    write_yaml(home.job_dir(1) / "resume.yaml", resume_data)
    _force_status(home, 1, "ready", "approved")
    code, out = _run(capsys, home, "render", "1")
    assert code == 1 and out == {"ok": False, "errors": ["job 1 is approved; artifacts are frozen"]}
    assert not (home.job_dir(1) / "report.json").exists()


def test_set_answers_refused_on_submitted_job(capsys, home, tmp_path):
    _add_job(capsys, home, tmp_path)
    _force_status(home, 1, "ready", "approved", "filled", "submitted")
    f = tmp_path / "a.json"
    f.write_text(json.dumps({"answers": []}), encoding="utf-8")
    code, out = _run(capsys, home, "set-answers", "1", "--file", str(f))
    assert code == 1 and out == {"ok": False, "errors": ["job 1 is submitted; artifacts are frozen"]}
    assert not (home.job_dir(1) / "answers.json").exists()


def test_mark_approved_only_from_filled(capsys, home, tmp_path):
    _add_job(capsys, home, tmp_path)
    _force_status(home, 1, "ready")
    code, out = _run(capsys, home, "mark", "1", "approved")
    assert code == 1 and out["ok"] is False
    with Store(home.db) as s:
        assert s.get(1).status == "ready"
    _force_status(home, 1, "approved", "filled")
    code, out = _run(capsys, home, "mark", "1", "approved")
    assert code == 0 and out["job"]["status"] == "approved"


def test_render_exception_is_reported_not_raised(capsys, home, tmp_path, resume_data, monkeypatch):
    import job_agent.pipeline as pipeline

    def boom(*a, **k):
        raise RuntimeError("chromium missing")

    monkeypatch.setattr(pipeline, "render_resume", boom)
    _add_job(capsys, home, tmp_path)
    write_yaml(home.job_dir(1) / "resume.yaml", resume_data)
    with Store(home.db) as s:
        report = run_render(home, s, 1)
    assert report["ok"] is False
    assert report["errors"] == ["render failed: RuntimeError: chromium missing"]
    assert json.loads((home.job_dir(1) / "report.json").read_text())["errors"] == report["errors"]


def test_ready_problems_treats_corrupt_report_as_not_ok(home):
    with Store(home.db) as s:
        s.add_job(site="naukri", url="https://naukri.com/1", company="A", title="B", tier="good_fit")
    d = home.job_dir(1)
    (d / "report.json").write_text("{not json", encoding="utf-8")
    (d / "answers.json").write_text(json.dumps({"answers": []}), encoding="utf-8")
    assert any("report" in p for p in ready_problems(home, 1))


def _add_tiered(capsys, home, tmp_path, n, tier, ats):
    jd = tmp_path / f"jd{n}.txt"
    jd.write_text(f"Role {n}. Python, RAG.", encoding="utf-8")
    _run(capsys, home, "add-job", "--site", "linkedin", "--url", f"https://www.linkedin.com/jobs/view/{n}/",
         "--company", f"Co{n}", "--title", f"AI Engineer {n}", "--jd-file", str(jd), "--tier", tier)
    _force_status(home, n, "ready")
    with Store(home.db) as s:
        s.set_ats(n, ats)


def test_auto_approve_only_good_fit_ready_jobs_above_ats(capsys, home, tmp_path, monkeypatch):
    import job_agent.cli as cli
    monkeypatch.setattr(cli, "ready_problems", lambda paths, job_id: [])
    _add_tiered(capsys, home, tmp_path, 1, "good_fit", 82)
    _add_tiered(capsys, home, tmp_path, 2, "good_fit", 55)    # below threshold
    _add_tiered(capsys, home, tmp_path, 3, "stretch", 95)     # stretch is always the user's call
    _add_tiered(capsys, home, tmp_path, 4, "unclear", 90)
    _add_tiered(capsys, home, tmp_path, 5, "good_fit", None)  # no score yet

    code, out = _run(capsys, home, "auto-approve")
    assert code == 0
    assert [j["id"] for j in out["approved"]] == [1]
    assert {j["id"]: j["why"] for j in out["left_for_you"]} == {
        3: "stretch", 4: "unclear", 2: "ATS 55 < 70", 5: "no ATS score"}
    with Store(home.db) as s:
        assert s.get(1).status == "approved" and s.get(1).reason == "auto-approved (good_fit, ATS 82)"
        assert [s.get(i).status for i in (2, 3, 4, 5)] == ["ready"] * 4

    _, again = _run(capsys, home, "auto-approve", "--min-ats", "50")
    assert [j["id"] for j in again["approved"]] == [2]


def test_auto_approve_skips_job_with_ready_problems(capsys, home, tmp_path, monkeypatch):
    import job_agent.cli as cli
    monkeypatch.setattr(cli, "ready_problems", lambda paths, job_id: ["resume.pdf missing"])
    _add_tiered(capsys, home, tmp_path, 1, "good_fit", 90)
    _, out = _run(capsys, home, "auto-approve")
    assert out["approved"] == []
    assert out["left_for_you"][0]["why"] == "resume.pdf missing"
    with Store(home.db) as s:
        assert s.get(1).status == "ready"
