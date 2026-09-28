from job_agent.lint import check_active_voice, check_banned_words, check_repeated_openers, lint_resume


def test_banned_words_flagged():
    violations = check_banned_words("Leveraged a robust pipeline.", ["leverage", "robust"])
    assert len(violations) == 2


def test_clean_resume_has_no_lint(resume):
    assert lint_resume(resume) == []


def test_repeated_openers_within_entry(resume_data):
    from job_agent.resume import Resume
    resume_data["projects"][0]["bullets"].append(
        {"text": "Built an eval harness.", "source": "projects[0].bullets[1]"}
    )
    violations = check_repeated_openers(Resume.model_validate(resume_data))
    assert violations == ["projects[0]: bullet opener 'built' used 2 times"]


def test_passive_voice_flagged(resume_data):
    from job_agent.resume import Resume
    resume_data["work"][0]["bullets"][0]["text"] = "Was ranked in the top 5 of 50 trainees."
    violations = check_active_voice(Resume.model_validate(resume_data))
    assert violations == ["work[0].bullets[0]: possible passive voice"]
