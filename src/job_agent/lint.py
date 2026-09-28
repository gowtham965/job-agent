import re
from functools import lru_cache
from pathlib import Path

import yaml

from job_agent.resume import Resume, resume_text

BANNED_WORDS_PATH = Path(__file__).parent / "data" / "banned_words.yaml"
_PASSIVE = re.compile(r"\b(was|were|is|are|been|being|be)\s+\w+ed\b", re.IGNORECASE)


@lru_cache
def load_banned_words(path: Path = BANNED_WORDS_PATH) -> tuple[str, ...]:
    with open(path, "r", encoding="utf-8") as f:
        return tuple(w.lower() for w in yaml.safe_load(f)["banned_words"])


def check_banned_words(text: str, banned: list[str] | tuple[str, ...]) -> list[str]:
    lower = text.lower()
    return [f"banned word used: '{w}'" for w in banned if re.search(rf"\b{re.escape(w)}\w*\b", lower)]


def _bullet_groups(resume: Resume) -> list[tuple[str, list[str]]]:
    groups = [(f"projects[{i}]", [b.text for b in p.bullets]) for i, p in enumerate(resume.projects)]
    groups += [(f"work[{i}]", [b.text for b in w.bullets]) for i, w in enumerate(resume.work)]
    return groups


def check_repeated_openers(resume: Resume) -> list[str]:
    violations = []
    for where, bullets in _bullet_groups(resume):
        counts: dict[str, int] = {}
        for text in bullets:
            words = text.strip().split(" ", 1)
            opener = words[0].rstrip(".,").lower() if words[0] else ""
            if opener:
                counts[opener] = counts.get(opener, 0) + 1
        violations += [f"{where}: bullet opener '{w}' used {n} times" for w, n in counts.items() if n > 1]
    return violations


def check_active_voice(resume: Resume) -> list[str]:
    return [
        f"{where}.bullets[{j}]: possible passive voice"
        for where, bullets in _bullet_groups(resume)
        for j, text in enumerate(bullets)
        if _PASSIVE.search(text)
    ]


def lint_resume(resume: Resume) -> list[str]:
    return (
        check_banned_words(resume_text(resume), load_banned_words())
        + check_repeated_openers(resume)
        + check_active_voice(resume)
    )
