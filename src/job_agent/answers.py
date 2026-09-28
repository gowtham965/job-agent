import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field


class AnswerBank(BaseModel):
    total_experience: str = ""
    notice_period: str = ""
    current_ctc: str = ""
    expected_ctc: str = ""
    current_location: str = ""
    willing_to_relocate: str = ""
    work_authorization: str = ""
    availability: str = ""

    def blank_fields(self) -> list[str]:
        return [k for k, v in self.model_dump().items() if not v.strip()]


class Answer(BaseModel):
    question: str
    answer: str
    source: Literal["bank", "drafted"]
    bank_key: str | None = None
    edited: bool = False


class JobAnswers(BaseModel):
    answers: list[Answer] = Field(default_factory=list)
    resume_upload: bool = True  # False when the site sends its own profile resume (e.g. Internshala)


def load_bank(path: Path) -> AnswerBank:
    if not Path(path).exists():
        return AnswerBank()
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return AnswerBank.model_validate({k: "" if v is None else str(v) for k, v in data.items()})


def load_job_answers(path: Path) -> JobAnswers:
    return JobAnswers.model_validate_json(Path(path).read_text(encoding="utf-8"))


def save_job_answers(path: Path, ja: JobAnswers) -> None:
    Path(path).write_text(json.dumps(ja.model_dump(), indent=2, ensure_ascii=False), encoding="utf-8")


def check_against_bank(ja: JobAnswers, bank: AnswerBank) -> list[str]:
    errors = []
    values = bank.model_dump()
    for a in ja.answers:
        if a.source != "bank":
            continue
        if a.bank_key not in values:
            errors.append(f"'{a.question}': unknown bank_key '{a.bank_key}'")
        elif not values[a.bank_key].strip():
            errors.append(f"'{a.question}': answers.yaml has no value for '{a.bank_key}'; ask the user")
        elif a.answer != values[a.bank_key]:
            errors.append(f"'{a.question}': bank answer must be '{values[a.bank_key]}'")
    return errors
