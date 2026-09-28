from job_agent.profile import Profile
from job_agent.terms import aliases, contains_term, load_tech_terms


def vocabulary(profile: Profile) -> list[str]:
    candidates = list(load_tech_terms())
    candidates += [a for g in profile.skills for item in g.items for a in aliases(item)]
    candidates += [a for p in profile.projects for t in p.tech for a in aliases(t)]
    seen: set[str] = set()
    out: list[str] = []
    for term in candidates:
        key = term.lower()
        if key not in seen:
            seen.add(key)
            out.append(term)
    return out


def match_detail(jd_text: str, resume_text: str, vocab: list[str]) -> tuple[list[str], list[str]]:
    in_jd = [t for t in vocab if contains_term(jd_text, t)]
    matched = [t for t in in_jd if contains_term(resume_text, t)]
    missing = [t for t in in_jd if not contains_term(resume_text, t)]
    return matched, missing


def match_pct(matched: list[str], missing: list[str]) -> float | None:
    total = len(matched) + len(missing)
    return None if total == 0 else round(100 * len(matched) / total, 1)
