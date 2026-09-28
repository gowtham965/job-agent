import re
from functools import lru_cache
from pathlib import Path

import yaml

TECH_TERMS_PATH = Path(__file__).parent / "data" / "tech_terms.yaml"
_PAREN = re.compile(r"^(.*?)\s*\(([^)]+)\)\s*$")


def term_pattern(term: str) -> re.Pattern:
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(term.strip()) + r"(?![A-Za-z0-9])", re.IGNORECASE)


def contains_term(text: str, term: str) -> bool:
    return bool(term_pattern(term).search(text))


def aliases(item: str) -> list[str]:
    """'Large Language Models (LLMs)' -> [full, 'Large Language Models', 'LLMs']."""
    item = item.strip()
    out = [item]
    m = _PAREN.match(item)
    if m:
        out += [m.group(1).strip(), m.group(2).strip()]
    return out


@lru_cache
def load_tech_terms(path: Path = TECH_TERMS_PATH) -> tuple[str, ...]:
    with open(path, "r", encoding="utf-8") as f:
        return tuple(yaml.safe_load(f)["tech_terms"])
