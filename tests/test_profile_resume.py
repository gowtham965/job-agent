import pytest

from conftest import write_yaml
from job_agent.profile import ProfileValidationError, load_profile
from job_agent.resume import Resume, ResumeValidationError, load_resume, resume_text


def test_load_profile_reads_alt_and_link(tmp_path, profile_data):
    p = load_profile(str(write_yaml(tmp_path / "p.yaml", profile_data)))
    assert p.projects[0].link.url == "https://github.com/example/rag"
    assert p.projects[0].bullets[1].alt == ["Measured retrieval quality with hit@5 and MRR plus LLM-as-judge scoring."]
    assert p.projects[0].bullets[0].alt == []


def test_load_profile_missing_file_raises(tmp_path):
    with pytest.raises(ProfileValidationError):
        load_profile(str(tmp_path / "nope.yaml"))


def test_load_resume_valid(tmp_path, resume_data):
    r = load_resume(str(write_yaml(tmp_path / "r.yaml", resume_data)))
    assert r.section_order == ["summary", "skills", "projects", "experience", "education"]
    assert r.projects[0].bullets[0].source == "projects[0].bullets[0]"


def test_load_resume_rejects_unknown_field(tmp_path, resume_data):
    resume_data["projects"][0]["company"] = "Invented Corp"
    with pytest.raises(ResumeValidationError):
        load_resume(str(write_yaml(tmp_path / "r.yaml", resume_data)))


def test_load_resume_invalid_yaml(tmp_path):
    path = tmp_path / "r.yaml"
    path.write_text("summary: [unclosed", encoding="utf-8")
    with pytest.raises(ResumeValidationError):
        load_resume(str(path))


def test_resume_text_contains_all_parts(resume):
    text = resume_text(resume)
    assert "AI/ML engineer" in text
    assert "LangGraph" in text
    assert "FastAPI" in text
    assert "top 5 of 50" in text
