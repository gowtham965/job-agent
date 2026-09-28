import re
from dataclasses import dataclass, field

import yaml

from job_agent.profile import Bullet, Profile, ProjectEntry, WorkEntry
from job_agent.resume import Resume, resume_text
from job_agent.terms import aliases, contains_term, load_tech_terms

_REF = re.compile(r"^(work_history|projects)\[(\d+)\](?:\.bullets\[(\d+)\])?$")
_NUM = re.compile(r"\d+(?:[.,]\d+)*")


class BadRef(Exception):
    pass


@dataclass
class VerifyResult:
    violations: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.violations


def resolve_ref(profile: Profile, ref: str) -> WorkEntry | ProjectEntry | Bullet:
    m = _REF.match(ref)
    if not m:
        raise BadRef(ref)
    kind, i, j = m.group(1), int(m.group(2)), m.group(3)
    entries = profile.work_history if kind == "work_history" else profile.projects
    if i >= len(entries):
        raise BadRef(ref)
    entry = entries[i]
    if j is None:
        return entry
    if int(j) >= len(entry.bullets):
        raise BadRef(ref)
    return entry.bullets[int(j)]


def numbers_in(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUM.findall(text)}


def profile_text(profile: Profile, *, include_contact: bool = True) -> str:
    data = profile.model_dump()
    if not include_contact:
        data.pop("contact", None)
    return yaml.safe_dump(data, allow_unicode=True, width=float("inf"))


def _alias_set(items: list[str]) -> set[str]:
    return {a.lower() for item in items for a in aliases(item)}


def _check_entries(profile: Profile, kind: str, entries, expected: type, v: list[str]) -> None:
    for idx, entry in enumerate(entries):
        where = f"{kind}[{idx}]"
        try:
            parent = resolve_ref(profile, entry.source)
        except BadRef:
            v.append(f"{where}: unknown source '{entry.source}'")
            continue
        if not isinstance(parent, expected):
            v.append(f"{where}: source '{entry.source}' is not a {kind} entry")
            continue
        if kind == "projects":
            own = _alias_set(parent.tech)
            for t in entry.tech:
                if t.strip().lower() not in own:
                    v.append(f"{where}.tech: '{t}' is not listed for {parent.name} in profile.yaml")
        for b_idx, b in enumerate(entry.bullets):
            bwhere = f"{where}.bullets[{b_idx}]"
            if not b.source.startswith(entry.source + ".bullets["):
                v.append(f"{bwhere}: source '{b.source}' is not under {entry.source}")
                continue
            try:
                src = resolve_ref(profile, b.source)
            except BadRef:
                v.append(f"{bwhere}: unknown source '{b.source}'")
                continue
            allowed = numbers_in(" ".join([src.text, *src.alt]))
            for n in sorted(numbers_in(b.text) - allowed):
                v.append(f"{bwhere}: number '{n}' does not appear in {b.source}")


def verify(profile: Profile, resume: Resume) -> VerifyResult:
    v: list[str] = []
    allowed_skills = _alias_set(
        [i for g in profile.skills for i in g.items] + [t for p in profile.projects for t in p.tech]
    )
    for g in resume.skills:
        for item in g.items:
            if item.strip().lower() not in allowed_skills:
                v.append(f"skills: '{item}' is not in profile.yaml")
    _check_entries(profile, "projects", resume.projects, ProjectEntry, v)
    _check_entries(profile, "work", resume.work, WorkEntry, v)
    ptext = profile_text(profile)
    # phone numbers and the like must not ground a summary metric
    for n in sorted(numbers_in(resume.summary) - numbers_in(profile_text(profile, include_contact=False))):
        v.append(f"summary: number '{n}' does not appear in profile.yaml")
    rtext = resume_text(resume)
    for term in load_tech_terms():
        if contains_term(rtext, term) and not contains_term(ptext, term):
            v.append(f"'{term}' is mentioned but not in profile.yaml")
    return VerifyResult(v)


_MONTHS = ("january february march april may june july august september october november december "
           "jan feb mar apr jun jul aug sep sept oct nov dec")
_JD_STOPWORDS = frozenset((
    "the we you our this that these those it its they their your us i a an and or of for in on at to with by "
    "from as is are be will must should can may have has if not all any who what why how when where "
    "about join apply role job description company team benefits perks location salary "
    "experience requirements responsibilities qualifications skills preferred required nice plus bonus key "
    "strong good excellent knowledge understanding ability familiarity proficiency hands work working "
    "education degree bachelor bachelors master masters full time part intern internship "
    "india bengaluru bangalore remote hybrid onsite "
    "monday tuesday wednesday thursday friday saturday sunday e.g i.e etc " + _MONTHS
).split())
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9+#.\-]*[A-Za-z0-9+#]|[A-Za-z0-9]")
_CAMEL = re.compile(r"[a-z][A-Z]|[A-Z]{2,}[a-z]")
_SENTENCE_BREAK = set(".!?:;*|()[]-\u2022\u00b7\u2013\u2014")


def _is_special(tok: str) -> bool:
    """C++, Node.js, GPT-4, PyTorch, XGBoost, MLOps, CUDA."""
    if not re.search(r"[A-Za-z]", tok):
        return False
    inner = tok[1:-1]
    return (any(c.isdigit() for c in tok) or any(c in "+#." for c in inner) or tok.endswith(("+", "#"))
            or bool(_CAMEL.search(tok)) or (len(tok) >= 2 and tok.isupper()))


def jd_term_candidates(jd_text: str) -> list[str]:
    """Proper nouns and tech-looking tokens from a job description, in order of appearance."""
    out: dict[str, str] = {}

    def add(term: str) -> None:
        if term.lower() not in _JD_STOPWORDS:
            out.setdefault(term.lower(), term)

    toks = []
    for m in _TOKEN.finditer(jd_text):
        tok = m.group(0).rstrip(".")
        before = jd_text[:m.start()].rstrip(" \t")
        initial = not before or before[-1] == "\n" or before[-1] in _SENTENCE_BREAK
        gap = jd_text[toks[-1][2]:m.start()] if toks else "\n"
        toks.append((tok, initial, m.start() + len(tok), gap))
    run: list[tuple[str, bool]] = []

    def flush() -> None:
        words = [t for t, _ in run]
        while words and words[0].lower() in _JD_STOPWORDS:
            words.pop(0)
        while words and (words[-1].lower() in _JD_STOPWORDS):
            words.pop()
        if len(words) >= 2:
            add(" ".join(words))
        for t, initial in run:
            if t[0].isalpha() and not _is_special(t) and not initial:
                add(t)
        run.clear()

    for tok, initial, _, gap in toks:
        capital = tok[0].isupper()
        numeric = tok.isdigit()
        if _is_special(tok):
            add(tok)
        joins = run and gap.strip() == "" and "\n" not in gap
        if (capital or (numeric and run)) and (joins or not run):
            run.append((tok, initial))
        else:
            if run:
                flush()
            if capital:
                run.append((tok, initial))
    if run:
        flush()
    return list(out.values())


def jd_term_violations(profile: Profile, resume: Resume, jd_text: str) -> list[str]:
    """Terms the resume shares with the JD but not with profile.yaml: likely copied from the posting."""
    rtext, ptext = resume_text(resume), profile_text(profile)
    return [
        f"'{term}' comes from the job description but is not in profile.yaml"
        for term in jd_term_candidates(jd_text)
        if contains_term(rtext, term) and not contains_term(ptext, term)
    ]
