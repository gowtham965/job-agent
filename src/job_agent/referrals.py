from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

RELATIONS = ("hiring_team", "engineer", "alumni", "second_degree", "other")
CONTACT_TRANSITIONS: dict[str, set[str]] = {
    "suggested": {"sent", "skipped"},
    "sent": {"replied", "referred", "no_response"},
    "replied": {"referred", "no_response"},
    "referred": set(),
    "no_response": set(),
    "skipped": set(),
}
CONTACT_STATUSES = tuple(CONTACT_TRANSITIONS)
ELIGIBLE_JOB_STATUSES = ("ready", "approved")
MAX_PER_JOB = 2
MAX_PER_DAY = 10
DEDUPE_DAYS = 60
NOTE_MAX = 300
HOLD_DAYS = 3
FOLLOW_UP_DAYS = 4


def _aware(dt: datetime) -> datetime:
    """Convert naive datetimes to aware (UTC), keep aware datetimes as-is."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def is_http_url(url: str | None) -> bool:
    if not url:
        return False
    parts = urlsplit(url.strip())
    return parts.scheme.lower() in ("http", "https") and bool(parts.netloc)


class Drafts(BaseModel):
    """The parts of a contact the user may edit while it is still `suggested`."""

    model_config = ConfigDict(extra="forbid")

    connection_note: str
    message: str = Field(min_length=1)
    email_subject: str | None = None
    email_body: str | None = None

    @field_validator("connection_note")
    @classmethod
    def _note_length(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("connection_note is empty")
        if len(v) > NOTE_MAX:
            raise ValueError(f"connection_note is {len(v)} characters; LinkedIn allows {NOTE_MAX}")
        return v

    @model_validator(mode="after")
    def _email_pair(self):
        if bool((self.email_subject or "").strip()) != bool((self.email_body or "").strip()):
            raise ValueError("email_subject and email_body must be given together")
        return self


class ContactIn(Drafts):
    name: str = Field(min_length=1)
    headline: str | None = None
    profile_url: str
    relation: Literal["hiring_team", "engineer", "alumni", "second_degree", "other"]
    why: str = Field(min_length=1)
    email: str | None = None
    email_source: str | None = None  # http(s) page where the email is publicly listed

    @field_validator("profile_url")
    @classmethod
    def _profile_http(cls, v: str) -> str:
        if not is_http_url(v):
            raise ValueError(f"profile_url must be http(s): {v!r}")
        return v.strip()

    @field_validator("email", "email_source")
    @classmethod
    def _strip_email_fields(cls, v: str | None) -> str | None:
        return v.strip() if v else None

    @model_validator(mode="after")
    def _email_rules(self):
        if self.email:
            if "@" not in self.email or " " in self.email.strip():
                raise ValueError(f"email looks invalid: {self.email!r}")
            if not is_http_url(self.email_source):
                raise ValueError("email_source (an http(s) URL where the email is publicly listed) is required with email")
            if not ((self.email_subject or "").strip() and (self.email_body or "").strip()):
                raise ValueError("email_subject and email_body are required when email is set")
        elif self.email_source or self.email_subject or self.email_body:
            raise ValueError("email_source, email_subject and email_body need an email")
        return self


@dataclass
class HoldState:
    held: bool
    ends_at: str | None
    reason: str  # referred | override | no_outreach | waiting | expired


def compute_hold(contacts: list[tuple[str, str | None]], override: bool, now: datetime) -> HoldState:
    """contacts: (status, sent_at) pairs for one job."""
    if any(status == "referred" for status, _ in contacts):
        return HoldState(False, None, "referred")
    if override:
        return HoldState(False, None, "override")
    sent_times = [_aware(datetime.fromisoformat(s)) for _, s in contacts if s]
    if not sent_times or not any(status in ("sent", "replied") for status, _ in contacts):
        return HoldState(False, None, "no_outreach")
    ends = min(sent_times) + timedelta(days=HOLD_DAYS)
    ends_at = ends.isoformat(timespec="seconds")
    if _aware(now) < ends:
        return HoldState(True, ends_at, "waiting")
    return HoldState(False, ends_at, "expired")


# Ways a job's referral path can end without a referral; `/job-hunt auto` fills these unattended.
AUTO_FILL_REASONS = ("no_contacts", "no_referral", "no_response", "override")


def auto_fill_reason(hold: HoldState, contact_statuses: list[str], searched_none: bool) -> str | None:
    """Why an approved, un-held job may be filled with nobody watching, or None to leave it for the user.

    no_contacts: the referral search found nobody (or the user skipped every suggestion).
    no_referral: the 3-day hold after a sent note ended with no referral.
    no_response: every note that was sent got marked No response.
    override: the user clicked Apply now.
    Drafted notes the user has not sent yet (status `suggested`) always wait for the user.
    """
    if hold.held or hold.reason == "referred":
        return None
    if hold.reason == "override":
        return "override"
    if "suggested" in contact_statuses:
        return None
    if hold.reason == "expired":
        return "no_referral"
    if "no_response" in contact_statuses:
        return "no_response"
    if searched_none or (contact_statuses and all(s == "skipped" for s in contact_statuses)):
        return "no_contacts"
    return None  # referrals not searched yet


def follow_up_due(status: str, sent_at: str | None, followed_up: bool, now: datetime) -> bool:
    if status != "sent" or followed_up or not sent_at:
        return False
    return _aware(now) >= _aware(datetime.fromisoformat(sent_at)) + timedelta(days=FOLLOW_UP_DAYS)
