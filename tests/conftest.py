import copy
from pathlib import Path

import pytest
import yaml

from job_agent.config import Paths
from job_agent.profile import Profile
from job_agent.resume import Resume

PROFILE = {
    "contact": {
        "name": "Test Person",
        "email": "test@example.com",
        "phone": "9999999999",
        "location": "Bengaluru, India",
        "links": [{"label": "GitHub", "url": "https://github.com/example"}],
    },
    "summary": "AI/ML engineer with 9 months of experience building RAG systems.",
    "work_history": [
        {
            "company": "Microland Limited",
            "title": "Graduate Engineer Trainee",
            "location": "Bengaluru",
            "start_date": "June 2025",
            "end_date": "February 2026",
            "bullets": [
                {"text": "Ranked among the top 5 of 50 trainees in the program based on technical assessments.", "metrics_present": True},
                {"text": "Completed training covering Linux Administration, Networking, Virtualization and Cloud Fundamentals."},
            ],
        }
    ],
    "projects": [
        {
            "name": "Python Docs RAG",
            "tech": ["Python", "FastAPI", "ChromaDB", "BM25"],
            "link": {"label": "GitHub", "url": "https://github.com/example/rag"},
            "bullets": [
                {"text": "Built a RAG Q&A system over 8,159 indexed chunks with BM25 + vector search fused via Reciprocal Rank Fusion.", "metrics_present": True},
                {
                    "text": "Built an evaluation harness; 50-question baseline: hit@5 0.72, MRR 0.55, faithfulness 4.74/5.",
                    "metrics_present": True,
                    "alt": ["Measured retrieval quality with hit@5 and MRR plus LLM-as-judge scoring."],
                },
            ],
        }
    ],
    "skills": [
        {"category": "Programming", "items": ["Python", "SQL"]},
        {"category": "AI/ML", "items": ["PyTorch", "Large Language Models (LLMs)", "LangGraph"]},
    ],
    "education": [
        {"institution": "Presidency University, Bangalore", "degree": "B.Tech", "field": "Computer Science Engineering (Data Science)", "dates": "2025"}
    ],
}

RESUME = {
    "summary": "AI/ML engineer who builds RAG systems in Python.",
    "skills": [
        {"category": "AI/ML", "items": ["LangGraph", "PyTorch"]},
        {"category": "Programming", "items": ["Python", "SQL"]},
    ],
    "projects": [
        {
            "source": "projects[0]",
            "tech": ["Python", "FastAPI"],
            "bullets": [
                {"text": "Built a hybrid-retrieval RAG system over 8,159 indexed chunks, fusing BM25 and vector search with Reciprocal Rank Fusion.", "source": "projects[0].bullets[0]"}
            ],
        }
    ],
    "work": [
        {
            "source": "work_history[0]",
            "bullets": [
                {"text": "Ranked in the top 5 of 50 trainees on technical assessments.", "source": "work_history[0].bullets[0]"}
            ],
        }
    ],
}


def write_yaml(path: Path, data) -> Path:
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


@pytest.fixture
def profile_data():
    return copy.deepcopy(PROFILE)


@pytest.fixture
def resume_data():
    return copy.deepcopy(RESUME)


@pytest.fixture
def profile(profile_data):
    return Profile.model_validate(profile_data)


@pytest.fixture
def resume(resume_data):
    return Resume.model_validate(resume_data)


@pytest.fixture
def home(tmp_path, profile_data):
    paths = Paths(tmp_path)
    write_yaml(paths.profile, profile_data)
    return paths
