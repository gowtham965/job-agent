from job_agent.profile import Profile
from job_agent.resume import Resume
from job_agent.terms import aliases, contains_term
from job_agent.verify import jd_term_candidates, jd_term_violations, numbers_in, verify, profile_text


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
    """Regression: multi-word tech terms must survive YAML serialization unfolded.

    Without width=float("inf"), yaml.safe_dump folds any plain scalar >80 chars
    across multiple lines, which can split multi-word terms. The term detection
    regex requires the phrase to remain intact on a single line.

    This test verifies:
    1. A long profile bullet with "GitHub Actions" and "Power BI" survives
       unfolded in profile_text() output
    2. The verify() function correctly grounds a resume mention of these terms
    """
    # Build a long bullet with many short words to force YAML folding >80 chars
    long_bullet_text = (
        " ".join(["word"] * 30) +
        " with GitHub Actions and Power BI " +
        " ".join(["word"] * 30)
    )
    profile_data["projects"][0]["bullets"].append({
        "text": long_bullet_text,
        "metrics_present": False
    })

    profile = Profile.model_validate(profile_data)

    # Assertion 1: The exact bullet text must survive unfolded in profile_text
    # (YAML folds any >80-char plain scalar by default; with width=inf, it stays on one line)
    ptext = profile_text(profile)
    assert long_bullet_text in ptext, (
        "Bullet text was folded/wrapped in YAML dump, breaking multi-word term matching. "
        "Verify that profile_text() uses width=float('inf')."
    )

    # Assertion 2: Resume mention of GitHub Actions is grounded and passes verify
    resume_data["projects"][0]["bullets"].append({
        "text": "Deployed using GitHub Actions for CI/CD workflows.",
        "source": "projects[0].bullets[2]"
    })
    resume = Resume.model_validate(resume_data)
    result = verify(profile, resume)
    assert result.ok, f"Verification failed: {result.violations}"


JD = "Experience with XGBoost and CUDA at Google scale. Strong Python skills."


def test_jd_terms_invented_in_resume_are_flagged(profile, resume_data):
    resume_data["summary"] = "AI/ML engineer who builds XGBoost pipelines in Python at Google scale."
    v = jd_term_violations(profile, Resume.model_validate(resume_data), JD)
    assert any("'XGBoost' comes from the job description" in x for x in v)
    assert any("'Google'" in x for x in v)
    assert not any("'CUDA'" in x for x in v)  # in the JD but not on the resume


def test_jd_terms_absent_from_resume_pass(profile, resume):
    assert jd_term_violations(profile, resume, JD) == []


def test_jd_capitalized_term_in_profile_not_flagged(profile, resume_data):
    resume_data["summary"] = "AI/ML engineer who builds RAG systems in Python with LangGraph."
    assert jd_term_violations(profile, Resume.model_validate(resume_data), "Proficiency in Python and LangGraph.") == []


def test_jd_term_candidates_shapes():
    c = jd_term_candidates("Experience with C++, Node.js and GPT-4. We use PyTorch, MLOps and CUDA at Fortune 500 firms. "
                           "The team is in Bengaluru.")
    for t in ("C++", "Node.js", "GPT-4", "PyTorch", "MLOps", "CUDA", "Fortune 500"):
        assert t in c, t
    for t in ("Experience", "We", "The", "Bengaluru"):
        assert t not in c, t


def test_summary_number_ignores_contact(profile_data, resume_data):
    profile_data["contact"]["phone"] = "9199999999"
    resume_data["summary"] = "AI/ML engineer with 91% accuracy on RAG evals."
    assert any("'91'" in x for x in verify(Profile.model_validate(profile_data), Resume.model_validate(resume_data)).violations)
    profile_data["contact"]["phone"] = "+91 99999 99999"
    assert any("'91'" in x for x in verify(Profile.model_validate(profile_data), Resume.model_validate(resume_data)).violations)
