import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from job_agent.referrals import ContactIn, Drafts
from job_agent.store import ContactNotFound, InvalidTransition, Store

NOW = datetime(2026, 10, 5, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def store(tmp_path):
    with Store(tmp_path / "jobs.db") as s:
        yield s


def _job(store, n=1, status="ready"):
    job_id, _ = store.add_job(site="linkedin", url=f"https://www.linkedin.com/jobs/view/{n}/",
                              company=f"Co{n}", title="AI Engineer", tier="good_fit")
    if status != "found":
        store.set_status(job_id, "ready")
    if status == "approved":
        store.set_status(job_id, "approved")
    return job_id


def _c(n=1, **kw):
    base = dict(name=f"Person {n}", headline="ML Engineer", profile_url=f"https://www.linkedin.com/in/person-{n}/",
                relation="engineer", why="Works on the GenAI team", connection_note="Hi, could you refer me?",
                message="Thanks for connecting!")
    base.update(kw)
    return ContactIn(**base)


def test_add_get_list(store):
    j = _job(store)
    cid = store.add_contact(j, _c(1), now=NOW)
    c = store.get_contact(cid)
    assert c.status == "suggested" and c.job_id == j and c.sent_at is None and c.followed_up == 0
    assert [x.id for x in store.list_contacts(j)] == [cid]
    assert store.list_contacts(999) == []


def test_only_ready_or_approved_jobs(store):
    found = _job(store, 1, status="found")
    with pytest.raises(ValueError, match="ready or approved"):
        store.add_contact(found, _c(1), now=NOW)
    approved = _job(store, 2, status="approved")
    assert store.add_contact(approved, _c(2), now=NOW)


def test_two_per_job(store):
    j = _job(store)
    store.add_contact(j, _c(1), now=NOW)
    store.add_contact(j, _c(2), now=NOW)
    with pytest.raises(ValueError, match="already has 2"):
        store.add_contact(j, _c(3), now=NOW)


def test_ten_per_day(store):
    for n in range(1, 6):
        j = _job(store, n)
        store.add_contact(j, _c(2 * n), now=NOW)
        store.add_contact(j, _c(2 * n + 1), now=NOW)
    assert store.contact_quota(now=NOW)["left_today"] == 0
    j6 = _job(store, 6)
    with pytest.raises(ValueError, match="daily limit"):
        store.add_contact(j6, _c(99), now=NOW)


def test_quota_resets_at_local_midnight():
    # Build times from the machine's local zone so the test holds in any timezone.
    late = datetime(2026, 10, 1, 23, 30).astimezone()
    next_morning = late + timedelta(hours=1)  # 00:30 local, next day
    import tempfile, pathlib
    with tempfile.TemporaryDirectory() as d, Store(pathlib.Path(d) / "jobs.db") as s:
        for n in range(1, 6):
            j = _job(s, n)
            s.add_contact(j, _c(2 * n), now=late)
            s.add_contact(j, _c(2 * n + 1), now=late)
        assert s.contact_quota(now=late)["left_today"] == 0
        assert s.contact_quota(now=next_morning)["left_today"] == 10


def test_sixty_day_dedupe_across_jobs_and_url_forms(store):
    a, b = _job(store, 1), _job(store, 2)
    store.add_contact(a, _c(1, profile_url="https://www.linkedin.com/in/priya-s/"), now=NOW)
    for variant in ["https://WWW.LinkedIn.com/in/priya-s", "https://www.linkedin.com/in/priya-s/?miniProfileUrn=abc"]:
        with pytest.raises(ValueError, match="already suggested"):
            store.add_contact(b, _c(2, profile_url=variant), now=NOW + timedelta(days=1))
    c = _job(store, 3)
    assert store.add_contact(c, _c(3, profile_url="https://www.linkedin.com/in/priya-s/"), now=NOW + timedelta(days=61))


def test_status_transitions_and_sent_at(store):
    j = _job(store)
    cid = store.add_contact(j, _c(1), now=NOW)
    with pytest.raises(InvalidTransition):
        store.set_contact_status(cid, "referred", now=NOW)
    c = store.set_contact_status(cid, "sent", now=NOW)
    assert c.status == "sent" and c.sent_at == NOW.isoformat(timespec="seconds")
    with pytest.raises(InvalidTransition):
        store.set_contact_status(cid, "skipped", now=NOW)
    assert store.set_contact_status(cid, "replied", now=NOW).sent_at == NOW.isoformat(timespec="seconds")
    assert store.set_contact_status(cid, "referred", now=NOW).status == "referred"


def test_unknown_contact(store):
    with pytest.raises(ContactNotFound):
        store.get_contact(42)
    with pytest.raises(ContactNotFound):
        store.set_contact_status(42, "sent")


def test_drafts_editable_only_while_suggested(store):
    j = _job(store)
    cid = store.add_contact(j, _c(1), now=NOW)
    c = store.update_contact_drafts(cid, Drafts(connection_note="New note", message="New message"), now=NOW)
    assert c.connection_note == "New note" and c.message == "New message"
    store.set_contact_status(cid, "sent", now=NOW)
    with pytest.raises(InvalidTransition, match="frozen"):
        store.update_contact_drafts(cid, Drafts(connection_note="Changed", message="x"), now=NOW)


def test_drafts_email_consistency(store):
    j = _job(store)
    with_email = store.add_contact(j, _c(1, email="p@example.com", email_source="https://p.dev",
                                         email_subject="S", email_body="B"), now=NOW)
    with pytest.raises(ValueError, match="has an email"):
        store.update_contact_drafts(with_email, Drafts(connection_note="n", message="m"), now=NOW)
    without = store.add_contact(j, _c(2), now=NOW)
    with pytest.raises(ValueError, match="no email"):
        store.update_contact_drafts(without, Drafts(connection_note="n", message="m", email_subject="S", email_body="B"), now=NOW)


def test_follow_up_once_and_only_when_sent(store):
    j = _job(store)
    cid = store.add_contact(j, _c(1), now=NOW)
    with pytest.raises(InvalidTransition):
        store.set_follow_up(cid, "Just checking in", now=NOW)
    store.set_contact_status(cid, "sent", now=NOW)
    with pytest.raises(ValueError):
        store.set_follow_up(cid, "   ", now=NOW)
    c = store.set_follow_up(cid, "Just checking in", now=NOW)
    assert c.follow_up == "Just checking in" and c.followed_up == 1
    with pytest.raises(InvalidTransition):
        store.set_follow_up(cid, "Again", now=NOW)


def test_follow_ups_due_excludes_followed_up_and_replied(store):
    j1, j2 = _job(store, 1), _job(store, 2)
    due = store.add_contact(j1, _c(1), now=NOW)
    done = store.add_contact(j1, _c(2), now=NOW)
    replied = store.add_contact(j2, _c(3), now=NOW)
    fresh = store.add_contact(j2, _c(4), now=NOW)
    for cid in (due, done, replied):
        store.set_contact_status(cid, "sent", now=NOW)
    store.set_contact_status(fresh, "sent", now=NOW + timedelta(days=3))
    store.set_follow_up(done, "Following up", now=NOW)
    store.set_contact_status(replied, "replied", now=NOW)
    later = NOW + timedelta(days=5)
    assert [d["id"] for d in store.contact_quota(now=later)["follow_ups_due"]] == [due]


def test_hold_and_override(store):
    j = _job(store)
    cid = store.add_contact(j, _c(1), now=NOW)
    assert store.hold(j, now=NOW).reason == "no_outreach"
    store.set_contact_status(cid, "sent", now=NOW)
    assert store.hold(j, now=NOW + timedelta(days=1)).held is True
    assert store.set_hold_override(j).hold_override == 1
    assert store.hold(j, now=NOW + timedelta(days=1)).reason == "override"


def test_migrates_old_db_without_contacts_or_hold_override(tmp_path):
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, site TEXT NOT NULL, url TEXT NOT NULL,"
        " url_key TEXT NOT NULL UNIQUE, company TEXT NOT NULL, title TEXT NOT NULL, dedupe_key TEXT NOT NULL,"
        " location TEXT, min_years INTEGER, tier TEXT NOT NULL, match_pct REAL, ats_score INTEGER,"
        " status TEXT NOT NULL DEFAULT 'found', reason TEXT, note TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )
    conn.execute(
        "INSERT INTO jobs (site, url, url_key, company, title, dedupe_key, tier, status, created_at, updated_at)"
        " VALUES ('naukri', 'https://n.com/1', 'https://n.com/1', 'A', 'B', 'a b', 'good_fit', 'ready', 'x', 'x')"
    )
    conn.commit()
    conn.close()
    with Store(db) as s:
        assert s.get(1).hold_override == 0
        assert s.add_contact(1, _c(1), now=NOW) == 1


def test_follow_up_stripped_and_capped(store):
    job = _job(store)
    cid = store.add_contact(job, _c(1), now=NOW)
    store.set_contact_status(cid, "sent", now=NOW)
    with pytest.raises(ValueError, match="1000"):
        store.set_follow_up(cid, "x" * 1001)
    assert store.set_follow_up(cid, "  hi  ").follow_up == "hi"


def test_dedupe_uses_canonical_linkedin_key(store):
    a, b = _job(store, 1), _job(store, 2)
    store.add_contact(a, _c(1, profile_url="https://www.linkedin.com/in/p/"), now=NOW)
    with pytest.raises(ValueError, match="already suggested"):
        store.add_contact(b, _c(2, profile_url="https://in.linkedin.com/in/P"), now=NOW + timedelta(days=1))


def test_profile_key_and_backfill(tmp_path):
    from job_agent.store import profile_key

    assert profile_key("https://in.linkedin.com/in/P/?x=1") == "https://www.linkedin.com/in/p"
    assert profile_key("https://notlinkedin.com/A/") == "https://notlinkedin.com/A"
    db = tmp_path / "jobs.db"
    with Store(db) as s:
        job = _job(s)
        s.add_contact(job, _c(1, profile_url="https://in.linkedin.com/in/Q/"), now=NOW)
        s.conn.execute("UPDATE contacts SET profile_key = 'stale'")
        s.conn.commit()
    with Store(db) as s:
        assert s.conn.execute("SELECT profile_key FROM contacts").fetchone()[0] == "https://www.linkedin.com/in/q"


def test_stamp_treats_naive_as_utc():
    from job_agent.store import _stamp

    assert _stamp(datetime(2026, 1, 1, 0, 0))[1] == "2026-01-01T00:00:00+00:00"


def test_update_drafts_whitespace_email_refused(store):
    job = _job(store)
    cid = store.add_contact(job, _c(1, email="a@b.com", email_source="https://b.com/team",
                                    email_subject="s", email_body="b"), now=NOW)
    ws = Drafts.model_construct(connection_note="hi", message="m", email_subject="  ", email_body="  ")
    with pytest.raises(ValueError, match="email_subject and email_body"):
        store.update_contact_drafts(cid, ws)
