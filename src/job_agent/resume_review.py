"""Four-pass review of a tailored resume, run after every render. Never edits anything.

Passes, in the order a reader checks them:
  "skills"      - row sizes (the skills audit covers grouping and JD fit)
  "summary"     - summary and project text
  "experience"  - work entries: tense, the current job, order
  "details"     - the rendered PDF: name, contact details, education, job facts and every hyperlink

Each finding is {"pass", "severity", "message"}; severity "fix" is a mistake to correct before the
job is ready, "check" is worth a second look.
"""
import re
from collections import Counter
from pathlib import Path

from pypdf import PdfReader

from job_agent.profile import Profile
from job_agent.resume import Resume

# Openers that put an experience bullet in the present tense; resumes use the past tense throughout.
_PRESENT = re.compile(
    r"^(Design|Build|Own|Develop|Create|Lead|Manage|Work|Handle|Deliver|Translate|Implement|Maintain|Ship|Use|Run)\b")
_MAX_SUMMARY_WORDS = 100


def _index(ref: str, name: str) -> int | None:
    m = re.match(rf"{name}\[(\d+)\]", ref)
    return int(m.group(1)) if m else None


def _norm_url(u: str) -> str:
    return u.strip().rstrip("/").lower()


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def _repeated_phrases(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9']+", text.lower())
    grams = Counter(" ".join(words[i:i + 4]) for i in range(len(words) - 3))
    found = [g for g, n in grams.items() if n > 1]
    if text.lower().count("end to end") > 1:
        found.append("end to end")
    return found


def _text_problems(text: str) -> list[str]:
    out = []
    if re.search(r"  | [,.;:]|,,", text):
        out.append("stray space or doubled punctuation")
    if text and not text.rstrip().endswith((".", ")", "%")):
        out.append("does not end with a full stop")
    m = re.search(r"\b(\w+) \1\b", text, re.I)
    if m:
        out.append(f"repeated word '{m.group(0)}'")
    return out


def _is_fragment(text: str) -> bool:
    # "Built an evaluation harness; 50-question baseline: hit@5 0.72, …" reads as notes, not a sentence
    return bool(re.search(r";[^.;]*:", text))


def _pdf(pdf_path: Path) -> tuple[str, list[str]]:
    reader = PdfReader(str(pdf_path))
    text = " ".join(page.extract_text() or "" for page in reader.pages)
    uris = []
    for page in reader.pages:
        for annot in page.get("/Annots") or []:
            action = annot.get_object().get("/A")
            if action and action.get("/URI"):
                uris.append(str(action["/URI"]))
    return _flat(text), uris


def review_resume(profile: Profile, resume: Resume, pdf_path: Path | None = None) -> list[dict]:
    found: list[dict] = []

    def add(pass_, severity, message):
        found.append({"pass": pass_, "severity": severity, "message": message})

    # ---- pass 1: skills ----
    for g in resume.skills:
        if len(g.items) < 2:
            add("skills", "fix", f"Skills row '{g.category}' has only {len(g.items)} item; merge it into another row.")

    # ---- pass 2: summary and projects ----
    words = len(resume.summary.split())
    if words > _MAX_SUMMARY_WORDS:
        add("summary", "check", f"Summary is {words} words; keep it under {_MAX_SUMMARY_WORDS}.")
    for phrase in _repeated_phrases(resume.summary):
        add("summary", "fix", f"Summary repeats '{phrase}'.")
    for problem in _text_problems(resume.summary):
        add("summary", "fix", f"Summary: {problem}.")
    for p in resume.projects:
        i = _index(p.source, "projects")
        src = profile.projects[i] if i is not None and i < len(profile.projects) else None
        name = src.name if src else p.source
        if src:
            extra = [t for t in p.tech if t not in src.tech]
            if extra:
                add("summary", "fix", f"'{name}' lists tech that project does not use: {', '.join(extra)}.")
        openers = [b.text.split()[0] for b in p.bullets if b.text.split()]
        if len(openers) >= 3 and len(set(openers)) == 1:
            add("summary", "check", f"Every '{name}' bullet starts with '{openers[0]}'; vary the verbs.")
        for b in p.bullets:
            if not b.source.startswith(p.source + "."):
                add("summary", "fix", f"A bullet from {b.source} sits under '{name}'.")
            for problem in _text_problems(b.text):
                add("summary", "fix", f"'{name}' bullet '{b.text[:50]}…': {problem}.")
            if _is_fragment(b.text):
                add("summary", "check", f"'{name}' bullet '{b.text[:50]}…' reads as notes ('…; …:'); "
                                        f"write it as a full sentence.")
    if len({p.source for p in resume.projects}) != len(resume.projects):
        add("summary", "fix", "The same project is listed twice.")

    # ---- pass 3: experience ----
    listed = [w.source for w in resume.work]
    for i, job in enumerate(profile.work_history):
        if job.end_date.strip().lower() == "present":
            ref = f"work_history[{i}]"
            if ref not in listed:
                add("experience", "fix", f"Current job '{job.title}, {job.company}' is missing from Experience.")
            elif listed[0] != ref:
                add("experience", "fix", f"Current job '{job.title}, {job.company}' should be listed first.")
    for w in resume.work:
        i = _index(w.source, "work_history")
        src = profile.work_history[i] if i is not None and i < len(profile.work_history) else None
        company = src.company if src else w.source
        if not w.bullets:
            add("experience", "fix", f"{company} has no bullets.")
        for b in w.bullets:
            if _PRESENT.match(b.text):
                add("experience", "fix", f"{company} bullet is in the present tense: '{b.text[:60]}…'; use the past tense.")
            if not b.source.startswith(w.source + "."):
                add("experience", "fix", f"A bullet from {b.source} sits under {company}.")
            for problem in _text_problems(b.text):
                add("experience", "fix", f"{company} bullet '{b.text[:50]}…': {problem}.")

    # ---- pass 4: details in the rendered PDF ----
    if pdf_path is None or not Path(pdf_path).exists():
        return found
    try:
        text, uris = _pdf(Path(pdf_path))
    except Exception as e:  # noqa: BLE001 - a broken PDF is itself a finding
        add("details", "fix", f"The PDF could not be read: {e}.")
        return found
    c = profile.contact
    for label, value in (("name", c.name), ("email", c.email), ("phone", c.phone), ("location", c.location)):
        if value and _flat(value) not in text:
            add("details", "fix", f"Your {label} '{value}' is not in the PDF.")
    for edu in profile.education:
        for value in (edu.institution, edu.degree):
            if _flat(value) not in text:
                add("details", "fix", f"Education '{value}' is not in the PDF.")
    for w in resume.work:
        i = _index(w.source, "work_history")
        if i is None or i >= len(profile.work_history):
            continue
        job = profile.work_history[i]
        for value in (job.company, job.title, job.start_date, job.end_date):
            if _flat(value) not in text:
                add("details", "fix", f"'{value}' ({job.company}) is not in the PDF.")
    want = {_norm_url(l.url): l.url for l in c.links}
    for p in resume.projects:
        i = _index(p.source, "projects")
        if i is not None and i < len(profile.projects) and profile.projects[i].link:
            want[_norm_url(profile.projects[i].link.url)] = profile.projects[i].link.url
    have = {_norm_url(u) for u in uris}
    for key, url in want.items():
        if key not in have:
            add("details", "fix", f"Link {url} is missing or broken in the PDF.")
    for u in uris:
        if _norm_url(u) not in want:
            add("details", "fix", f"The PDF links to {u}, which is not in profile.yaml.")
    return found
