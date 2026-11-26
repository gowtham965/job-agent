import json

from conftest import write_yaml
from job_agent.cli import main
from job_agent.profile import Profile
from job_agent.resume import Resume
from job_agent.skills_audit import audit_skills
from job_agent.store import Store

PROFILE_SKILLS = [
    {"category": "Programming", "items": ["Python", "Java", "SQL & Database Concepts", "Pandas"]},
    {"category": "AI", "items": ["Large Language Models (LLMs)", "LangGraph", "PyTorch", "Claude API", "Anthropic API",
                                 "Multi-Agent Systems"]},
    {"category": "Backend", "items": ["FastAPI", "Pydantic", "Docker", "MLflow", "AWS"]},
    {"category": "Practices", "items": ["Git/GitHub"]},
]


def _profile(profile_data):
    profile_data["skills"] = PROFILE_SKILLS
    return Profile.model_validate(profile_data)


def _resume(resume_data, skills):
    resume_data["skills"] = skills
    return Resume.model_validate(resume_data)


def _kinds(suggestions):
    return [(s["kind"], s.get("item")) for s in suggestions]


def test_clean_resume_has_no_fixes(profile_data, resume_data):
    profile = _profile(profile_data)
    resume = _resume(resume_data, [
        {"category": "Generative AI & LLMs", "items": ["Large Language Models (LLMs)", "Claude API"]},
        {"category": "Programming & Data", "items": ["Python", "Java"]},
        {"category": "Backend & Deployment", "items": ["FastAPI", "Pydantic", "Docker"]},
    ])
    jd = "We need LLMs, the Claude API, Python and Java."
    out = audit_skills(profile, resume, jd, job_title="AI Engineer")
    assert [s for s in out if s["severity"] == "fix"] == []


def test_item_in_wrong_row_is_moved_to_matching_row(profile_data, resume_data):
    profile = _profile(profile_data)
    resume = _resume(resume_data, [
        {"category": "Programming & Data", "items": ["Python", "Java", "Git/GitHub"]},
        {"category": "Engineering Practices", "items": ["Unit & Integration Testing"]},
    ])
    out = audit_skills(profile, resume, "Python Java GitHub", job_title="Data Analyst")
    wrong = [s for s in out if s["kind"] == "wrong_row"]
    assert len(wrong) == 1 and wrong[0]["item"] == "Git/GitHub"
    assert "Engineering Practices" in wrong[0]["message"]


def test_wrong_row_without_matching_row_suggests_new_row(profile_data, resume_data):
    profile = _profile(profile_data)
    resume = _resume(resume_data, [{"category": "Programming", "items": ["Python", "Java", "PyTorch"]}])
    out = audit_skills(profile, resume, "Python Java PyTorch", job_title="Analyst")
    wrong = [s for s in out if s["kind"] == "wrong_row"]
    assert wrong[0]["item"] == "PyTorch" and "new 'Machine Learning' row" in wrong[0]["message"]


def test_duplicate_label_repeat_and_synonyms(profile_data, resume_data):
    profile = _profile(profile_data)
    resume = _resume(resume_data, [
        {"category": "Generative AI & LLMs", "items": ["Claude API", "Anthropic API", "Large Language Models (LLMs)"]},
        {"category": "AI Agents", "items": ["AI Agents", "LangGraph", "Multi-Agent Systems"]},
        {"category": "Programming & Data", "items": ["Python", "LangGraph"]},
    ])
    out = audit_skills(profile, resume, "Claude LLMs LangGraph agents Python", job_title="Analyst")
    kinds = _kinds(out)
    assert ("duplicate", "LangGraph") in kinds
    assert ("label_repeat", "AI Agents") in kinds
    assert ("synonyms", "Anthropic API") in kinds


def test_missing_jd_skill_from_profile_is_suggested(profile_data, resume_data):
    profile = _profile(profile_data)
    resume = _resume(resume_data, [{"category": "Programming & Data", "items": ["Python"]}])
    out = audit_skills(profile, resume, "Python, MLflow and PyTorch. Also Kubernetes.", job_title="Analyst")
    adds = {s["item"] for s in out if s["kind"] == "missing_from_jd"}
    assert adds == {"MLflow", "PyTorch"}  # Kubernetes is not in the profile, so never suggested


def test_unused_skill_is_flagged_but_python_kept(profile_data, resume_data):
    profile = _profile(profile_data)
    resume = _resume(resume_data, [{"category": "Programming & Data", "items": ["Python", "Java"]}])
    out = audit_skills(profile, resume, "We use Go.", job_title="Analyst")
    assert ("not_in_jd", "Java") in _kinds(out)
    assert ("not_in_jd", "Python") not in _kinds(out)


def test_engineer_role_without_backend_row(profile_data, resume_data):
    profile = _profile(profile_data)
    resume = _resume(resume_data, [{"category": "Programming & Data", "items": ["Python"]}])
    out = audit_skills(profile, resume, "Python", job_title="AI Engineer")
    backend = [s for s in out if s["kind"] == "no_backend_row"]
    assert backend and "FastAPI" in backend[0]["message"] and "Pydantic" in backend[0]["message"]
    # backend core skills are not suggested for removal on engineer roles
    resume = _resume(resume_data, [{"category": "Backend & Deployment", "items": ["FastAPI", "Docker"]}])
    out = audit_skills(profile, resume, "Python", job_title="AI Engineer")
    assert not [s for s in out if s["kind"] in ("no_backend_row", "not_in_jd")]


def test_short_tail_from_render_report(profile_data, resume_data):
    profile = _profile(profile_data)
    resume = _resume(resume_data, [{"category": "Programming & Data", "items": ["Python"]}])
    report = {"layout": {"short_tails": [{"ref": "skills[0]", "lines": 2, "last_line_fill": 0.2}]}}
    out = audit_skills(profile, resume, "Python", job_title="Analyst", report=report)
    assert ("short_line", None) in _kinds(out)


def test_cli_audits_all_resumes(home, profile_data, resume_data, capsys):
    profile_data["skills"] = PROFILE_SKILLS
    write_yaml(home.profile, profile_data)
    with Store(home.db) as s:
        s.add_job(site="linkedin", url="https://x.com/1", company="Acme", title="AI Engineer", tier="good_fit")
        s.add_job(site="linkedin", url="https://x.com/2", company="Beta", title="Analyst", tier="good_fit")
    resume_data["skills"] = [{"category": "Programming & Data", "items": ["Python", "Git/GitHub"]}]
    write_yaml(home.job_dir(1) / "resume.yaml", resume_data)
    (home.job_dir(1) / "jd.md").write_text("Python", encoding="utf-8")
    assert main(["--home", str(home.root), "skills-audit"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert [j["id"] for j in out["jobs"]] == [1]  # job 2 has no resume yet
    assert out["jobs"][0]["company"] == "Acme" and out["jobs"][0]["suggestions"]
    assert out["summary"]["jobs_checked"] == 1


def test_relevance_tolerates_word_forms_and_related_terms(profile_data, resume_data):
    profile = _profile(profile_data)
    resume = _resume(resume_data, [
        {"category": "Generative AI & LLMs", "items": ["Large Language Models (LLMs)", "Claude API"]},
        {"category": "AI Agents", "items": ["Multi-Agent Systems", "LangGraph"]},
        {"category": "Programming & Data", "items": ["SQL & Database Concepts", "Java"]},
        {"category": "Engineering Practices", "items": ["Git/GitHub"]},
    ])
    jd = "Develop LLM-based multi-agent RAG. Use SQL and GitHub. JavaScript a plus."
    dropped = {s["item"] for s in audit_skills(profile, resume, jd, job_title="Analyst") if s["kind"] == "not_in_jd"}
    assert dropped == {"Java"}  # 'JavaScript' must not count as Java


def test_combined_row_label_accepts_both_areas(profile_data, resume_data):
    profile = _profile(profile_data)
    resume = _resume(resume_data, [
        {"category": "Programming & Backend", "items": ["Python", "Java", "FastAPI", "Git/GitHub"]},
    ])
    wrong = [s["item"] for s in audit_skills(profile, resume, "", job_title="Analyst") if s["kind"] == "wrong_row"]
    assert wrong == ["Git/GitHub"]


def test_row_label_abbreviations_and_word_forms(profile_data, resume_data):
    # "ML" in a label means Machine Learning, and "Agentic" names the AI Agents row
    profile = _profile(profile_data)
    resume = _resume(resume_data, [
        {"category": "Artificial Intelligence / ML", "items": ["Machine Learning (ML)", "PyTorch"]},
        {"category": "Agentic AI, RAG & ML Architecture", "items": ["AI Agents", "LangGraph", "Multi-Agent Systems"]},
        {"category": "Programming & Data", "items": ["Python", "Pandas"]},
    ])
    wrong = [s["item"] for s in audit_skills(profile, resume, "", job_title="Analyst") if s["kind"] == "wrong_row"]
    assert wrong == []


def test_row_labels_naming_rag_apis_and_ai_accept_those_skills(profile_data, resume_data):
    profile = _profile(profile_data)
    resume = _resume(resume_data, [
        {"category": "Artificial Intelligence / ML", "items": ["Machine Learning (ML)", "Large Language Models (LLMs)"]},
        {"category": "Agentic AI, RAG & ML Architecture", "items": ["LangGraph", "Claude API", "Multi-Agent Systems"]},
        {"category": "Programming, APIs & Data", "items": ["Python", "Java", "FastAPI"]},
    ])
    wrong = [s["item"] for s in audit_skills(profile, resume, "", job_title="Analyst") if s["kind"] == "wrong_row"]
    assert wrong == []


def test_abbreviation_does_not_accept_unrelated_rows(profile_data, resume_data):
    profile = _profile(profile_data)
    resume = _resume(resume_data, [
        {"category": "Artificial Intelligence / ML", "items": ["Machine Learning (ML)", "PyTorch", "Pandas"]},
        {"category": "Programming & Data", "items": ["Python", "Java"]},
    ])
    wrong = [s["item"] for s in audit_skills(profile, resume, "", job_title="Analyst") if s["kind"] == "wrong_row"]
    assert wrong == ["Pandas"]
