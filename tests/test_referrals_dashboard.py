import pytest
from fastapi.testclient import TestClient

from job_agent.dashboard.app import STATIC, create_app
from job_agent.referrals import ContactIn
from job_agent.store import Store

CONTACT = dict(name="Priya S", headline="ML Engineer at Acme", profile_url="https://www.linkedin.com/in/priya-s/",
               relation="alumni", why="Presidency '23", connection_note="Hi Priya, could you refer me?",
               message="Thanks for connecting!")


@pytest.fixture
def client(home):
    with Store(home.db) as s:
        s.add_job(site="linkedin", url="https://x.com/1", company="Acme", title="AI Engineer", tier="good_fit")
        s.set_status(1, "ready")
        s.add_contact(1, ContactIn(**CONTACT))
    return TestClient(create_app(home, allow_test_host=True), headers={"X-Job-Agent": "1"})


def test_referrals_listing(client):
    data = client.get("/api/referrals").json()
    job = data["jobs"][0]
    assert job["job"]["id"] == 1 and job["hold"]["reason"] == "no_outreach"
    assert job["contacts"][0]["name"] == "Priya S" and job["contacts"][0]["follow_up_due"] is False
    assert data["follow_ups_due"] == []


def test_edit_drafts_then_frozen_after_sent(client):
    r = client.put("/api/contacts/1/drafts", json={"connection_note": "Edited note", "message": "Edited message"})
    assert r.status_code == 200 and r.json()["connection_note"] == "Edited note"
    assert client.post("/api/contacts/1/status", json={"status": "sent"}).status_code == 200
    r = client.put("/api/contacts/1/drafts", json={"connection_note": "Again", "message": "x"})
    assert r.status_code == 409
    assert client.get("/api/referrals").json()["jobs"][0]["hold"]["held"] is True


def test_long_note_rejected(client):
    r = client.put("/api/contacts/1/drafts", json={"connection_note": "x" * 301, "message": "m"})
    assert r.status_code == 422


def test_invalid_transition_and_unknown_contact(client):
    assert client.post("/api/contacts/1/status", json={"status": "referred"}).status_code == 409
    assert client.post("/api/contacts/9/status", json={"status": "sent"}).status_code == 404
    assert client.put("/api/contacts/9/drafts", json={"connection_note": "n", "message": "m"}).status_code == 404


def test_apply_now_releases_hold(client):
    client.post("/api/contacts/1/status", json={"status": "sent"})
    r = client.post("/api/jobs/1/apply-now")
    assert r.status_code == 200 and r.json()["hold_override"] == 1
    assert client.get("/api/referrals").json()["jobs"][0]["hold"]["reason"] == "override"
    assert client.post("/api/jobs/42/apply-now").status_code == 404


def test_referral_writes_need_header(home, client):
    bare = TestClient(create_app(home, allow_test_host=True))
    assert bare.post("/api/contacts/1/status", json={"status": "sent"}).status_code == 403
    assert bare.post("/api/jobs/1/apply-now").status_code == 403


def test_page_has_referrals_tab_and_escapes():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert '["referrals","Referrals"]' in html
    assert "safeHref(c.profile_url)" in html and "safeHref(c.email_source)" in html
    for field in ("c.name", "c.headline", "c.why", "c.email"):
        assert f"esc({field})" in html


def test_status_handler_saves_drafts_first_and_follow_up_readonly():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    start = html.index('querySelectorAll("[data-status]")')
    handler = html[start:html.index("const an = document.getElementById", start)]
    assert "saveDrafts(id)" in handler
    assert handler.index("saveDrafts(id)") < handler.index("/status")
    assert '|| field === "follow_up" ? "readonly"' in html


def test_follow_up_ready_after_draft(client, home):
    from datetime import datetime, timedelta, timezone

    sent = datetime.now(timezone.utc) - timedelta(days=5)
    with Store(home.db) as s:
        s.set_contact_status(1, "sent", now=sent)
    data = client.get("/api/referrals").json()
    assert [d["id"] for d in data["follow_ups_due"]] == [1] and data["follow_ups_ready"] == []
    with Store(home.db) as s:
        s.set_follow_up(1, "Just following up.")
    data = client.get("/api/referrals").json()
    assert data["follow_ups_due"] == []
    assert data["follow_ups_ready"] == [
        {"id": 1, "job_id": 1, "name": "Priya S", "job_title": "AI Engineer", "follow_up": "Just following up."}]


def test_expired_job_leaves_referrals(client, home):
    from datetime import datetime, timedelta, timezone

    with Store(home.db) as s:
        s.set_contact_status(1, "sent", now=datetime.now(timezone.utc) - timedelta(days=5))
        s.set_status(1, "expired")
    data = client.get("/api/referrals").json()
    assert data["jobs"] == [] and data["follow_ups_due"] == [] and data["follow_ups_ready"] == []
    with Store(home.db) as s:
        s.set_follow_up(1, "Just following up.")
    assert client.get("/api/referrals").json()["follow_ups_ready"] == []


def test_skipped_job_leaves_referrals(client, home):
    from datetime import datetime, timedelta, timezone

    with Store(home.db) as s:
        s.set_contact_status(1, "sent", now=datetime.now(timezone.utc) - timedelta(days=5))
        s.set_follow_up(1, "Just following up.")
        s.set_status(1, "skipped")
    data = client.get("/api/referrals").json()
    assert data == {"jobs": [], "follow_ups_due": [], "follow_ups_ready": []}


def test_applied_job_stays_in_referrals_unheld(client, home):
    with Store(home.db) as s:
        s.set_contact_status(1, "sent")
        s.set_status(1, "approved")
        s.set_status(1, "filled")
    jobs = client.get("/api/referrals").json()["jobs"]
    assert [j["job"]["id"] for j in jobs] == [1]
    assert jobs[0]["hold"] == {"held": False, "ends_at": None, "reason": "applied"}
    with Store(home.db) as s:
        s.set_status(1, "submitted")
    assert client.get("/api/referrals").json()["jobs"][0]["hold"]["reason"] == "applied"


def test_page_labels_applied_hold():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert 'applied: "Applied"' in html
