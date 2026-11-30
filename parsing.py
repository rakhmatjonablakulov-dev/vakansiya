
import os
import asyncio
import xml.etree.ElementTree as ET
from typing import Optional

import asyncpg
import httpx

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
JOOBLE_API_KEY = os.getenv("JOOBLE_API_KEY", "").strip()

_POOL = None

COUNTRY_WORDS = {
    "Germany": ["germany", "deutschland", "berlin", "munich", "münchen"],
    "Poland": ["poland", "polska", "warsaw", "warszawa", "krakow"],
    "Czech Republic": ["czech", "czechia", "prague", "praha", "brno"],
    "Lithuania": ["lithuania", "lietuva", "vilnius", "kaunas"],
    "Netherlands": ["netherlands", "nederland", "amsterdam", "rotterdam"],
    "United Kingdom": ["united kingdom", "england", "london", "uk"],
    "Russia": ["russia", "россия", "moscow", "москва"],
    "Uzbekistan": ["uzbekistan", "узбекистан", "tashkent", "ташкент"],
    "Kazakhstan": ["kazakhstan", "казахстан", "almaty", "алматы", "astana", "астана"],
}

CIS_KEYWORDS = [
    "uzbek", "uzbekistan", "kazakh", "kazakhstan",
    "tajik", "tajikistan", "kyrgyz", "kyrgyzstan",
    "russian", "russia", "cis", "снг",
    "visa sponsorship", "relocation", "work permit",
    "driver", "truck", "construction", "welder",
    "warehouse", "picker", "packer", "mechanic",
]


def clean_text(value):
    if not value:
        return ""
    return " ".join(str(value).split()).strip()


def detect_country(location):
    text = str(location or "").lower()

    for country, keywords in COUNTRY_WORDS.items():
        if any(word in text for word in keywords):
            return country

    return "Europe"


def evaluate_cis_fit(title, company, location, description=""):
    text = f"{title} {company} {location} {description}".lower()
    matched = [word for word in CIS_KEYWORDS if word in text]

    return {
        "cis_fit": bool(matched),
        "cis_note": ", ".join(matched[:5]) if matched else "",
    }


async def init_db():
    global _POOL

    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL отсутствует")

    if _POOL is None:
        _POOL = await asyncpg.create_pool(
            DATABASE_URL,
            min_size=1,
            max_size=5,
        )

    async with _POOL.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id SERIAL PRIMARY KEY,
                title TEXT NOT NULL,
                company TEXT NOT NULL,
                country TEXT DEFAULT 'Europe',
                location TEXT DEFAULT '',
                salary TEXT DEFAULT '',
                job_type TEXT DEFAULT '',
                contact TEXT DEFAULT '',
                url TEXT DEFAULT '',
                source TEXT DEFAULT '',
                description TEXT DEFAULT '',
                cis_fit BOOLEAN DEFAULT FALSE,
                cis_note TEXT DEFAULT '',
                status TEXT DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT NOW()
            )
        """)

        columns = {
            "title": "TEXT DEFAULT ''",
            "company": "TEXT DEFAULT ''",
            "country": "TEXT DEFAULT 'Europe'",
            "location": "TEXT DEFAULT ''",
            "salary": "TEXT DEFAULT ''",
            "job_type": "TEXT DEFAULT ''",
            "contact": "TEXT DEFAULT ''",
            "url": "TEXT DEFAULT ''",
            "source": "TEXT DEFAULT ''",
            "description": "TEXT DEFAULT ''",
            "cis_fit": "BOOLEAN DEFAULT FALSE",
            "cis_note": "TEXT DEFAULT ''",
            "status": "TEXT DEFAULT 'pending'",
            "created_at": "TIMESTAMP DEFAULT NOW()",
        }

        for column, definition in columns.items():
            await conn.execute(
                f"ALTER TABLE jobs ADD COLUMN IF NOT EXISTS {column} {definition}"
            )

        await conn.execute("""
            CREATE INDEX IF NOT EXISTS jobs_status_idx
            ON jobs(status)
        """)

        await conn.execute("""
            CREATE INDEX IF NOT EXISTS jobs_created_idx
            ON jobs(created_at)
        """)

    print("[DB] connected")


async def close_db():
    global _POOL

    if _POOL:
        await _POOL.close()
        _POOL = None


def parse_rss(xml_text, country, source_name, limit=20):
    result = []

    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return result

    for item in root.findall(".//item")[:limit]:
        title = clean_text(item.findtext("title"))
        link = clean_text(item.findtext("link"))
        description = clean_text(item.findtext("description"))

        if not title:
            continue

        result.append({
            "title": title,
            "company": country + " Employer",
            "country": country,
            "location": country,
            "salary": "Not specified",
            "job_type": "Full-time",
            "contact": "",
            "url": link,
            "source": source_name,
            "description": description[:10000],
        })

    return result


async def fetch_arbeitnow(client, limit=20):
    jobs = []

    try:
        response = await client.get(
            "https://www.arbeitnow.com/api/job-board-api",
            timeout=20,
        )
        response.raise_for_status()

        data = response.json().get("data", [])

        for row in data[:limit]:
            title = clean_text(row.get("title"))
            company = clean_text(row.get("company_name"))
            location = clean_text(row.get("location"))

            if not title:
                continue

            jobs.append({
                "title": title,
                "company": company or "Employer",
                "country": detect_country(location),
                "location": location or "Europe",
                "salary": "Not specified",
                "job_type": "Full-time",
                "contact": "",
                "url": row.get("url", ""),
                "source": "Arbeitnow",
                "description": clean_text(row.get("description"))[:10000],
            })

    except Exception as e:
        print("[Arbeitnow]", e)

    return jobs


async def fetch_remoteok(client, limit=20):
    jobs = []

    try:
        response = await client.get(
            "https://remoteok.com/api",
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=20,
        )
        response.raise_for_status()

        data = response.json()

        if not isinstance(data, list):
            return jobs

        for row in data:
            if not isinstance(row, dict):
                continue

            title = clean_text(row.get("position"))

            if not title:
                continue

            company = clean_text(row.get("company"))
            location = clean_text(row.get("location"))

            salary_min = row.get("salary_min")
            salary_max = row.get("salary_max")

            if salary_min and salary_max:
                salary = f"${salary_min} - ${salary_max}"
            elif salary_max:
                salary = f"Up to ${salary_max}"
            else:
                salary = "Not specified"

            jobs.append({
                "title": title,
                "company": company or "Remote employer",
                "country": detect_country(location),
                "location": location or "Remote",
                "salary": salary,
                "job_type": "Remote",
                "contact": "",
                "url": row.get("url", ""),
                "source": "RemoteOK",
                "description": clean_text(row.get("description"))[:10000],
            })

            if len(jobs) >= limit:
                break

    except Exception as e:
        print("[RemoteOK]", e)

    return jobs


async def fetch_jooble(client, limit=20):
    jobs = []

    if not JOOBLE_API_KEY:
        return jobs

    queries = [
        ("driver", "Germany"),
        ("construction", "Poland"),
        ("warehouse", "Netherlands"),
        ("driver", "Russia"),
        ("warehouse", "Kazakhstan"),
        ("worker", "Uzbekistan"),
    ]

    for keywords, country in queries:
        try:
            response = await client.post(
                f"https://jooble.org/api/{JOOBLE_API_KEY}",
                json={
                    "keywords": keywords,
                    "location": country,
                    "page": 1,
                },
                timeout=20,
            )

            response.raise_for_status()

            data = response.json().get("jobs", [])

            for row in data[:5]:
                title = clean_text(row.get("title"))

                if not title:
                    continue

                jobs.append({
                    "title": title,
                    "company": row.get("company") or "Employer",
                    "country": country,
                    "location": row.get("location") or country,
                    "salary": row.get("salary") or "Not specified",
                    "job_type": row.get("type") or "Full-time",
                    "contact": "",
                    "url": row.get("link") or "",
                    "source": "Jooble",
                    "description": clean_text(row.get("snippet"))[:10000],
                })

        except Exception as e:
            print("[Jooble]", e)

    return jobs[:limit]


async def parse_foreign_jobs(limit=30):
    result = []

    async with httpx.AsyncClient(
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=20,
    ) as client:

        result.extend(await fetch_arbeitnow(client, limit))
        result.extend(await fetch_remoteok(client, limit))
        result.extend(await fetch_jooble(client, limit))

    unique = []
    seen = set()

    for job in result:
        key = (
            clean_text(job.get("title")).lower(),
            clean_text(job.get("company")).lower(),
            clean_text(job.get("location")).lower(),
        )

        if key in seen:
            continue

        seen.add(key)
        unique.append(job)

        if len(unique) >= limit:
            break

    return unique


async def save_jobs(jobs, status="pending"):
    if not _POOL or not jobs:
        return 0

    added = 0

    async with _POOL.acquire() as conn:
        for job in jobs:
            title = clean_text(job.get("title"))
            company = clean_text(job.get("company")) or "Employer"
            location = clean_text(job.get("location"))

            if not title:
                continue

            exists = await conn.fetchval("""
                SELECT id FROM jobs
                WHERE LOWER(title) = LOWER($1)
                AND LOWER(company) = LOWER($2)
                AND LOWER(location) = LOWER($3)
                LIMIT 1
            """, title, company, location)

            if exists:
                continue

            fit = evaluate_cis_fit(
                title,
                company,
                location,
                job.get("description", ""),
            )

            await conn.execute("""
                INSERT INTO jobs (
                    title, company, country, location,
                    salary, job_type, contact, url,
                    source, description, cis_fit,
                    cis_note, status
                )
                VALUES (
                    $1,$2,$3,$4,$5,$6,$7,$8,
                    $9,$10,$11,$12,$13
                )
            """,
                title,
                company,
                job.get("country", "Europe"),
                location,
                job.get("salary", "Not specified"),
                job.get("job_type", "Full-time"),
                job.get("contact", ""),
                job.get("url", ""),
                job.get("source", "Parser"),
                str(job.get("description", ""))[:10000],
                fit["cis_fit"],
                fit["cis_note"],
                status,
            )

            added += 1

    return added


async def get_jobs(
    search=None,
    country=None,
    cis_only=False,
    limit=50,
    status="approved",
):
    if not _POOL:
        return []

    conditions = []
    params = []
    index = 1

    if status and status != "all":
        conditions.append(f"status = ${index}")
        params.append(status)
        index += 1

    if search:
        conditions.append(
            f"(title ILIKE ${index} OR company ILIKE ${index} "
            f"OR location ILIKE ${index} OR description ILIKE ${index})"
        )
        params.append(f"%{search}%")
        index += 1

    if country and country.lower() != "all":
        conditions.append(f"country ILIKE ${index}")
        params.append(country)
        index += 1

    if cis_only:
        conditions.append("cis_fit = TRUE")

    where = "WHERE " + " AND ".join(conditions) if conditions else ""

    params.append(limit)

    sql = f"""
        SELECT *
        FROM jobs
        {where}
        ORDER BY created_at DESC
        LIMIT ${index}
    """

    async with _POOL.acquire() as conn:
        rows = await conn.fetch(sql, *params)

    return [dict(row) for row in rows]


async def approve_job(job_id):
    if not _POOL:
        return False

    async with _POOL.acquire() as conn:
        result = await conn.execute("""
            UPDATE jobs
            SET status = 'approved'
            WHERE id = $1 AND status = 'pending'
        """, job_id)

    return result.endswith("1")


async def reject_job(job_id):
    if not _POOL:
        return False

    async with _POOL.acquire() as conn:
        result = await conn.execute("""
            DELETE FROM jobs
            WHERE id = $1 AND status = 'pending'
        """, job_id)

    return result.endswith("1")


async def delete_job(job_id):
    if not _POOL:
        return

    async with _POOL.acquire() as conn:
        await conn.execute(
            "DELETE FROM jobs WHERE id = $1",
            job_id,
        )
