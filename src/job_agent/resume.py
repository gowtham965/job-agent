from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

Section = Literal["summary", "skills", "projects", "experience", "education"]
DEFAULT_ORDER: list[Section] = ["summary", "skills", "projects", "experience", "education"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ResumeBullet(_Strict):
    text: str
    source: str  # ref into profile.yaml, e.g. "projects[0].bullets[1]"


class ResumeProject(_Strict):
    source: str  # e.g. "projects[0]"
    tech: list[str] = Field(default_factory=list)
    bullets: list[ResumeBullet]


class ResumeWork(_Strict):
    source: str  # e.g. "work_history[0]"
    bullets: list[ResumeBullet]


class ResumeSkillGroup(_Strict):
    category: str
    items: list[str]


class Resume(_Strict):
    summary: str
    skills: list[ResumeSkillGroup]
    projects: list[ResumeProject] = Field(default_factory=list)
    work: list[ResumeWork] = Field(default_factory=list)
    section_order: list[Section] = Field(default_factory=lambda: list(DEFAULT_ORDER))


class ResumeValidationError(Exception):
    pass


def load_resume(path: str) -> Resume:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except OSError as e:
        raise ResumeValidationError(f"Could not read resume at {path}: {e}") from e
    except yaml.YAMLError as e:
        raise ResumeValidationError(f"Invalid YAML in resume at {path}: {e}") from e
    if data is None:
        raise ResumeValidationError(f"Resume file is empty: {path}")
    try:
        return Resume.model_validate(data)
    except ValidationError as e:
        raise ResumeValidationError(f"Invalid resume at {path}:\n{e}") from e


def resume_text(resume: Resume) -> str:
    parts = [resume.summary]
    parts += [f"{g.category}: {', '.join(g.items)}" for g in resume.skills]
    for p in resume.projects:
        parts.append(", ".join(p.tech))
        parts += [b.text for b in p.bullets]
    for w in resume.work:
        parts += [b.text for b in w.bullets]
    return "\n".join(parts)
