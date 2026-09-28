import yaml
from pydantic import BaseModel, Field, ValidationError


class Link(BaseModel):
    label: str
    url: str


class Contact(BaseModel):
    name: str
    email: str
    phone: str | None = None
    location: str | None = None
    links: list[Link] = Field(default_factory=list)


class Bullet(BaseModel):
    text: str
    metrics_present: bool = False
    alt: list[str] = Field(default_factory=list)


class WorkEntry(BaseModel):
    company: str
    title: str
    location: str | None = None
    start_date: str
    end_date: str
    bullets: list[Bullet] = Field(default_factory=list)


class ProjectEntry(BaseModel):
    name: str
    description: str | None = None
    tech: list[str] = Field(default_factory=list)
    link: Link | None = None
    bullets: list[Bullet] = Field(default_factory=list)


class SkillCategory(BaseModel):
    category: str
    items: list[str]


class EducationEntry(BaseModel):
    institution: str
    degree: str
    field: str | None = None
    dates: str | None = None


class Profile(BaseModel):
    contact: Contact
    summary: str | None = None
    work_history: list[WorkEntry] = Field(default_factory=list)
    projects: list[ProjectEntry] = Field(default_factory=list)
    skills: list[SkillCategory] = Field(default_factory=list)
    education: list[EducationEntry] = Field(default_factory=list)


class ProfileValidationError(Exception):
    pass


def load_profile(path: str) -> Profile:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except OSError as e:
        raise ProfileValidationError(f"Could not read profile at {path}: {e}") from e
    except yaml.YAMLError as e:
        raise ProfileValidationError(f"Invalid YAML in profile at {path}: {e}") from e
    if data is None:
        raise ProfileValidationError(f"Profile file is empty: {path}")
    try:
        return Profile.model_validate(data)
    except ValidationError as e:
        raise ProfileValidationError(f"Invalid profile at {path}:\n{e}") from e
