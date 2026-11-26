"""Check a tailored resume's skills section and suggest changes. Never edits anything.

Each suggestion is {"severity", "kind", "row", "item", "message"}:
  severity "fix"      - a grouping or layout mistake (wrong row, duplicate, synonym pair, short line)
           "add"      - a JD skill from profile.yaml that the skills section is missing
           "consider" - a listed skill the JD never mentions
           "info"     - the item is not in skill_groups.yaml yet, so its row cannot be checked
"""
import re
from functools import lru_cache
from pathlib import Path

import yaml

from job_agent.profile import Profile
from job_agent.resume import Resume
from job_agent.terms import aliases, contains_term

SKILL_GROUPS_PATH = Path(__file__).parent / "data" / "skill_groups.yaml"
BACKEND = "Backend & Deployment"


@lru_cache
def load_rules(path: Path = SKILL_GROUPS_PATH) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    groups: dict[str, list[str]] = {}  # item (lower) -> rows it fits, preferred first
    for row, items in data["groups"].items():
        for item in items:
            groups.setdefault(item.lower(), []).append(row)
    return {
        "order": list(data["groups"]),
        "groups": groups,
        "synonyms": [[s.lower() for s in pair] for pair in data.get("synonyms", [])],
        "always_keep": {s.lower() for s in data.get("always_keep", [])},
        "backend_title_words": [w.lower() for w in data.get("backend_title_words", [])],
        "backend_core": list(data.get("backend_core", [])),
        "related": {k.lower(): v for k, v in (data.get("related") or {}).items()},
    }


# Short forms in row labels, so "Artificial Intelligence / ML" is read as a Machine Learning row.
_ABBREVIATIONS = {
    "ml": {"machine", "learning"},
    "llm": {"large", "language", "model"},
    "llms": {"large", "language", "model"},
    "genai": {"generative"},
    "rag": {"generative"},  # RAG, vector stores and prompting live in the Generative AI & LLMs row
    "api": {"backend"},
    "apis": {"backend"},
}


def _stem(w: str) -> str:
    # "agentic" / "agents" -> "agent", "models" -> "model"; enough for matching row labels
    if w.endswith("ic") and len(w) > 5:
        return w[:-2]
    if w.endswith("s") and not w.endswith("ss") and len(w) > 3:
        return w[:-1]
    return w


def _words(label: str) -> set[str]:
    words: set[str] = set()
    for w in re.split(r"[^a-z0-9]+", label.lower()):
        if w in _ABBREVIATIONS:
            words |= _ABBREVIATIONS[w]
        elif len(w) > 2:
            words.add(_stem(w))
    if {"artificial", "intelligence"} <= words:  # an "Artificial Intelligence" row covers generative AI and LLMs
        words.add("generative")
    return words


def _row_kind(label: str, items: list[str], rules: dict) -> str | None:
    """The standard row this resume row is acting as: the one most of its items fit."""
    counts: dict[str, int] = {}
    for item in items:
        for row in rules["groups"].get(item.lower(), []):
            counts[row] = counts.get(row, 0) + 1
    if not counts:
        return None
    best = max(counts.values())
    tied = [r for r in rules["order"] if counts.get(r) == best]
    named = [r for r in tied if r.lower() == label.lower()] or [r for r in tied if _words(r) & _words(label)]
    return (named or tied)[0]


def _in(text: str, item: str) -> bool:
    return any(contains_term(text, a) for a in aliases(item))


# Words too common to show that a JD asks for a skill on their own.
GENERIC = {"and", "the", "for", "with", "concepts", "fundamentals", "systems", "system", "design", "engineering",
           "development", "management", "tools", "api", "apis", "model", "models", "learning", "data",
           "programming", "oriented", "structures", "algorithms", "architecture", "hands", "workflows", "reporting"}
_TOKEN = re.compile(r"[a-z0-9][a-z0-9+#.-]*[a-z0-9+#]|[a-z0-9]")


def _tokens(text: str) -> list[str]:
    out = []
    for t in _TOKEN.findall(text.lower().replace("/", " ")):
        out.append(t)
        if "-" in t:  # 'LLM-based' also yields 'llm' and 'based'
            out += [part for part in t.split("-") if part]
    return out


def _word_match(w: str, j: str) -> bool:
    if w == j or w + "s" == j or j + "s" == w:
        return True
    return len(w) >= 6 and len(j) >= 6 and w[:6] == j[:6]  # evaluation ~ evaluate, documentation ~ document


def _relevant(jd_text: str, jd_tokens: set[str], item: str, rules: dict) -> bool:
    """Lenient on purpose: a false 'drop it' costs more than a missed one."""
    if _in(jd_text, item):
        return True
    words = [w for a in aliases(item) for w in _tokens(a) if w not in GENERIC and len(w) >= 2]
    words += [w for r in rules["related"].get(item.lower(), []) for w in _tokens(r) if w not in GENERIC]
    return any(_word_match(w, j) for w in words for j in jd_tokens)


def _needs_backend(job_title: str, rules: dict) -> bool:
    return any(contains_term(job_title, w) for w in rules["backend_title_words"])


def _where(item: str, kinds: list[tuple[str, str | None]], rules: dict) -> str:
    fits = rules["groups"].get(item.lower(), [])
    for row in fits:
        for label, kind in kinds:
            if kind == row:
                return f"the '{label}' row"
    return f"a new '{fits[0]}' row" if fits else "a fitting row"


def audit_skills(profile: Profile, resume: Resume, jd_text: str, job_title: str = "",
                 report: dict | None = None) -> list[dict]:
    rules = load_rules()
    out: list[dict] = []

    def add(severity, kind, message, row=None, item=None):
        out.append({"severity": severity, "kind": kind, "row": row, "item": item, "message": message})

    kinds = [(g.category, _row_kind(g.category, g.items, rules)) for g in resume.skills]
    jd_tokens = set(_tokens(jd_text))
    # a row whose label names several standard rows ("Programming & Backend") accepts items from each of them
    accepts = [{k} | {r for r in rules["order"] if _words(r) & _words(label)} for label, k in kinds]
    listed = [(g.category, item) for g in resume.skills for item in g.items]
    listed_lower = {i.lower() for _, i in listed}
    backend_role = _needs_backend(job_title, rules)
    backend_core = {s.lower() for s in rules["backend_core"]}

    seen: dict[str, str] = {}
    for (label, kind), ok_rows, group in zip(kinds, accepts, resume.skills):
        for item in group.items:
            key = item.lower()
            fits = rules["groups"].get(key)
            if key in seen:
                add("fix", "duplicate", f"'{item}' is listed in both '{seen[key]}' and '{label}'; keep one.", label, item)
                continue
            seen[key] = label
            if key == label.lower():
                add("fix", "label_repeat", f"'{item}' repeats the row label '{label}'; drop it.", label, item)
            if fits is None:
                add("info", "unmapped", f"'{item}' is not in skill_groups.yaml; add it so its row can be checked.",
                    label, item)
            elif kind and not ok_rows & set(fits):
                add("fix", "wrong_row", f"'{item}' does not belong in '{label}' (a {kind} row); "
                                        f"move it to {_where(item, kinds, rules)}.", label, item)
            if (jd_text and not _relevant(jd_text, jd_tokens, item, rules) and key not in rules["always_keep"]
                    and not (backend_role and key in backend_core)):
                add("consider", "not_in_jd", f"'{item}' is not mentioned in the job description; "
                                             f"drop it unless it supports the role.", label, item)

    for pair in rules["synonyms"]:
        present = [i for _, i in listed if i.lower() in pair]
        if len(present) > 1:
            add("fix", "synonyms", f"'{present[0]}' and '{present[1]}' are the same thing; keep only "
                                   f"'{present[0]}'.", None, present[1])

    skills_text = "\n".join(f"{g.category}: {', '.join(g.items)}" for g in resume.skills)
    pool = [i for g in profile.skills for i in g.items] + [t for p in profile.projects for t in p.tech]
    suggested: set[str] = set()
    for item in pool:
        key = item.lower()
        if key in suggested or key in listed_lower or not jd_text or not _in(jd_text, item) or _in(skills_text, item):
            continue
        if any(key in pair and listed_lower & set(pair) for pair in rules["synonyms"]):
            continue
        suggested.add(key)
        add("add", "missing_from_jd", f"The job description asks for '{item}', which is in your profile; "
                                      f"add it to {_where(item, kinds, rules)}.", None, item)

    if backend_role and not any(BACKEND in rules["groups"].get(i, []) for i in listed_lower):
        have = {i.lower() for g in profile.skills for i in g.items}
        core = [s for s in rules["backend_core"] if s.lower() in have]
        if core:
            add("add", "no_backend_row", f"'{job_title}' ships services but there is no backend row; "
                                         f"add a '{BACKEND}' row with {', '.join(core)}.")

    tails = ((report or {}).get("layout") or {}).get("short_tails") or []
    for t in tails:
        m = re.fullmatch(r"skills\[(\d+)\]", t.get("ref", ""))
        if m and int(m.group(1)) < len(resume.skills):
            label = resume.skills[int(m.group(1))].category
            pct = round(100 * t.get("last_line_fill", 0))
            add("fix", "short_line", f"The '{label}' row's last line is only {pct}% full; trim it to one line "
                                     f"or add JD skills until the line is at least 70% full.", label)

    order = {"fix": 0, "add": 1, "consider": 2, "info": 3}
    return sorted(out, key=lambda s: order[s["severity"]])
