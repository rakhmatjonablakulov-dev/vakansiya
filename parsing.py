import os
import re
from typing import Any, Dict, List, Optional

import aiohttp

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
JOOBLE_API_KEY = os.getenv("JOOBLE_API_KEY", "").strip()

EUROPE_COUNTRIES = [
    "Germany",
    "Poland",
    "Czech Republic",
    "Lithuania",
    "Netherlands",
    "United Kingdom",
]

CIS_POSITIVE_PATTERNS = [
    r"\bcis\b",
    r"\bмдҳ\b",
    r"\bснг\b",
    r"central asia",
    r"uzbek",
    r"oʻzbek",
    r"узбек",
    r"узбекистан",
    r"kazakh",
    r"қазақ",
    r"казах",
    r"казахстан",
    r"tajik",
    r"тоҷик",
    r"таджик",
    r"таджикистан",
    r"kyrgyz",
    r"кыргыз",
    r"киргиз",
    r"киргизия",
    r"work permit",
    r"visa sponsorship",
    r"relocation",
    r"driver",
    r"truck",
    r"warehouse",
    r"construction",
    r"welder",
    r"builder",
]

EU_ONLY_BLOCK_PATTERNS = [
    r"\beu citizens only\b",
    r"\beea citizens only\b",
    r"\beu passport required\b",
    r"\bonly eu\b",
    r"только граждане ес",
    r"гражданство ес обязательно",
]

_MEMORY_JOBS: List[Dict[str, Any]] = []
_POOL = None


def evaluate_cis_fit(
    title: str, company: str = "", location: str = "", extra: str = ""
) -> Dict[str, Any]:
    text = f"{title} {company} {location} {extra}".lower()
    is_eu_only = any(re.search(p, text) for p in EU_ONLY_BLOCK_PATTERNS)
    matched = [p for p in CIS_POSITIVE_PATTERNS if re.search(p, text)]

    if is_eu_only:
        return {
            "cis_fit": False,
            "cis_note": "⚠️ Фақат ЕИ/ЕИИ фуқароларига",
        }
    if matched:
        return {
            "cis_fit": True,
            "cis_note": "✅ UZ / KZ / TJ / KG ва МДҲ мос",
        }
    return {
        "cis_fit": False,
        "cis_note": "🔍 Текшириш керак",
    }


async def init_db() -> None:
    global _POOL
    if not DATABASE_URL:
        return
    try:
        import asyncpg

        _POOL = await asyncpg.create_pool(dsn=DATABASE_URL, min_size=1, max_size=5)
        async with _POOL.acquire() as conn:
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id SERIAL PRIMARY KEY,
                    title TEXT NOT NULL,
                    company TEXT NOT NULL,
                    country TEXT NOT NULL DEFAULT 'Europe',
                    location TEXT NOT NULL,
                    salary TEXT NOT NULL DEFAULT 'Келишилади',
                    job_type TEXT NOT NULL DEFAULT 'Full-time',
                    contact TEXT NOT NULL DEFAULT '',
                    url TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'parser',
                    cis_fit BOOLEAN NOT NULL DEFAULT FALSE,
                    created_at TIMESTAMP DEFAULT NOW()
                );
                """
            )
    except Exception as exc:
        print(f"[DB init warning]: {exc}")
        _POOL = None


async def close_db() -> None:
    global _POOL
    if _POOL is not None:
        await _POOL.close()
        _POOL = None


async def save_jobs(jobs: List[Dict[str, Any]]) -> int:
    inserted = 0
    for item in jobs:
        title = str(item.get("title") or "").strip()
        company = str(item.get("company") or "Employer").strip()
        country = str(item.get("country") or "Europe").strip()
        location = str(item.get("location") or country).strip()
        salary = str(item.get("salary") or "Келишилади").strip()
        job_type = str(item.get("job_type") or "Full-time").strip()
        contact = str(item.get("contact") or "").strip()
        url = str(item.get("url") or "").strip()
        source = str(item.get("source") or "parser").strip()
        cis_fit = bool(item.get("cis_fit", evaluate_cis_fit(title, company, location)["cis_fit"]))

        if not title:
            continue

        record = {
            "title": title,
            "company": company,
            "country": country,
            "location": location,
            "salary": salary,
            "job_type": job_type,
            "contact": contact,
            "url": url,
            "source": source,
            "cis_fit": cis_fit,
        }

        if _POOL is not None:
            try:
                async with _POOL.acquire() as conn:
                    exists = await conn.fetchval(
                        "SELECT id FROM jobs WHERE LOWER(title)=LOWER($1) AND LOWER(location)=LOWER($2) LIMIT 1",
                        title,
                        location,
                    )
                    if not exists:
                        await conn.execute(
                            """
                            INSERT INTO jobs (title, company, country, location, salary, job_type, contact, url, source, cis_fit)
                            VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)
                            """,
                            title,
                            company,
                            country,
                            location,
                            salary,
                            job_type,
                            contact,
                            url,
                            source,
                            cis_fit,
                        )
                        inserted += 1
                continue
            except Exception as exc:
                print(f"[DB insert fallback]: {exc}")

        dup = any(
            j["title"].lower() == title.lower() and j["location"].lower() == location.lower()
            for j in _MEMORY_JOBS
        )
        if not dup:
            record["id"] = len(_MEMORY_JOBS) + 1
            _MEMORY_JOBS.insert(0, record)
            inserted += 1

    return inserted


async def get_jobs(
    search: Optional[str] = None,
    country: Optional[str] = None,
    cis_only: bool = False,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []

    if _POOL is not None:
        try:
            async with _POOL.acquire() as conn:
                db_rows = await conn.fetch(
                    "SELECT id, title, company, country, location, salary, job_type, contact, url, source, cis_fit FROM jobs ORDER BY id DESC LIMIT $1",
                    limit * 2,
                )
                rows = [dict(r) for r in db_rows]
        except Exception as exc:
            print(f"[DB select fallback]: {exc}")

    if not rows:
        rows = list(_MEMORY_JOBS)

    q = (search or "").strip().lower()
    cnt = (country or "").strip().lower()

    filtered: List[Dict[str, Any]] = []
    for r in rows:
        if cnt and cnt not in ("all", "барча давлатлар (европа)"):
            if cnt not in str(r.get("country", "")).lower() and cnt not in str(r.get("location", "")).lower():
                continue
        if cis_only and not r.get("cis_fit"):
            continue
        if q:
            hay = f"{r.get('title','')} {r.get('company','')} {r.get('location','')} {r.get('country','')}".lower()
            if q not in hay:
                continue
        filtered.append(r)

    return filtered[:limit]


async def parse_foreign_jobs(limit: int = 30) -> List[Dict[str, Any]]:
    """Jooble API орқали ва қўшимча манбалардан Европа вакансияларини олади."""
    results: List[Dict[str, Any]] = []
    if not JOOBLE_API_KEY:
        return results

    url = f"https://jooble.org/api/{JOOBLE_API_KEY}"
    headers = {"Content-Type": "application/json"}
    per_country = max(1, limit // len(EUROPE_COUNTRIES))

    timeout = aiohttp.ClientTimeout(total=12)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        for country in EUROPE_COUNTRIES:
            payload = {
                "keywords": "driver OR warehouse OR construction OR welder",
                "location": country,
                "page": 1,
            }
            try:
                async with session.post(url, json=payload, headers=headers) as resp:
                    if resp.status != 200:
                        continue
                    data = await resp.json(content_type=None)
                    for raw in (data.get("jobs") or [])[:per_country]:
                        title = str(raw.get("title") or "Vacancy").strip()
                        company = str(raw.get("company") or "Jooble Employer").strip()
                        loc = str(raw.get("location") or country).strip()
                        snippet = str(raw.get("snippet") or "").strip()
                        fit = evaluate_cis_fit(title, company, loc, snippet)
                        results.append(
                            {
                                "title": title,
                                "company": company,
                                "country": country,
                                "location": loc,
                                "salary": str(raw.get("salary") or "Келишилади").strip(),
                                "job_type": "Full-time",
                                "contact": "",
                                "url": str(raw.get("link") or "").strip(),
                                "source": "jooble",
                                "cis_fit": fit["cis_fit"],
                                "cis_note": fit["cis_note"],
                            }
                        )
            except Exception as exc:
                print(f"[parse_foreign_jobs - {country}]: {exc}")

    return results[:limit]
