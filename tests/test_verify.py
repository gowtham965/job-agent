from job_agent.profile import Profile
from job_agent.resume import Resume
from job_agent.terms import aliases, contains_term
from job_agent.verify import numbers_in, verify


def _verify(profile, resume_data):
    return verify(profile, Resume.model_validate(resume_data))


def test_faithful_resume_passes(profile, resume):
    result = verify(profile, resume)
    assert result.violations == []
    assert result.ok


def test_invented_metric_fails(profile, resume_data):
    resume_data["projects"][0]["bullets"][0]["text"] = "Built a RAG system over 8,500 indexed chunks."
    result = _verify(profile, resume_data)
    assert not result.ok
    assert any("8500" in v for v in result.violations)


def test_number_format_variants_pass(profile, resume_data):
    resume_data["projects"][0]["bullets"][0]["text"] = "Indexed 8159 chunks for BM25 + vector search."
    resume_data["work"][0]["bullets"][0]["text"] = "Placed in the top 5 of 50 trainees."
    assert _verify(profile, resume_data).ok


def test_invented_year_fails(profile, resume_data):
    resume_data["work"][0]["bullets"][0]["text"] = "Ranked top 5 of 50 trainees in 2024."
    assert any("2024" in v for v in _verify(profile, resume_data).violations)


def test_numbers_from_alt_phrasings_allowed(profile, resume_data):
    resume_data["projects"][0]["bullets"].append(
        {"text": "Scored hit@5 0.72 and MRR 0.55 on a 50-question baseline.", "source": "projects[0].bullets[1]"}
    )
    assert _verify(profile, resume_data).ok


def test_invented_skill_fails(profile, resume_data):
    resume_data["skills"][0]["items"].append("Kubernetes")
    violations = _verify(profile, resume_data).violations
    assert any("Kubernetes" in v for v in violations)


def test_skill_alias_and_case_pass(profile, resume_data):
    resume_data["skills"][0]["items"] = ["LLMs", "pytorch", "Large Language Models"]
    assert _verify(profile, resume_data).ok


def test_project_tech_must_belong_to_project(profile, resume_data):
    resume_data["projects"][0]["tech"].append("LangGraph")
    assert any("LangGraph" in v for v in _verify(profile, resume_data).violations)


def test_unknown_tool_in_bullet_fails(profile, resume_data):
    resume_data["projects"][0]["bullets"][0]["text"] = "Deployed the RAG service on AWS with BM25 search."
    assert any("AWS" in v for v in _verify(profile, resume_data).violations)


def test_bad_source_ref_fails(profile, resume_data):
    resume_data["projects"][0]["source"] = "projects[5]"
    assert any("unknown source" in v for v in _verify(profile, resume_data).violations)


def test_bullet_under_wrong_parent_fails(profile, resume_data):
    resume_data["projects"][0]["bullets"][0]["source"] = "work_history[0].bullets[0]"
    assert any("is not under" in v for v in _verify(profile, resume_data).violations)


def test_project_pointing_at_work_entry_fails(profile, resume_data):
    resume_data["projects"][0]["source"] = "work_history[0]"
    for b in resume_data["projects"][0]["bullets"]:
        b["source"] = "work_history[0].bullets[0]"
    assert any("is not a projects entry" in v for v in _verify(profile, resume_data).violations)


def test_summary_number_must_exist_in_profile(profile, resume_data):
    resume_data["summary"] = "AI/ML engineer with 9 months of experience."
    assert _verify(profile, resume_data).ok
    resume_data["summary"] = "AI/ML engineer with 3 years of experience."
    assert any("summary" in v and "'3'" in v for v in _verify(profile, resume_data).violations)


def test_numbers_in_normalizes():
    assert numbers_in("8,159 chunks; MRR 0.55. 4.74/5") == {"8159", "0.55", "4.74", "5"}


def test_contains_term_handles_symbols():
    assert contains_term("Built with C++ and Node.js", "C++")
    assert contains_term("Built with C++ and Node.js", "node.js")
    assert not contains_term("PostgreSQL only", "SQL")
    assert not contains_term("Reacting fast", "React")


def test_aliases_split_parenthetical():
    assert aliases("Large Language Models (LLMs)") == ["Large Language Models (LLMs)", "Large Language Models", "LLMs"]
    assert aliases("Python") == ["Python"]


def test_multiword_tech_term_not_wrapped_in_yaml_dump(profile_data, resume_data):
    """Regression: multi-word tech terms split across YAML lines falsely reject resumes.

    Without width=float("inf"), yaml.safe_dump wraps lines at 80 chars default,
    which can split terms like "GitHub Actions" or "Power BI" across line breaks
    when they appear in long profile text. This breaks regex matching since the
    text becomes "GitHub\n  Actions" instead of "GitHub Actions".
    The fix: pass width=float("inf") to profile_text() to prevent wrapping.
    """
    # Manually add a long tech mention to force YAML wrapping without affecting number validation
    profile_data["projects"][0]["bullets"][0]["text"] = (
        "Built and deployed sophisticated search system with 8,159 chunks, "
        "integrating with Power BI and GitHub Actions for dashboard and CI/CD."
    )

    # Resume mentions both Power BI and GitHub Actions, grounded by profile mention
    resume_data["projects"][0]["bullets"][0]["text"] = (
        "Created retrieval system over 8,159 indexed chunks; "
        "built Power BI dashboard and GitHub Actions for analytics."
    )

    # Should pass: Power BI and GitHub Actions appear in both profile and resume
    profile = Profile.model_validate(profile_data)
    resume = Resume.model_validate(resume_data)
    assert verify(profile, resume).ok
