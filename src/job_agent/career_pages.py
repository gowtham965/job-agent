"""Sweep company career pages through their hiring systems' public job feeds.

Reads data/career_pages.yaml, fetches each company's open jobs, and keeps the ones that are:
  - AI / ML / data roles (by title), not senior ones,
  - in India (Bengaluru, another Indian city, or remote India),
  - posted within the last N days.
Each match's job description is saved to a file, ready for `job-agent add-job --jd-file`.
"""
import hashlib
import html
import json
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

CAREER_PAGES_PATH = Path(__file__).parent / "data" / "career_pages.yaml"
UA = {"User-Agent": "Mozilla/5.0"}

ROLE = re.compile(r"\b(AI|ML|GenAI|Gen AI|LLMs?|machine learning|deep learning|data scien\w*|applied scien\w*|"
                  r"artificial intelligence|NLP|computer vision|MLOps|AI/ML|ML/AI)\b", re.I)
SENIOR = re.compile(r"\b(senior|sr\.?|staff|principal|lead|manager|director|head|vp|vice president|architect|"
                    r"distinguished|fellow)\b", re.I)
INDIA = re.compile(r"\b(india|bengaluru|bangalore|hyderabad|pune|mumbai|delhi|new delhi|gurgaon|gurugram|noida|"
                   r"chennai|kolkata|ahmedabad|kochi|jaipur)\b", re.I)


def _get(url: str):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
        return json.load(r)


def _text(markup: str) -> str:
    t = html.unescape(markup or "")
    t = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>|</div>", "\n", t)
    t = re.sub(r"(?i)<li[^>]*>", "- ", t)
    t = re.sub(r"<[^>]+>", "", t)
    return re.sub(r"\n\s*\n+", "\n\n", html.unescape(t)).strip()


def _ts(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):  # Lever: epoch milliseconds
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _greenhouse(slug):
    for j in _get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")["jobs"]:
        yield {"title": j["title"], "location": (j.get("location") or {}).get("name", ""), "url": j["absolute_url"],
               "posted": _ts(j.get("first_published") or j.get("updated_at")), "jd": lambda j=j: _text(j.get("content"))}


def _lever(slug):
    for j in _get(f"https://api.lever.co/v0/postings/{slug}?mode=json"):
        cats = j.get("categories") or {}
        locs = [cats.get("location", "")] + list(cats.get("allLocations") or [])
        jd = lambda j=j: "\n\n".join([j.get("descriptionPlain", "")] +  # noqa: E731
                                     [f"{x['text']}\n{_text(x['content'])}" for x in j.get("lists", [])] +
                                     [j.get("additionalPlain", "")]).strip()
        yield {"title": j["text"], "location": " / ".join(l for l in locs if l), "url": j["hostedUrl"],
               "posted": _ts(j.get("createdAt")), "jd": jd}


def _ashby(slug):
    for j in _get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")["jobs"]:
        if not j.get("isListed", True):
            continue
        country = ((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry", "")
        locs = [j.get("location", ""), country] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
        yield {"title": j["title"], "location": " / ".join(l for l in locs if l), "url": j["jobUrl"],
               "posted": _ts(j.get("publishedAt")), "jd": lambda j=j: j.get("descriptionPlain") or _text(j.get("descriptionHtml"))}


def _smartrecruiters(slug):
    offset = 0
    while True:
        page = _get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?country=in&limit=100&offset={offset}")
        for j in page.get("content", []):
            loc = j.get("location") or {}
            where = ", ".join(x for x in (loc.get("city"), loc.get("region"), "India" if loc.get("country") == "in" else loc.get("country")) if x)

            def jd(j=j):
                d = _get(j["ref"])
                secs = (d.get("jobAd") or {}).get("sections") or {}
                return "\n\n".join(_text(s.get("text")) for s in secs.values() if isinstance(s, dict) and s.get("text"))
            yield {"title": j["name"], "location": where, "posted": _ts(j.get("releasedDate")),
                   "url": f"https://jobs.smartrecruiters.com/{slug}/{j['id']}", "jd": jd}
        offset += 100
        if offset >= page.get("totalFound", 0) or not page.get("content"):
            break


FEEDS = {"greenhouse": _greenhouse, "lever": _lever, "ashby": _ashby, "smartrecruiters": _smartrecruiters}


def load_companies(path: Path = CAREER_PAGES_PATH) -> list[dict]:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)["companies"]


def is_match(title: str, location: str) -> bool:
    return bool(ROLE.search(title)) and not SENIOR.search(title) and bool(INDIA.search(location or ""))


def sweep(companies: list[dict], *, days: int = 7, known_urls: set[str] = frozenset(), jd_dir: Path | None = None,
          now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)

    def one(c):
        try:
            rows = list(FEEDS[c["ats"]](c["slug"]))
        except Exception as e:  # noqa: BLE001 - one company's feed failing must not stop the sweep
            return c, None, f"{type(e).__name__}: {e}"
        return c, rows, None

    matches, failed, checked = [], [], 0
    with ThreadPoolExecutor(8) as ex:
        for c, rows, err in ex.map(one, companies):
            if err:
                failed.append({"company": c["company"], "error": err[:120]})
                continue
            checked += 1
            for r in rows:
                if not is_match(r["title"], r["location"]) or r["url"] in known_urls:
                    continue
                if r["posted"] is None or r["posted"] < since:
                    continue
                m = {"company": c["company"], "ats": c["ats"], "title": r["title"], "location": r["location"],
                     "url": r["url"], "posted": r["posted"].date().isoformat()}
                if jd_dir is not None:
                    try:
                        text = r["jd"]()
                    except Exception as e:  # noqa: BLE001
                        m["jd_error"] = str(e)[:120]
                    else:
                        p = Path(jd_dir) / f"{c['slug']}-{hashlib.sha1(r['url'].encode()).hexdigest()[:10]}.md"
                        p.write_text(f"# {r['title']} — {c['company']}\n{r['location']}\n{r['url']}\n\n{text}\n", encoding="utf-8")
                        m["jd_file"] = str(p)
                matches.append(m)
    matches.sort(key=lambda m: m["posted"], reverse=True)
    return {"companies_checked": checked, "failed": failed, "matches": matches}
