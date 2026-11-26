"""Auto-fill once a job's referral path ends without a referral, and the saved link to the filled application."""
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from job_agent.cli import main
from job_agent.dashboard.app import STATIC, create_app
from job_agent.referrals import HoldState, auto_fill_reason
from job_agent.store import Store

CONTACT = {
    "name": "Priya S", "headline": "ML Engineer at Acme", "profile_url": "https://www.linkedin.com/in/priya-s/",
    "relation": "alumni", "why": "Presidency '23, GenAI team",
    "connection_note": "Hi Priya, could you refer me for Acme's AI Engineer role?", "message": "Thanks for connecting!",
}
APP_URL = "https://boards.greenhouse.io/acme/jobs/123/apply"


def _run(capsys, home, *args):
    code = main(["--home", str(home.root), *args])
    return code, json.loads(capsys.readouterr().out)


def _approved(home, n=1):
    with Store(home.db) as s:
        job_id, _ = s.add_job(site="linkedin", url=f"https://www.linkedin.com/jobs/view/{n}/",
                              company=f"Co{n}", title="AI Engineer", tier="good_fit")
        s.set_status(job_id, "ready")
        s.set_status(job_id, "approved")
    return job_id


def _add_contact(capsys, home, tmp_path, job, slug="priya-s"):
    f = tmp_path / f"{slug}.json"
    f.write_text(json.dumps({**CONTACT, "profile_url": f"https://www.linkedin.com/in/{slug}/"}), encoding="utf-8")
    code, out = _run(capsys, home, "contact-add", str(job), "--file", str(f))
    assert code == 0, out
    return out["contact_id"]


def _entry(capsys, home, job):
    _, out = _run(capsys, home, "next-approved")
    return next(j for j in out["ready_to_fill"] if j["id"] == job)


# --- the decision ---------------------------------------------------------

def _hold(reason, held=False):
    return HoldState(held, None, reason)


@pytest.mark.parametrize("hold, statuses, searched, expected", [
    (_hold("no_outreach"), [], False, None),                       # referrals not searched yet
    (_hold("no_outreach"), [], True, "no_contacts"),               # searched, nobody found
    (_hold("no_outreach"), ["skipped", "skipped"], False, "no_contacts"),  # user skipped every suggestion
    (_hold("no_outreach"), ["suggested"], False, None),            # drafted but unsent: wait for the user
    (_hold("no_outreach"), ["suggested"], True, None),
    (_hold("waiting", held=True), ["sent"], False, None),          # 3-day hold running
    (_hold("expired"), ["sent"], False, "no_referral"),            # hold ended, no referral
    (_hold("expired"), ["sent", "suggested"], False, None),        # ... but a drafted note is still unsent
    (_hold("no_outreach"), ["no_response", "no_response"], False, "no_response"),
    (_hold("referred"), ["referred"], False, None),                # a referral came in: the user's call
    (_hold("override"), ["suggested"], False, "override"),         # the user clicked Apply now
])
def test_auto_fill_reason(hold, statuses, searched, expected):
    assert auto_fill_reason(hold, statuses, searched) == expected


# --- next-approved / referrals-none ---------------------------------------

def test_unsearched_job_is_fillable_by_hand_but_not_auto(capsys, home):
    job = _approved(home)
    e = _entry(capsys, home, job)
    assert e["hold_reason"] == "no_outreach" and e["auto_fill"] is False and e["auto_fill_reason"] is None


def test_referrals_none_makes_job_auto_fillable(capsys, home):
    job = _approved(home)
    code, out = _run(capsys, home, "referrals-none", str(job))
    assert code == 0 and out["job"]["no_referrals_at"]
    e = _entry(capsys, home, job)
    assert e["auto_fill"] is True and e["auto_fill_reason"] == "no_contacts"


def test_referrals_none_refused_when_job_has_contacts(capsys, home, tmp_path):
    job = _approved(home)
    _add_contact(capsys, home, tmp_path, job)
    code, out = _run(capsys, home, "referrals-none", str(job))
    assert code == 1 and "already has 1 contact" in out["errors"][0]


def test_referrals_none_refused_for_closed_job(capsys, home):
    job = _approved(home)
    with Store(home.db) as s:
        s.set_status(job, "skipped")
    code, out = _run(capsys, home, "referrals-none", str(job))
    assert code == 1 and "skipped" in out["errors"][0]


def test_expired_hold_is_auto_fillable(capsys, home, tmp_path):
    job = _approved(home)
    cid = _add_contact(capsys, home, tmp_path, job)
    with Store(home.db) as s:
        s.set_contact_status(cid, "sent", now=datetime.now(timezone.utc) - timedelta(days=4))
    e = _entry(capsys, home, job)
    assert e["hold_reason"] == "expired" and e["auto_fill"] is True and e["auto_fill_reason"] == "no_referral"


def test_unsent_draft_blocks_auto_fill(capsys, home, tmp_path):
    job = _approved(home)
    _add_contact(capsys, home, tmp_path, job)
    e = _entry(capsys, home, job)
    assert e["auto_fill"] is False


def test_held_job_not_in_ready_to_fill(capsys, home, tmp_path):
    job = _approved(home)
    cid = _add_contact(capsys, home, tmp_path, job)
    with Store(home.db) as s:
        s.set_contact_status(cid, "sent")
    _, out = _run(capsys, home, "next-approved")
    assert out["ready_to_fill"] == [] and out["held"][0]["id"] == job


def test_ready_job_never_returned(capsys, home):
    with Store(home.db) as s:
        job, _ = s.add_job(site="other", url="https://x.com/r", company="R", title="AI Engineer", tier="good_fit")
        s.set_status(job, "ready")
    _run(capsys, home, "referrals-none", str(job))
    _, out = _run(capsys, home, "next-approved")
    assert out["ready_to_fill"] == []  # only approved jobs are ever filled


# --- the filled application's link ----------------------------------------

def test_mark_filled_saves_url(capsys, home):
    job = _approved(home)
    code, out = _run(capsys, home, "mark", str(job), "filled", "--url", f"  {APP_URL} ")
    assert code == 0 and out["job"]["status"] == "filled" and out["job"]["filled_url"] == APP_URL
    _run(capsys, home, "mark", str(job), "submitted")
    with Store(home.db) as s:
        assert s.get(job).filled_url == APP_URL  # kept on submit


def test_mark_filled_rejects_non_http_url(capsys, home):
    job = _approved(home)
    code, out = _run(capsys, home, "mark", str(job), "filled", "--url", "javascript:alert(1)")
    assert code == 1 and "http(s)" in out["errors"][0]
    with Store(home.db) as s:
        assert s.get(job).status == "approved"


def test_url_only_with_filled(capsys, home):
    job = _approved(home)
    code, out = _run(capsys, home, "mark", str(job), "skipped", "--url", APP_URL)
    assert code == 1 and "--url" in out["errors"][0]


def test_back_to_approved_clears_url(capsys, home):
    job = _approved(home)
    _run(capsys, home, "mark", str(job), "filled", "--url", APP_URL)
    code, out = _run(capsys, home, "mark", str(job), "approved")
    assert code == 0 and out["job"]["filled_url"] is None


def test_old_database_gets_new_columns(home):
    conn = sqlite3.connect(str(home.db))
    conn.executescript("""CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, site TEXT NOT NULL, url TEXT NOT NULL,
        url_key TEXT NOT NULL UNIQUE, company TEXT NOT NULL, title TEXT NOT NULL, dedupe_key TEXT NOT NULL,
        location TEXT, min_years INTEGER, tier TEXT NOT NULL, match_pct REAL, status TEXT NOT NULL DEFAULT 'found',
        reason TEXT, note TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        INSERT INTO jobs (site, url, url_key, company, title, dedupe_key, tier, created_at, updated_at)
        VALUES ('other', 'https://x.com/o', 'https://x.com/o', 'O', 'T', 'o t', 'good_fit', 'now', 'now');""")
    conn.close()
    with Store(home.db) as s:
        j = s.get(1)
        assert j.filled_url is None and j.no_referrals_at is None


def test_dashboard_returns_filled_url(home):
    job = _approved(home)
    with Store(home.db) as s:
        s.set_status(job, "filled", filled_url=APP_URL)
    c = TestClient(create_app(home, allow_test_host=True), headers={"X-Job-Agent": "1"})
    assert c.get(f"/api/jobs/{job}").json()["job"]["filled_url"] == APP_URL
    assert c.get("/api/jobs?status=filled").json()[0]["filled_url"] == APP_URL


def test_index_links_filled_url_safely():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    uses = list(re.finditer(r"\b\w+\.filled_url\b", html))
    assert len(uses) >= 2  # Filled list and detail view
    for m in uses:
        safe = html[:m.start()].endswith("safeHref(")
        truthy = re.match(r"\s*\?", html[m.end():])
        assert safe or truthy, html[m.start() - 30:m.end() + 10]
    assert html.count("Open filled application") >= 2
