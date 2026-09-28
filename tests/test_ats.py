from pathlib import Path

import pytest

from job_agent.ats import find_parse_issues, metric_bullets_pct, score_ats, title_matches, title_words
from job_agent.render import render_resume

PDF_TEXT = (
    "Test Person\nBengaluru, India | 9999999999 | test@example.com\nGitHub\n"
    "SUMMARY\nAI/ML engineer who builds RAG systems in Python.\n"
    "SKILLS\nAI/ML: LangGraph, PyTorch\n"
    "PROJECTS\n...\nEXPERIENCE\n...\nEDUCATION\nB.Tech"
)


def test_title_words_strip_seniority_and_suffix():
    assert title_words("Sr. ML Engineer - GenAI (Remote)") == ["ML", "Engineer"]
    assert title_words("AI/ML Intern") == ["AI/ML"]


def test_title_matches(resume):
    assert title_matches("AI Engineer", resume.summary)
    assert not title_matches("Data Scientist", resume.summary)


def test_parse_issues_clean(profile, resume):
    assert find_parse_issues(PDF_TEXT, profile, resume) == []


def test_parse_issues_missing_email_and_heading(profile, resume):
    text = PDF_TEXT.replace("test@example.com", "").replace("SKILLS\n", "")
    assert find_parse_issues(text, profile, resume) == [
        "email not found in PDF text",
        "heading 'Skills' not found on its own line in PDF text",
    ]


def test_parse_issues_out_of_order(profile, resume):
    text = PDF_TEXT.replace("PROJECTS\n...\nEXPERIENCE", "EXPERIENCE\n...\nPROJECTS")
    assert find_parse_issues(text, profile, resume) == ["section headings are out of order in PDF text"]


def test_metric_bullets_pct(resume, resume_data):
    from job_agent.resume import Resume
    assert metric_bullets_pct(resume) == 100.0
    resume_data["work"][0]["bullets"][0]["text"] = "Ranked highly among trainees."
    assert metric_bullets_pct(Resume.model_validate(resume_data)) == 50.0


def test_score_ats_composition(monkeypatch, profile, resume):
    monkeypatch.setattr("job_agent.ats.pdf_text", lambda _: PDF_TEXT)
    jd = "AI Engineer. Python, LangGraph, Docker, Kubernetes."
    report = score_ats(profile, resume, "AI Engineer", jd, Path("unused.pdf"), ["Python", "LangGraph", "Kubernetes", "FastAPI"])
    assert report.matched == ["Python", "LangGraph"]
    assert report.missing == ["Kubernetes"]
    assert report.addable == []  # Kubernetes is not in the profile
    assert report.keyword_pct == 66.7
    assert report.title_match is True
    assert report.parse_issues == []
    # 0.60 * 0.667 + 0.15 (title) + 0.15 (parse) + 0.10 (metrics 100%) = 0.80
    assert report.score == 80
    assert report.below_target is False
    assert report.to_dict()["below_target"] is False


def test_addable_lists_missing_terms_the_profile_has(monkeypatch, profile, resume):
    monkeypatch.setattr("job_agent.ats.pdf_text", lambda _: PDF_TEXT)
    report = score_ats(profile, resume, "AI Engineer", "FastAPI and Kubernetes", Path("x.pdf"), ["FastAPI", "Kubernetes"])
    assert report.missing == ["FastAPI", "Kubernetes"]
    assert report.addable == ["FastAPI"]
    assert report.score == 40
    assert report.below_target is True


def test_multiword_term_split_across_pdf_lines_still_matches(monkeypatch, profile, resume):
    monkeypatch.setattr("job_agent.ats.pdf_text", lambda _: PDF_TEXT + "\nset up GitHub\nActions pipelines")
    report = score_ats(profile, resume, "AI Engineer", "GitHub Actions", Path("x.pdf"), ["GitHub Actions"])
    assert report.matched == ["GitHub Actions"]


def test_jd_without_recognized_terms_scores_zero_keywords(monkeypatch, profile, resume):
    monkeypatch.setattr("job_agent.ats.pdf_text", lambda _: PDF_TEXT)
    report = score_ats(profile, resume, "AI Engineer", "", Path("x.pdf"), ["Python"])
    assert report.keyword_pct is None
    # 0.15 (title) + 0.15 (parse) + 0.10 (metrics 100%) = 0.40
    assert report.score == 40
    assert report.below_target is True


@pytest.mark.browser
def test_real_rendered_pdf_parses_cleanly(tmp_path, profile, resume):
    render_resume(profile, resume, tmp_path)
    report = score_ats(profile, resume, "AI Engineer", "Python and LangGraph", tmp_path / "resume.pdf", ["Python", "LangGraph"])
    assert report.parse_issues == []
    assert report.matched == ["Python", "LangGraph"]
