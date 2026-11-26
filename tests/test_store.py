import pytest

from job_agent.store import InvalidTransition, JobNotFound, Store, dedupe_key, normalize_url


@pytest.fixture
def store(tmp_path):
    with Store(tmp_path / "jobs.db") as s:
        yield s


def _add(store, **kw):
    base = dict(site="linkedin", url="https://www.linkedin.com/jobs/view/111/", company="Acme AI", title="AI Engineer", tier="good_fit")
    base.update(kw)
    return store.add_job(**base)


def test_add_and_get(store):
    job_id, created = _add(store, location="Bengaluru", min_years=0)
    assert created is True
    job = store.get(job_id)
    assert job.status == "found"
    assert job.company == "Acme AI"
    assert job.min_years == 0


def test_url_tracking_params_dedupe(store):
    first, _ = _add(store, url="https://www.linkedin.com/jobs/view/111/?refId=abc&trackingId=xyz")
    second, created = _add(store, url="https://WWW.linkedin.com/jobs/view/111", company="Other", title="Other")
    assert created is False
    assert second == first


def test_company_title_dedupe_across_sites(store):
    first, _ = _add(store)
    second, created = _add(store, site="naukri", url="https://www.naukri.com/job-listings-ai-engineer-acme-222", company="ACME AI", title="AI Engineer.")
    assert created is False
    assert second == first


def test_different_job_not_deduped(store):
    _add(store)
    _, created = _add(store, url="https://www.linkedin.com/jobs/view/333/", title="ML Engineer")
    assert created is True


def test_normalizers():
    assert normalize_url("https://X.com/a/b/?q=1#frag") == "https://x.com/a/b"
    assert dedupe_key("Acme, AI", "AI Engineer - GenAI") == "acme ai ai engineer genai"


def test_valid_transition_chain(store):
    job_id, _ = _add(store)
    for status in ["ready", "approved", "filled", "submitted"]:
        store.set_status(job_id, status)
    assert store.get(job_id).status == "submitted"


def test_skipped_job_can_expire(store):
    job_id, _ = _add(store)
    for status in ["ready", "skipped", "expired"]:
        store.set_status(job_id, status)
    assert store.get(job_id).status == "expired"


def test_invalid_transition_raises(store):
    job_id, _ = _add(store)
    with pytest.raises(InvalidTransition):
        store.set_status(job_id, "submitted")


def test_reject_stores_reason_and_retailor_stores_note(store):
    a, _ = _add(store)
    store.set_status(a, "rejected", reason="needs 4+ years")
    assert store.get(a).reason == "needs 4+ years"
    b, _ = _add(store, url="https://www.linkedin.com/jobs/view/444/", title="GenAI Engineer")
    store.set_status(b, "ready")
    store.set_status(b, "found", note="emphasise LangGraph")
    assert store.get(b).note == "emphasise LangGraph"


def test_list_orders_by_tier_then_match(store):
    a, _ = _add(store, url="https://x.com/1", title="A", tier="stretch")
    b, _ = _add(store, url="https://x.com/2", title="B", tier="good_fit")
    c, _ = _add(store, url="https://x.com/3", title="C", tier="good_fit")
    store.set_match(b, 40.0)
    store.set_match(c, 80.0)
    assert [j.id for j in store.list("found")] == [c, b, a]


def test_counts(store):
    a, _ = _add(store)
    _add(store, url="https://x.com/2", title="B")
    store.set_status(a, "ready")
    assert store.counts() == {"found": 1, "ready": 1}


def test_get_missing_raises(store):
    with pytest.raises(JobNotFound):
        store.get(999)


def test_rejects_unknown_site_and_tier(store):
    with pytest.raises(ValueError):
        _add(store, site="monster")
    with pytest.raises(ValueError):
        _add(store, url="https://x.com/9", tier="senior")


def test_rejects_non_http_urls(store):
    with pytest.raises(ValueError, match="url must be http"):
        _add(store, url="javascript:alert(1)")
    with pytest.raises(ValueError, match="url must be http"):
        _add(store, url="data:text/html,<h1>xss</h1>")
    with pytest.raises(ValueError, match="url must be http"):
        _add(store, url="file:///etc/passwd")
    # http and https should still work
    http_id, created = _add(store, url="http://example.com/job/123")
    assert created is True
    https_id, created = _add(store, url="https://example.com/job/456", title="Other Job")
    assert created is True


def test_set_ats_orders_within_tier(store):
    a, _ = _add(store, url="https://x.com/1", title="A")
    b, _ = _add(store, url="https://x.com/2", title="B")
    store.set_ats(a, 60)
    store.set_ats(b, 85)
    assert [j.id for j in store.list("found")] == [b, a]
    assert store.get(b).ats_score == 85


def test_migrates_old_db_without_ats_column(tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, site TEXT NOT NULL, url TEXT NOT NULL,"
        " url_key TEXT NOT NULL UNIQUE, company TEXT NOT NULL, title TEXT NOT NULL, dedupe_key TEXT NOT NULL,"
        " location TEXT, min_years INTEGER, tier TEXT NOT NULL, match_pct REAL, status TEXT NOT NULL DEFAULT 'found',"
        " reason TEXT, note TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )
    conn.commit()
    conn.close()
    with Store(db) as s:
        job_id, _ = s.add_job(site="naukri", url="https://n.com/1", company="A", title="B", tier="good_fit")
        assert s.get(job_id).ats_score is None
