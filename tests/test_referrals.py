from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from job_agent.referrals import ContactIn, Drafts, compute_hold, follow_up_due, is_http_url

NOW = datetime(2026, 10, 5, 12, 0, tzinfo=timezone.utc)

BASE = dict(
    name="Priya S",
    headline="ML Engineer at Acme",
    profile_url="https://www.linkedin.com/in/priya-s/",
    relation="alumni",
    why="Presidency '23, ML Engineer on the GenAI team",
    connection_note="Hi Priya, fellow Presidency grad here. I applied for Acme's AI Engineer role and built a hybrid-retrieval RAG system. Would you be open to referring me?",
    message="Thanks for connecting, Priya! ...",
)


def _ago(**kw) -> str:
    return (NOW - timedelta(**kw)).isoformat(timespec="seconds")


def test_valid_contact():
    c = ContactIn(**BASE)
    assert c.relation == "alumni" and c.email is None


def test_note_of_exactly_300_chars_including_emoji_ok_301_refused():
    ok = "🙂" + "a" * 299
    assert len(ok) == 300
    ContactIn(**{**BASE, "connection_note": ok})
    with pytest.raises(ValidationError, match="301 characters"):
        ContactIn(**{**BASE, "connection_note": ok + "b"})


def test_empty_note_refused():
    with pytest.raises(ValidationError):
        ContactIn(**{**BASE, "connection_note": "   "})


@pytest.mark.parametrize("url", ["javascript:alert(1)", "linkedin.com/in/x", "ftp://x.com/a", ""])
def test_profile_url_must_be_http(url):
    with pytest.raises(ValidationError):
        ContactIn(**{**BASE, "profile_url": url})


def test_email_requires_public_source_and_drafts():
    with pytest.raises(ValidationError, match="email_source"):
        ContactIn(**{**BASE, "email": "priya@example.com"})
    with pytest.raises(ValidationError, match="email_subject"):
        ContactIn(**{**BASE, "email": "priya@example.com", "email_source": "https://priya.dev"})
    c = ContactIn(**{**BASE, "email": "priya@example.com", "email_source": "https://priya.dev",
                     "email_subject": "Referral for AI Engineer", "email_body": "Hi Priya, ..."})
    assert c.email_source == "https://priya.dev"


def test_email_fields_without_email_refused():
    with pytest.raises(ValidationError):
        ContactIn(**{**BASE, "email_source": "https://priya.dev"})
    with pytest.raises(ValidationError):
        ContactIn(**{**BASE, "email_subject": "Hi", "email_body": "Body"})


def test_bad_relation_and_extra_field_refused():
    with pytest.raises(ValidationError):
        ContactIn(**{**BASE, "relation": "friend"})
    with pytest.raises(ValidationError):
        ContactIn(**{**BASE, "company": "Invented"})


def test_drafts_email_pair():
    Drafts(connection_note="Hi", message="Hello")
    with pytest.raises(ValidationError):
        Drafts(connection_note="Hi", message="Hello", email_subject="Only subject")


def test_is_http_url():
    assert is_http_url("https://x.com/a") and is_http_url("HTTP://x.com")
    assert not is_http_url("javascript:alert(1)") and not is_http_url(None) and not is_http_url("https://")


def test_hold_no_contacts_or_unsent():
    assert compute_hold([], False, NOW).reason == "no_outreach"
    assert compute_hold([("suggested", None)], False, NOW).held is False


def test_hold_waiting_then_expired():
    h = compute_hold([("sent", _ago(days=1)), ("suggested", None)], False, NOW)
    assert h.held is True and h.reason == "waiting"
    assert h.ends_at == (NOW + timedelta(days=2)).isoformat(timespec="seconds")
    h = compute_hold([("sent", _ago(days=3, seconds=1))], False, NOW)
    assert h.held is False and h.reason == "expired"


def test_hold_uses_earliest_send():
    h = compute_hold([("sent", _ago(days=2)), ("replied", _ago(hours=1))], False, NOW)
    assert h.ends_at == (NOW + timedelta(days=1)).isoformat(timespec="seconds")


def test_hold_released_by_referral_or_override():
    assert compute_hold([("sent", _ago(hours=1)), ("referred", _ago(hours=2))], False, NOW).reason == "referred"
    assert compute_hold([("sent", _ago(hours=1))], True, NOW).reason == "override"


def test_hold_released_when_everyone_marked_no_response():
    h = compute_hold([("no_response", _ago(days=1)), ("no_response", _ago(days=1))], False, NOW)
    assert h.held is False and h.reason == "no_outreach"


def test_follow_up_due():
    assert follow_up_due("sent", _ago(days=4), False, NOW) is True
    assert follow_up_due("sent", _ago(days=3, hours=23), False, NOW) is False
    assert follow_up_due("sent", _ago(days=5), True, NOW) is False
    assert follow_up_due("replied", _ago(days=5), False, NOW) is False
    assert follow_up_due("sent", None, False, NOW) is False


def test_hold_naive_datetime_string():
    """Naive ISO strings (no tzinfo) should be treated as UTC and not raise TypeError."""
    h = compute_hold([("sent", "2026-10-05T11:00:00")], False, NOW)
    assert h.held is True and h.reason == "waiting"


def test_follow_up_due_naive_now():
    """Naive now datetime should not raise TypeError when compared with aware sent_at."""
    assert follow_up_due("sent", _ago(days=4), False, NOW.replace(tzinfo=None)) is True


def test_hold_earliest_send_even_if_later_marked_no_response():
    """Hold window runs from earliest sent_at, even if that contact is later marked no_response."""
    h = compute_hold([("no_response", _ago(days=10)), ("sent", _ago(hours=1))], False, NOW)
    assert h.held is False and h.reason == "expired"


def test_email_and_source_stripped():
    """Email and email_source should be stripped of leading/trailing whitespace."""
    c = ContactIn(**{**BASE, "email": " priya@example.com ", "email_source": " https://priya.dev ",
                     "email_subject": "Hi", "email_body": "Body"})
    assert c.email == "priya@example.com"
    assert c.email_source == "https://priya.dev"


def test_whitespace_only_email_pair_refused():
    with pytest.raises(ValidationError):
        ContactIn(**BASE, email="a@b.com", email_source="https://b.com/team", email_subject="  ", email_body="  ")
    with pytest.raises(ValidationError):
        Drafts(connection_note="hi", message="m", email_subject="  ", email_body="x")
