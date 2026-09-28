from job_agent.keywords import match_detail, match_pct, vocabulary


def test_vocabulary_includes_profile_aliases_without_duplicates(profile):
    vocab = vocabulary(profile)
    assert "LLMs" in vocab
    assert "BM25" in vocab
    assert len([t for t in vocab if t.lower() == "python"]) <= 1


def test_match_detail_with_symbol_terms():
    jd = "We need C++, Node.js and Python. Experience with LLMs is a plus."
    matched, missing = match_detail(jd, "Python, Node.js, LLMs", ["Python", "Node.js", "C++", "LLMs", "Rust"])
    assert matched == ["Python", "Node.js", "LLMs"]
    assert missing == ["C++"]


def test_match_pct():
    assert match_pct(["a", "b", "c"], ["d"]) == 75.0
    assert match_pct([], []) is None
