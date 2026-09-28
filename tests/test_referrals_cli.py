import json

from job_agent.cli import main
from job_agent.store import Store

CONTACT = {
    "name": "Priya S", "headline": "ML Engineer at Acme", "profile_url": "https://www.linkedin.com/in/priya-s/",
    "relation": "alumni", "why": "Presidency '23, GenAI team",
    "connection_note": "Hi Priya, could you refer me for Acme's AI Engineer role?", "message": "Thanks for connecting!",
}


def _run(capsys, home, *args):
    code = main(["--home", str(home.root), *args])
    return code, json.loads(capsys.readouterr().out)


def _ready_job(home, n=1, approve=False):
    with Store(home.db) as s:
        job_id, _ = s.add_job(site="linkedin", url=f"https://www.linkedin.com/jobs/view/{n}/",
                              company=f"Co{n}", title="AI Engineer", tier="good_fit")
        s.set_status(job_id, "ready")
        if approve:
            s.set_status(job_id, "approved")
    return job_id


def _contact_file(tmp_path, **kw):
    f = tmp_path / "contact.json"
    f.write_text(json.dumps({**CONTACT, **kw}), encoding="utf-8")
    return str(f)


def test_quota_empty(capsys, home):
    code, out = _run(capsys, home, "contact-quota")
    assert code == 0 and out == {"used_today": 0, "left_today": 10, "follow_ups_due": []}


def test_add_and_list(capsys, home, tmp_path):
    j = _ready_job(home)
    code, out = _run(capsys, home, "contact-add", str(j), "--file", _contact_file(tmp_path))
    assert code == 0 and out == {"ok": True, "contact_id": 1, "left_today": 9}
    code, contacts = _run(capsys, home, "contacts", "--job", str(j))
    assert code == 0 and contacts[0]["name"] == "Priya S" and contacts[0]["status"] == "suggested"


def test_add_refuses_long_note_and_bad_url(capsys, home, tmp_path):
    j = _ready_job(home)
    code, out = _run(capsys, home, "contact-add", str(j), "--file", _contact_file(tmp_path, connection_note="x" * 301))
    assert code == 1 and out["ok"] is False and "301 characters" in out["errors"][0]
    code, out = _run(capsys, home, "contact-add", str(j), "--file", _contact_file(tmp_path, profile_url="javascript:alert(1)"))
    assert code == 1 and out["ok"] is False


def test_add_refuses_found_job_and_missing_file(capsys, home, tmp_path):
    with Store(home.db) as s:
        found, _ = s.add_job(site="naukri", url="https://n.com/1", company="A", title="B", tier="good_fit")
    code, out = _run(capsys, home, "contact-add", str(found), "--file", _contact_file(tmp_path))
    assert code == 1 and "ready or approved" in out["errors"][0]
    code, out = _run(capsys, home, "contact-add", str(found), "--file", str(tmp_path / "nope.json"))
    assert code == 1 and out["ok"] is False


def test_status_flow_and_errors(capsys, home, tmp_path):
    j = _ready_job(home)
    _run(capsys, home, "contact-add", str(j), "--file", _contact_file(tmp_path))
    code, out = _run(capsys, home, "contact-status", "1", "referred")
    assert code == 1 and "cannot go from" in out["errors"][0]
    code, out = _run(capsys, home, "contact-status", "1", "sent")
    assert code == 0 and out["contact"]["status"] == "sent" and out["contact"]["sent_at"]
    code, out = _run(capsys, home, "contact-status", "99", "sent")
    assert code == 2 and out["errors"] == ["contact 99 not found"]


def test_followup(capsys, home, tmp_path):
    j = _ready_job(home)
    _run(capsys, home, "contact-add", str(j), "--file", _contact_file(tmp_path))
    f = tmp_path / "fu.json"
    f.write_text(json.dumps({"follow_up": "Just following up on my note."}), encoding="utf-8")
    code, out = _run(capsys, home, "contact-followup", "1", "--file", str(f))
    assert code == 1  # still suggested
    _run(capsys, home, "contact-status", "1", "sent")
    code, out = _run(capsys, home, "contact-followup", "1", "--file", str(f))
    assert code == 0 and out["contact"]["followed_up"] == 1
    f.write_text("[1, 2]", encoding="utf-8")
    code, out = _run(capsys, home, "contact-followup", "1", "--file", str(f))
    assert code == 1 and out["ok"] is False


def test_next_approved_splits_held_jobs(capsys, home, tmp_path):
    held = _ready_job(home, 1, approve=True)
    free = _ready_job(home, 2, approve=True)
    _run(capsys, home, "contact-add", str(held), "--file", _contact_file(tmp_path))
    _run(capsys, home, "contact-status", "1", "sent")
    code, out = _run(capsys, home, "next-approved")
    assert code == 0
    assert [j["id"] for j in out["ready_to_fill"]] == [free]
    assert out["held"][0]["id"] == held and out["held"][0]["hold_ends_at"]
    with Store(home.db) as s:
        s.set_hold_override(held)
    _, out = _run(capsys, home, "next-approved")
    assert sorted(j["id"] for j in out["ready_to_fill"]) == [held, free] and out["held"] == []


def test_followup_rejects_non_string_and_strips(capsys, home, tmp_path):
    _ready_job(home)
    _run(capsys, home, "contact-add", "1", "--file", _contact_file(tmp_path))
    _run(capsys, home, "contact-status", "1", "sent")
    f = tmp_path / "fu.json"
    for bad in (None, 5):
        f.write_text(json.dumps({"follow_up": bad}), encoding="utf-8")
        code, out = _run(capsys, home, "contact-followup", "1", "--file", str(f))
        assert code == 1 and out["ok"] is False
        with Store(home.db) as s:
            assert s.get_contact(1).followed_up == 0
    f.write_text(json.dumps({"follow_up": "  hi  "}), encoding="utf-8")
    code, out = _run(capsys, home, "contact-followup", "1", "--file", str(f))
    assert code == 0 and out["contact"]["follow_up"] == "hi"


def test_next_approved_reports_expired_hold_reason(capsys, home, tmp_path):
    from datetime import datetime, timedelta, timezone

    job = _ready_job(home, 1, approve=True)
    _run(capsys, home, "contact-add", str(job), "--file", _contact_file(tmp_path))
    with Store(home.db) as s:
        s.set_contact_status(1, "sent", now=datetime.now(timezone.utc) - timedelta(days=4))
    code, out = _run(capsys, home, "next-approved")
    assert code == 0 and out["held"] == []
    assert out["ready_to_fill"][0]["id"] == job and out["ready_to_fill"][0]["hold_reason"] == "expired"
