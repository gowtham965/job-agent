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


def profile_text(profile: Profile) -> str:
    return yaml.safe_dump(profile.model_dump(), allow_unicode=True, width=float("inf"))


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
    for n in sorted(numbers_in(resume.summary) - numbers_in(ptext)):
        v.append(f"summary: number '{n}' does not appear in profile.yaml")
    rtext = resume_text(resume)
    for term in load_tech_terms():
        if contains_term(rtext, term) and not contains_term(ptext, term):
            v.append(f"'{term}' is mentioned but not in profile.yaml")
    return VerifyResult(v)
