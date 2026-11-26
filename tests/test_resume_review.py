import copy
import json

from conftest import PROFILE, write_yaml
from job_agent.cli import main
from job_agent.profile import Profile
from job_agent.resume import Resume
from job_agent.resume_review import review_resume
from job_agent.store import Store

FREELANCE = {
    "company": "Self-employed", "title": "Freelance AI Engineer", "location": "Bengaluru (remote)",
    "start_date": "July 2026", "end_date": "Present",
    "bullets": [{"text": "Design and build AI chatbots for client businesses using the OpenAI API."}],
}


def _msgs(findings, pass_=None, severity=None):
    return [f["message"] for f in findings
            if (pass_ is None or f["pass"] == pass_) and (severity is None or f["severity"] == severity)]


def test_clean_resume_has_no_fixes(profile, resume):
    assert _msgs(review_resume(profile, resume), severity="fix") == []


def test_one_item_skills_row(profile, resume_data):
    resume_data["skills"].append({"category": "Cloud", "items": ["AWS"]})
    msgs = _msgs(review_resume(profile, Resume.model_validate(resume_data)), "skills")
    assert msgs == ["Skills row 'Cloud' has only 1 item; merge it into another row."]


def _p():
    return copy.deepcopy(PROFILE)


def test_summary_repeats_and_length(profile, resume_data):
    resume_data["summary"] = ("AI/ML engineer who owns tasks end to end and ships RAG systems. "
                              "Takes ownership of tasks end to end. " + "Builds things. " * 50).strip()
    found = review_resume(profile, Resume.model_validate(resume_data))
    assert "Summary repeats 'end to end'." in _msgs(found, "summary", "fix")
    assert any("words; keep it under 100" in m for m in _msgs(found, "summary", "check"))


def test_project_tech_and_text_problems(profile, resume_data):
    p = resume_data["projects"][0]
    p["tech"].append("Kubernetes")
    p["bullets"][0]["text"] = "Built  a RAG system over 8,159 chunks"
    p["bullets"].append({"text": "Built an evaluation harness; 50-question baseline: hit@5 0.72.",
                         "source": "projects[0].bullets[1]"})
    found = review_resume(profile, Resume.model_validate(resume_data))
    fixes = _msgs(found, "summary", "fix")
    assert "'Python Docs RAG' lists tech that project does not use: Kubernetes." in fixes
    assert any("stray space" in m for m in fixes) and any("full stop" in m for m in fixes)
    assert any("reads as notes" in m for m in _msgs(found, "summary", "check"))


def test_current_job_missing_and_present_tense(resume_data):
    data = _p()
    data["work_history"].append(FREELANCE)
    profile = Profile.model_validate(data)
    found = review_resume(profile, Resume.model_validate(resume_data))
    assert _msgs(found, "experience") == [
        "Current job 'Freelance AI Engineer, Self-employed' is missing from Experience."]

    resume_data["work"].append({"source": "work_history[1]", "bullets": [
        {"text": "Design and build AI chatbots for client businesses using the OpenAI API.",
         "source": "work_history[1].bullets[0]"}]})
    msgs = _msgs(review_resume(profile, Resume.model_validate(resume_data)), "experience")
    assert "Current job 'Freelance AI Engineer, Self-employed' should be listed first." in msgs
    assert any("present tense" in m for m in msgs)

    resume_data["work"].reverse()
    resume_data["work"][0]["bullets"][0]["text"] = "Designed and built AI chatbots for client businesses using the OpenAI API."
    assert _msgs(review_resume(profile, Resume.model_validate(resume_data)), "experience") == []


def test_review_cli_lists_findings(capsys, home, tmp_path, resume_data):
    jd = tmp_path / "jd.txt"
    jd.write_text("AI Engineer. Python, RAG.", encoding="utf-8")
    assert main(["--home", str(home.root), "add-job", "--site", "linkedin", "--url", "https://x.com/1",
                 "--company", "Acme", "--title", "AI Engineer", "--jd-file", str(jd), "--tier", "good_fit"]) == 0
    capsys.readouterr()
    resume_data["summary"] = "Owns tasks end to end and ships them end to end."
    write_yaml(home.job_dir(1) / "resume.yaml", resume_data)
    assert main(["--home", str(home.root), "review", "--id", "1"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["summary"]["fix"] >= 1
    assert "Summary repeats 'end to end'." in [f["message"] for f in out["jobs"][0]["findings"]]
    with Store(home.db) as s:
        assert s.get(1).status == "found"  # read-only
