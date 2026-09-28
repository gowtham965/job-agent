from dataclasses import dataclass
from pathlib import Path

MIN_LAST_LINE_FILL = 0.70
MIN_PAGE_FILL = 0.95
MAX_PAGES = 1
PRINTABLE_HEIGHT_IN = 10.0  # Letter 11in minus 0.5in top and bottom margins
MAX_RENDER_ATTEMPTS = 4
ATS_TARGET = 75  # warning threshold for the ATS-style score (0-100); not a gate
DASHBOARD_HOST = "127.0.0.1"
DASHBOARD_PORT = 8765


@dataclass(frozen=True)
class Paths:
    root: Path

    @property
    def db(self) -> Path:
        return self.root / "jobs.db"

    @property
    def profile(self) -> Path:
        return self.root / "profile.yaml"

    @property
    def answers(self) -> Path:
        return self.root / "answers.yaml"

    @property
    def out(self) -> Path:
        return self.root / "out"

    def job_dir(self, job_id: int) -> Path:
        d = self.out / f"{job_id:04d}"
        d.mkdir(parents=True, exist_ok=True)
        return d
