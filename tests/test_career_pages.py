import json
from datetime import datetime, timedelta, timezone

import job_agent.career_pages as cp
from job_agent.career_pages import is_match, load_companies, sweep
from job_agent.cli import main

NOW = datetime(2026, 11, 26, tzinfo=timezone.utc)


def _row(title, location, days_ago, url, jd="Build RAG systems in Python."):
    return {"title": title, "location": location, "url": url, "posted": NOW - timedelta(days=days_ago),
            "jd": lambda: jd}


def test_is_match_keeps_junior_ai_roles_in_india():
    assert is_match("AI Engineer", "Bengaluru, Karnataka, India")
    assert is_match("Machine Learning Intern", "Remote - India")
    assert is_match("Associate Data Scientist", "Hyderabad")
    assert not is_match("Senior ML Engineer", "Bangalore")          # senior
    assert not is_match("Account Executive", "Bangalore, India")    # not an AI/ML role
    assert not is_match("AI Engineer", "San Francisco, CA")         # not in India
    assert not is_match("Email Marketing Manager", "India")         # "ai" inside a word is not AI


def test_sweep_filters_dedupes_and_saves_jds(tmp_path, monkeypatch):
    rows = [
        _row("AI Engineer", "Bengaluru, India", 2, "https://x/1"),
        _row("ML Engineer", "Pune, India", 30, "https://x/2"),           # too old
        _row("GenAI Engineer", "Bangalore", 1, "https://x/known"),       # already in the database
        _row("Staff AI Engineer", "Bangalore", 1, "https://x/3"),        # senior
    ]
    monkeypatch.setitem(cp.FEEDS, "fake", lambda slug: iter(rows))
    monkeypatch.setitem(cp.FEEDS, "broken", lambda slug: (_ for _ in ()).throw(OSError("feed down")))
    out = sweep([{"company": "Acme", "ats": "fake", "slug": "acme"},
                 {"company": "Down", "ats": "broken", "slug": "down"}],
                days=7, known_urls={"https://x/known"}, jd_dir=tmp_path, now=NOW)
    assert out["companies_checked"] == 1
    assert out["failed"] == [{"company": "Down", "error": "OSError: feed down"}]
    assert [m["url"] for m in out["matches"]] == ["https://x/1"]
    m = out["matches"][0]
    assert m["company"] == "Acme" and m["posted"] == "2026-11-24"
    text = open(m["jd_file"], encoding="utf-8").read()
    assert "AI Engineer — Acme" in text and "https://x/1" in text and "Build RAG systems" in text


def test_company_list_is_valid():
    companies = load_companies()
    assert len(companies) >= 40
    assert all(c["ats"] in cp.FEEDS for c in companies)
    assert len({(c["ats"], c["slug"]) for c in companies}) == len(companies)


def test_cli_career_sweep_skips_known_urls(capsys, home, tmp_path, monkeypatch):
    jd = tmp_path / "jd.txt"
    jd.write_text("AI Engineer. Python.", encoding="utf-8")
    assert main(["--home", str(home.root), "add-job", "--site", "other", "--url", "https://x/known",
                 "--company", "Acme", "--title", "AI Engineer", "--jd-file", str(jd), "--tier", "good_fit"]) == 0
    capsys.readouterr()
    recent = datetime.now(timezone.utc) - timedelta(days=1)
    rows = [{"title": "AI Engineer", "location": "Bengaluru", "url": u, "posted": recent, "jd": lambda: "JD"}
            for u in ("https://x/known", "https://x/new")]
    monkeypatch.setitem(cp.FEEDS, "fake", lambda slug: iter(rows))
    monkeypatch.setattr(cp, "load_companies", lambda: [{"company": "Acme", "ats": "fake", "slug": "acme"}])
    assert main(["--home", str(home.root), "career-sweep", "--jd-dir", str(tmp_path / "jds")]) == 0
    out = json.loads(capsys.readouterr().out)
    assert [m["url"] for m in out["matches"]] == ["https://x/new"]
