from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from job_agent.referrals import (
    CONTACT_TRANSITIONS,
    DEDUPE_DAYS,
    ELIGIBLE_JOB_STATUSES,
    MAX_PER_DAY,
    MAX_PER_JOB,
    ContactIn,
    Drafts,
    HoldState,
    compute_hold,
    follow_up_due,
    is_http_url,
)

SITES = ("linkedin", "naukri", "wellfound", "internshala", "other")
TIERS = ("good_fit", "stretch", "unclear", "too_senior")

TRANSITIONS: dict[str, set[str]] = {
    "found": {"rejected", "ready", "needs_attention", "expired"},
    "needs_attention": {"found", "ready", "rejected", "skipped"},
    "ready": {"approved", "skipped", "found", "expired"},
    "approved": {"filled", "ready", "skipped", "expired"},
    "filled": {"submitted", "approved", "expired"},
    "skipped": {"ready", "expired"},
    "rejected": set(),
    "submitted": set(),
    "expired": set(),
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site TEXT NOT NULL,
    url TEXT NOT NULL,
    url_key TEXT NOT NULL UNIQUE,
    company TEXT NOT NULL,
    title TEXT NOT NULL,
    dedupe_key TEXT NOT NULL,
    location TEXT,
    min_years INTEGER,
    tier TEXT NOT NULL,
    match_pct REAL,
    ats_score INTEGER,
    status TEXT NOT NULL DEFAULT 'found',
    reason TEXT,
    note TEXT,
    hold_override INTEGER NOT NULL DEFAULT 0,
    filled_url TEXT,
    no_referrals_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_dedupe ON jobs(dedupe_key);
CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    name TEXT NOT NULL,
    headline TEXT,
    profile_url TEXT NOT NULL,
    profile_key TEXT NOT NULL,
    relation TEXT NOT NULL,
    why TEXT NOT NULL,
    email TEXT,
    email_source TEXT,
    connection_note TEXT NOT NULL,
    message TEXT NOT NULL,
    email_subject TEXT,
    email_body TEXT,
    follow_up TEXT,
    status TEXT NOT NULL DEFAULT 'suggested',
    followed_up INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    sent_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_contacts_job ON contacts(job_id);
CREATE INDEX IF NOT EXISTS idx_contacts_profile ON contacts(profile_key);
"""

_TIER_RANK = "CASE tier WHEN 'good_fit' THEN 0 WHEN 'stretch' THEN 1 WHEN 'unclear' THEN 2 ELSE 3 END"


class JobNotFound(Exception):
    pass


class ContactNotFound(Exception):
    pass


class InvalidTransition(Exception):
    pass


@dataclass
class Job:
    id: int
    site: str
    url: str
    company: str
    title: str
    location: str | None
    min_years: int | None
    tier: str
    match_pct: float | None
    ats_score: int | None
    status: str
    reason: str | None
    note: str | None
    created_at: str
    updated_at: str
    hold_override: int
    filled_url: str | None = None  # the application page the browser ended on when the job was filled
    no_referrals_at: str | None = None  # when a referral search found nobody to contact for this job


_JOB_COLUMNS = ("id, site, url, company, title, location, min_years, tier, match_pct, ats_score, status, reason, note,"
                " created_at, updated_at, hold_override, filled_url, no_referrals_at")


@dataclass
class Contact:
    id: int
    job_id: int
    name: str
    headline: str | None
    profile_url: str
    relation: str
    why: str
    email: str | None
    email_source: str | None
    connection_note: str
    message: str
    email_subject: str | None
    email_body: str | None
    follow_up: str | None
    status: str
    followed_up: int
    created_at: str
    updated_at: str
    sent_at: str | None


FOLLOW_UP_MAX = 1000
_CONTACT_COLUMNS = ("id, job_id, name, headline, profile_url, relation, why, email, email_source, connection_note, "
                    "message, email_subject, email_body, follow_up, status, followed_up, created_at, updated_at, sent_at")


def _stamp(now: datetime | None) -> tuple[datetime, str]:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:  # naive means UTC, same as referrals._aware
        now = now.replace(tzinfo=timezone.utc)
    return now, now.astimezone(timezone.utc).isoformat(timespec="seconds")


def normalize_url(url: str) -> str:
    parts = urlsplit(url.strip())
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), "", ""))


def profile_key(url: str) -> str:
    """Canonical key for a contact's profile URL: all linkedin.com hosts collapse to www.linkedin.com."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        return "https://www.linkedin.com" + parts.path.lower().rstrip("/")
    return normalize_url(url)


def dedupe_key(company: str, title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", f"{company} {title}".lower()).strip()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, db_path: Path | str):
        self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(_SCHEMA)
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(jobs)")}
        if "ats_score" not in cols:
            with self.conn:
                self.conn.execute("ALTER TABLE jobs ADD COLUMN ats_score INTEGER")
        if "hold_override" not in cols:
            with self.conn:
                self.conn.execute("ALTER TABLE jobs ADD COLUMN hold_override INTEGER NOT NULL DEFAULT 0")
        for col in ("filled_url", "no_referrals_at"):
            if col not in cols:
                with self.conn:
                    self.conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT")
        with self.conn:  # idempotent: keep the dedupe key canonical for rows written by older versions
            for r in self.conn.execute("SELECT id, profile_url, profile_key FROM contacts").fetchall():
                key = profile_key(r["profile_url"])
                if key != r["profile_key"]:
                    self.conn.execute("UPDATE contacts SET profile_key = ? WHERE id = ?", (key, r["id"]))

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self.conn.close()

    def add_job(self, *, site: str, url: str, company: str, title: str, tier: str,
                location: str | None = None, min_years: int | None = None) -> tuple[int, bool]:
        if site not in SITES:
            raise ValueError(f"unknown site '{site}', expected one of {SITES}")
        if tier not in TIERS:
            raise ValueError(f"unknown tier '{tier}', expected one of {TIERS}")
        scheme = urlsplit(url).scheme.lower()
        if scheme not in ("http", "https"):
            raise ValueError(f"url must be http(s): {url!r}")
        url_key = normalize_url(url)
        key = dedupe_key(company, title)
        row = self.conn.execute(
            "SELECT id FROM jobs WHERE url_key = ? OR dedupe_key = ? ORDER BY id LIMIT 1", (url_key, key)
        ).fetchone()
        if row:
            return row["id"], False
        now = _now()
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO jobs (site, url, url_key, company, title, dedupe_key, location, min_years, tier, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (site, url.strip(), url_key, company, title, key, location, min_years, tier, now, now),
            )
        return cur.lastrowid, True

    def get(self, job_id: int) -> Job:
        row = self.conn.execute(f"SELECT {_JOB_COLUMNS} FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            raise JobNotFound(job_id)
        return Job(**dict(row))

    def list(self, status: str | None = None) -> list[Job]:
        where, params = ("WHERE status = ?", (status,)) if status else ("", ())
        rows = self.conn.execute(
            f"SELECT {_JOB_COLUMNS} FROM jobs {where} ORDER BY {_TIER_RANK}, COALESCE(ats_score, -1) DESC, COALESCE(match_pct, -1) DESC, id",
            params,
        ).fetchall()
        return [Job(**dict(r)) for r in rows]

    def set_status(self, job_id: int, status: str, *, reason: str | None = None, note: str | None = None,
                   filled_url: str | None = None) -> Job:
        job = self.get(job_id)
        if status not in TRANSITIONS.get(job.status, set()):
            raise InvalidTransition(f"job {job_id}: cannot go from '{job.status}' to '{status}'")
        if filled_url is not None:
            if status != "filled":
                raise ValueError("an application url can only be saved when marking a job filled")
            if not is_http_url(filled_url):
                raise ValueError(f"application url must be http(s): {filled_url!r}")
            filled_url = filled_url.strip()
        with self.conn:
            # filled_url is set on `filled`, kept on `submitted`, and cleared when a filled job goes back to approved
            self.conn.execute(
                "UPDATE jobs SET status = ?, reason = COALESCE(?, reason), note = COALESCE(?, note),"
                " filled_url = CASE WHEN ? = 'filled' THEN ? WHEN ? = 'approved' THEN NULL ELSE filled_url END,"
                " updated_at = ? WHERE id = ?",
                (status, reason, note, status, filled_url, status, _now(), job_id),
            )
        return self.get(job_id)

    def set_no_referrals(self, job_id: int) -> Job:
        """Record that a referral search for this job found nobody to contact."""
        job = self.get(job_id)
        if job.status not in ELIGIBLE_JOB_STATUSES:
            raise ValueError(f"job {job_id} is {job.status}; only ready or approved jobs are searched for referrals")
        open_ = [c for c in self.list_contacts(job_id) if c.status != "skipped"]
        if open_:
            raise ValueError(f"job {job_id} already has {len(open_)} contact(s); it is not a job with no referrals")
        with self.conn:
            self.conn.execute("UPDATE jobs SET no_referrals_at = ?, updated_at = ? WHERE id = ?", (_now(), _now(), job_id))
        return self.get(job_id)

    def set_match(self, job_id: int, pct: float | None) -> None:
        self.get(job_id)
        with self.conn:
            self.conn.execute("UPDATE jobs SET match_pct = ?, updated_at = ? WHERE id = ?", (pct, _now(), job_id))

    def set_ats(self, job_id: int, score: int | None) -> None:
        self.get(job_id)
        with self.conn:
            self.conn.execute("UPDATE jobs SET ats_score = ?, updated_at = ? WHERE id = ?", (score, _now(), job_id))

    def counts(self) -> dict[str, int]:
        rows = self.conn.execute("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status").fetchall()
        return {r["status"]: r["n"] for r in rows}

    # --- referral contacts -------------------------------------------------

    def add_contact(self, job_id: int, contact: ContactIn, *, now: datetime | None = None) -> int:
        now, stamp = _stamp(now)
        job = self.get(job_id)
        if job.status not in ELIGIBLE_JOB_STATUSES:
            raise ValueError(f"job {job_id} is {job.status}; contacts can only be added to ready or approved jobs")
        existing = self.conn.execute("SELECT COUNT(*) FROM contacts WHERE job_id = ?", (job_id,)).fetchone()[0]
        if existing >= MAX_PER_JOB:
            raise ValueError(f"job {job_id} already has {MAX_PER_JOB} contacts")
        if self.contact_quota(now=now)["left_today"] <= 0:
            raise ValueError(f"daily limit reached: {MAX_PER_DAY} new contacts already suggested today")
        key = profile_key(contact.profile_url)
        cutoff = _stamp(now - timedelta(days=DEDUPE_DAYS))[1]
        dup = self.conn.execute(
            "SELECT id, created_at FROM contacts WHERE profile_key = ? AND created_at >= ? ORDER BY id LIMIT 1",
            (key, cutoff),
        ).fetchone()
        if dup:
            raise ValueError(f"{contact.name} was already suggested on {dup['created_at'][:10]} "
                             f"(contact {dup['id']}); not again within {DEDUPE_DAYS} days")
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO contacts (job_id, name, headline, profile_url, profile_key, relation, why, email,"
                " email_source, connection_note, message, email_subject, email_body, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (job_id, contact.name, contact.headline, contact.profile_url, key, contact.relation, contact.why,
                 contact.email, contact.email_source, contact.connection_note, contact.message,
                 contact.email_subject, contact.email_body, stamp, stamp),
            )
        return cur.lastrowid

    def get_contact(self, contact_id: int) -> Contact:
        row = self.conn.execute(f"SELECT {_CONTACT_COLUMNS} FROM contacts WHERE id = ?", (contact_id,)).fetchone()
        if row is None:
            raise ContactNotFound(contact_id)
        return Contact(**dict(row))

    def list_contacts(self, job_id: int | None = None) -> list[Contact]:
        where, params = ("WHERE job_id = ?", (job_id,)) if job_id is not None else ("", ())
        rows = self.conn.execute(f"SELECT {_CONTACT_COLUMNS} FROM contacts {where} ORDER BY job_id, id", params).fetchall()
        return [Contact(**dict(r)) for r in rows]

    def set_contact_status(self, contact_id: int, status: str, *, now: datetime | None = None) -> Contact:
        _, stamp = _stamp(now)
        c = self.get_contact(contact_id)
        if status not in CONTACT_TRANSITIONS.get(c.status, set()):
            raise InvalidTransition(f"contact {contact_id}: cannot go from '{c.status}' to '{status}'")
        with self.conn:
            self.conn.execute(
                "UPDATE contacts SET status = ?, sent_at = CASE WHEN ? = 'sent' THEN ? ELSE sent_at END,"
                " updated_at = ? WHERE id = ?",
                (status, status, stamp, stamp, contact_id),
            )
        return self.get_contact(contact_id)

    def update_contact_drafts(self, contact_id: int, drafts: Drafts, *, now: datetime | None = None) -> Contact:
        _, stamp = _stamp(now)
        c = self.get_contact(contact_id)
        if c.status != "suggested":
            raise InvalidTransition(f"contact {contact_id} is {c.status}; drafts are frozen once sent")
        subject, body = (drafts.email_subject or "").strip(), (drafts.email_body or "").strip()
        if c.email and not (subject and body):
            raise ValueError("this contact has an email; email_subject and email_body are required")
        if not c.email and (drafts.email_subject or drafts.email_body):
            raise ValueError("this contact has no email; leave email_subject and email_body empty")
        with self.conn:
            self.conn.execute(
                "UPDATE contacts SET connection_note = ?, message = ?, email_subject = ?, email_body = ?,"
                " updated_at = ? WHERE id = ?",
                (drafts.connection_note, drafts.message, drafts.email_subject, drafts.email_body, stamp, contact_id),
            )
        return self.get_contact(contact_id)

    def set_follow_up(self, contact_id: int, text: str, *, now: datetime | None = None) -> Contact:
        _, stamp = _stamp(now)
        c = self.get_contact(contact_id)
        if c.status != "sent" or c.followed_up:
            raise InvalidTransition(f"contact {contact_id}: one follow-up can be drafted, only while status is sent")
        text = text.strip()
        if not text:
            raise ValueError("follow_up is empty")
        if len(text) > FOLLOW_UP_MAX:
            raise ValueError(f"follow_up is {len(text)} characters; the limit is {FOLLOW_UP_MAX}")
        with self.conn:
            self.conn.execute("UPDATE contacts SET follow_up = ?, followed_up = 1, updated_at = ? WHERE id = ?",
                              (text, stamp, contact_id))
        return self.get_contact(contact_id)

    def contact_quota(self, *, now: datetime | None = None) -> dict:
        now, _ = _stamp(now)
        today = now.astimezone().date()  # local calendar day
        since = _stamp(now - timedelta(days=2))[1]
        rows = self.conn.execute("SELECT created_at FROM contacts WHERE created_at >= ?", (since,)).fetchall()
        used = sum(1 for r in rows if datetime.fromisoformat(r["created_at"]).astimezone().date() == today)
        due = [
            {"id": c.id, "job_id": c.job_id, "name": c.name, "sent_at": c.sent_at}
            for c in self.list_contacts()
            if follow_up_due(c.status, c.sent_at, bool(c.followed_up), now)
        ]
        return {"used_today": used, "left_today": max(0, MAX_PER_DAY - used), "follow_ups_due": due}

    def hold(self, job_id: int, *, now: datetime | None = None) -> HoldState:
        now, _ = _stamp(now)
        job = self.get(job_id)
        return compute_hold([(c.status, c.sent_at) for c in self.list_contacts(job_id)], bool(job.hold_override), now)

    def set_hold_override(self, job_id: int) -> Job:
        self.get(job_id)
        with self.conn:
            self.conn.execute("UPDATE jobs SET hold_override = 1, updated_at = ? WHERE id = ?", (_now(), job_id))
        return self.get(job_id)
