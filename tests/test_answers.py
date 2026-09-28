from job_agent.answers import Answer, AnswerBank, JobAnswers, check_against_bank, load_bank


def test_blank_fields():
    bank = AnswerBank(notice_period="Immediate", total_experience="9 months")
    assert "current_ctc" in bank.blank_fields()
    assert "notice_period" not in bank.blank_fields()


def test_missing_bank_file_is_empty(tmp_path):
    assert load_bank(tmp_path / "answers.yaml").notice_period == ""


def test_bank_answers_must_match_bank_exactly():
    bank = AnswerBank(notice_period="Immediate")
    good = JobAnswers(answers=[Answer(question="Notice period?", answer="Immediate", source="bank", bank_key="notice_period")])
    bad = JobAnswers(answers=[Answer(question="Notice period?", answer="30 days", source="bank", bank_key="notice_period")])
    unknown = JobAnswers(answers=[Answer(question="X?", answer="Y", source="bank", bank_key="shoe_size")])
    blank = JobAnswers(answers=[Answer(question="CTC?", answer="10 LPA", source="bank", bank_key="expected_ctc")])
    assert check_against_bank(good, bank) == []
    assert check_against_bank(bad, bank) == ["'Notice period?': bank answer must be 'Immediate'"]
    assert check_against_bank(unknown, bank) == ["'X?': unknown bank_key 'shoe_size'"]
    assert check_against_bank(blank, bank) == ["'CTC?': answers.yaml has no value for 'expected_ctc'; ask the user"]


def test_drafted_answers_not_checked_against_bank():
    ja = JobAnswers(answers=[Answer(question="Why us?", answer="Because RAG.", source="drafted")])
    assert check_against_bank(ja, AnswerBank()) == []
