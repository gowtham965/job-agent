import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

SITES = ("linkedin", "naukri", "wellfound", "internshala", "other")
TIERS = ("good_fit", "stretch", "unclear", "too_senior")

TRANSITIONS: dict[str, set[str]] = {
    "found": {"rejected", "ready", "needs_attention", "expired"},
    "needs_attention": {"found", "ready", "rejected", "skipped"},
    "ready": {"approved", "skipped", "found", "expired"},
    "approved": {"filled", "ready", "skipped", "expired"},
    "filled": {"submitted", "approved", "expired"},
    "skipped": {"ready"},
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
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_dedupe ON jobs(dedupe_key);
"""

_TIER_RANK = "CASE tier WHEN 'good_fit' THEN 0 WHEN 'stretch' THEN 1 WHEN 'unclear' THEN 2 ELSE 3 END"


class JobNotFound(Exception):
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


_JOB_COLUMNS = "id, site, url, company, title, location, min_years, tier, match_pct, ats_score, status, reason, note, created_at, updated_at"


def normalize_url(url: str) -> str:
    parts = urlsplit(url.strip())
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), "", ""))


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

    def set_status(self, job_id: int, status: str, *, reason: str | None = None, note: str | None = None) -> Job:
        job = self.get(job_id)
        if status not in TRANSITIONS.get(job.status, set()):
            raise InvalidTransition(f"job {job_id}: cannot go from '{job.status}' to '{status}'")
        with self.conn:
            self.conn.execute(
                "UPDATE jobs SET status = ?, reason = COALESCE(?, reason), note = COALESCE(?, note), updated_at = ? WHERE id = ?",
                (status, reason, note, _now(), job_id),
            )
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
