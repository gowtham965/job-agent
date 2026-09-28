from dataclasses import dataclass
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from job_agent.layout_check import LayoutReport, analyze, render_and_measure
from job_agent.profile import Profile
from job_agent.resume import Resume
from job_agent.verify import resolve_ref


@dataclass
class SkillItem:
    ref: str
    category: str
    items: str


@dataclass
class Bullet:
    ref: str
    text: str


@dataclass
class ProjectItem:
    name: str
    link: object
    tech: list[str]
    bullets: list[Bullet]


@dataclass
class WorkItem:
    title: str
    company: str
    location: str | None
    dates: str
    bullets: list[Bullet]

TEMPLATE_DIR = Path(__file__).parent / "templates"
_env = Environment(
    loader=FileSystemLoader(TEMPLATE_DIR),
    autoescape=select_autoescape(["html"]),
    trim_blocks=True,
    lstrip_blocks=True,
)


def build_context(profile: Profile, resume: Resume) -> dict:
    projects = []
    for i, p in enumerate(resume.projects):
        src = resolve_ref(profile, p.source)
        projects.append(ProjectItem(
            name=src.name,
            link=src.link,
            tech=p.tech,
            bullets=[Bullet(ref=f"projects[{i}].bullets[{j}]", text=b.text) for j, b in enumerate(p.bullets)],
        ))
    work = []
    for i, w in enumerate(resume.work):
        src = resolve_ref(profile, w.source)
        work.append(WorkItem(
            title=src.title,
            company=src.company,
            location=src.location,
            dates=f"{src.start_date} to {src.end_date}",
            bullets=[Bullet(ref=f"work[{i}].bullets[{j}]", text=b.text) for j, b in enumerate(w.bullets)],
        ))
    skills = [
        SkillItem(ref=f"skills[{i}]", category=g.category, items=", ".join(g.items))
        for i, g in enumerate(resume.skills)
    ]
    return {
        "contact": profile.contact,
        "summary": resume.summary,
        "skills": skills,
        "projects": projects,
        "work": work,
        "education": profile.education,
        "section_order": resume.section_order,
    }


def build_html(profile: Profile, resume: Resume) -> str:
    return _env.get_template("resume.html").render(**build_context(profile, resume))


def render_resume(profile: Profile, resume: Resume, job_dir: Path) -> LayoutReport:
    html = build_html(profile, resume)
    (job_dir / "resume.html").write_text(html, encoding="utf-8")
    raw, pages = render_and_measure(html, job_dir / "resume.pdf")
    return analyze(raw, pages)
