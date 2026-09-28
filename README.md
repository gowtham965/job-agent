# job-agent

Human-in-the-loop job application agent. Claude Code searches LinkedIn, Naukri,
Wellfound and Internshala in your Chrome, keeps jobs that fit your experience,
tailors a one-page resume for each posting, and fills the application form.
**You** click Submit.

## Setup

```bash
uv venv && uv pip install -e ".[dev]" && uv run playwright install chromium
cp profile.example.yaml profile.yaml   # then replace with your real profile
cp answers.example.yaml answers.yaml   # fill every blank
```

Requires the Claude in Chrome extension, logged in to the job sites.

## Use

Open Claude Code in this folder, then:

- `/job-hunt "AI Engineer"`: search, filter, tailor, and queue jobs for review
- `/job-hunt referrals`: suggest up to 2 people per ready/approved job and draft outreach. You send every message from the dashboard's **Referrals** tab. Approved jobs with outreach sent wait up to 3 days for a referral before `/job-hunt apply` fills them.
- `uv run job-agent serve`: review at http://127.0.0.1:8765 (Approve / Skip / Re-tailor)
- `/job-hunt apply`: fill approved applications; stops before Submit

## How resumes stay honest and tight

- `verify`: blocks a render when the tailored resume has something `profile.yaml` does not:
  a number (bullets are checked against their source bullet, the summary against the profile
  minus contact details), a listed skill or project tech, a term from a curated tech-term
  list, or a job-description term (proper nouns, CamelCase/ALLCAPS names, tokens like
  `C++` or `GPT-4`). It is a strong guard, not a guarantee: a reworded claim that uses only
  words already in the profile can still slip through, so the dashboard review matters.
- ATS score: keyword coverage, title match, parseability and bullets-with-numbers, measured on
  the text extracted from the final PDF. Below 75 is flagged in the dashboard, not blocked.
- `layout_check`: renders the PDF in Chromium and measures every line. Bullets whose
  last line is under 70% full, pages under 95% filled, or overflow onto page 2 are
  sent back to Claude to rewrite.

## Test

```bash
uv run pytest            # all tests
uv run pytest -m "not browser"   # skip Chromium tests
```
