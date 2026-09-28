import pytest

from job_agent.render import build_html, render_resume
from job_agent.resume import Resume


def test_html_has_refs_and_profile_fields(profile, resume):
    html = build_html(profile, resume)
    assert 'data-ref="summary"' in html
    assert 'data-ref="skills[0]"' in html
    assert 'data-ref="projects[0].bullets[0]"' in html
    assert 'data-ref="work[0].bullets[0]"' in html
    assert "Graduate Engineer Trainee, Microland Limited" in html
    assert "June 2025 to February 2026" in html
    assert "https://github.com/example/rag" in html


def test_html_escapes_special_characters(profile, resume_data):
    resume_data["summary"] = "Worked on R&D with <5 ms latency targets."
    html = build_html(profile, Resume.model_validate(resume_data))
    assert "R&amp;D with &lt;5 ms" in html


def test_section_order_respected(profile, resume_data):
    resume_data["section_order"] = ["summary", "experience", "projects", "skills", "education"]
    html = build_html(profile, Resume.model_validate(resume_data))
    assert html.index(">Experience<") < html.index(">Projects<") < html.index(">Skills<")


@pytest.mark.browser
def test_render_resume_writes_pdf(tmp_path, profile, resume):
    report = render_resume(profile, resume, tmp_path)
    assert (tmp_path / "resume.pdf").exists()
    assert (tmp_path / "resume.html").exists()
    assert report.pages == 1
    assert 0 < report.fill < 0.95  # the fixture resume is short
