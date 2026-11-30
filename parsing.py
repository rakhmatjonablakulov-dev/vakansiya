import asyncio
import os
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional

import asyncpg
import httpx

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
JOOBLE_API_KEY = os.getenv("JOOBLE_API_KEY", "").strip()

_POOL: Optional[asyncpg.Pool] = None

CIS_KEYWORDS = [
    "uzbek", "uzbekistan", "o'zbekiston", "ўзбекистон", "toshkent", "ташкент",
    "kazakh", "kazakhstan", "қазақстан", "қозоғистон", "almaty", "astana", "алматы", "астана",
    "russia", "россия", "москва", "moscow", "санкт-петербург", "petersburg",
    "tajik", "tajikistan", "kyrgyz", "kyrgyzstan", "cis", "мдҳ",
    "снг", "visa sponsorship", "relocation", "work permit",
    "driver", "truck", "construction", "welder", "warehouse",
    "picker", "packer", "mechanic",
]

COUNTRY_KEYWORDS: Dict[str, List[str]] = {
    "Uzbekistan": [
        "uzbekistan", "uzbek", "o'zbekiston", "ўзбекистон",
        "tashkent", "toshkent", "ташкент", "samarkand", "самарқанд", "bukhara", "бухоро"
    ],
    "Russia": [
        "russia", "russian", "россия", "moscow", "москва",
        "saint petersburg", "petersburg", "санкт-петербург", "питер",
        "kazan", "казань", "novosibirsk", "новосибирск", "yekaterinburg", "екатеринбург"
    ],
    "Kazakhstan": [
        "kazakhstan", "kazakh", "қазақстан", "қозоғистон",
        "almaty", "алматы", "олмаота", "astana", "астана", "shymkent", "шымкент"
    ],
    "Germany": [
        "germany", "deutschland", "berlin", "munich",
        "münchen", "hamburg", "frankfurt", "cologne", "köln"
    ],
    "Poland": [
        "poland", "polska", "warsaw", "warszawa",
        "krakow", "kraków", "wroclaw", "wrocław"
    ],
    "Czech Republic": ["czech", "czechia", "prague", "praha", "brno"],
    "Lithuania": ["lithuania", "lietuva", "vilnius", "kaunas"],
    "Netherlands": ["netherlands", "nederland", "amsterdam", "rotterdam"],
    "United Kingdom": ["united kingdom", "england", "london", "uk"],
}

COUNTRY_RSS_FEEDS = [
    ("Germany", "arbeitnow_rss", "https://www.arbeitnow.com/jobs/feed"),
]


async def init_db() -> None:
    global _POOL

    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL не настроен")

    if _POOL is None:
        _POOL = await asyncpg.create_pool(
            dsn=DATABASE_URL,
            min_size=1,
            max_size=5
        )

    async with _POOL.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id SERIAL PRIMARY KEY,
                title TEXT NOT NULL,
                company TEXT NOT NULL,
                country TEXT DEFAULT 'Europe',
                location TEXT NOT NULL,
                salary TEXT DEFAULT 'Келишилади',
                job_type TEXT DEFAULT 'Full-time',
                contact TEXT DEFAULT '',
                url TEXT DEFAULT '',
                source TEXT DEFAULT 'parser',
                cis_fit BOOLEAN DEFAULT FALSE,
                cis_note TEXT DEFAULT '',
                status TEXT DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT NOW()
            )
        """)

        migrations = [
            ("country", "TEXT DEFAULT 'Europe'"),
            ("salary", "TEXT DEFAULT 'Келишилади'"),
            ("job_type", "TEXT DEFAULT 'Full-time'"),
            ("contact", "TEXT DEFAULT ''"),
            ("url", "TEXT DEFAULT ''"),
            ("source", "TEXT DEFAULT 'parser'"),
            ("cis_fit", "BOOLEAN DEFAULT FALSE"),
            ("cis_note", "TEXT DEFAULT ''"),
            ("status", "TEXT DEFAULT 'pending'"),
            ("created_at", "TIMESTAMP DEFAULT NOW()"),
        ]

        for column, definition in migrations:
            await conn.execute(
                f"ALTER TABLE jobs ADD COLUMN IF NOT EXISTS {column} {definition}"
            )

        await conn.execute("""
            CREATE INDEX IF NOT EXISTS jobs_status_idx
            ON jobs(status)
        """)

        await conn.execute("""
            CREATE INDEX IF NOT EXISTS jobs_title_location_idx
            ON jobs(title, location)
        """)

    print("[DB] Database initialized successfully")


async def close_db() -> None:
    global _POOL

    if _POOL is not None:
        await _POOL.close()
        _POOL = None


def detect_country(location_text: str) -> str:
    low = (location_text or "").lower()

    for country, words in COUNTRY_KEYWORDS.items():
        if any(word in low for word in words):
            return country

    return "Europe"


def evaluate_cis_fit(
    title: str,
    company: str,
    location: str,
    description: str = ""
) -> Dict[str, Any]:

    blob = f"{title} {company} {location} {description}".lower()
    matched = [kw for kw in CIS_KEYWORDS if kw in blob]

    return {
        "cis_fit": bool(matched),
        "cis_note": (
            "Мос калит сўзлар: " + ", ".join(matched[:3])
            if matched else "Умумий вакансия"
        ),
    }


def clean_text(value: Optional[str]) -> str:
    if not value:
        return ""
    return " ".join(value.split()).strip()


def parse_rss(
    xml_text: str,
    country: str,
    source_name: str,
    limit: int = 15
) -> List[Dict[str, Any]]:

    jobs = []

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return jobs

    items = root.findall(".//item")

    for item in items[:limit]:
        title = clean_text(item.findtext("title"))
        link = clean_text(item.findtext("link"))
        description = clean_text(item.findtext("description"))

        if not title:
            continue

        company = f"{country} Employer"

        if " - " in title:
            parts = title.split(" - ", 1)
            title = parts[0].strip()
            company = parts[1].strip() or company

        jobs.append({
            "title": title,
            "company": company,
            "country": country,
            "location": country,
            "salary": "Келишилади",
            "job_type": "Full-time",
            "contact": "",
            "url": link,
            "source": source_name,
            "description": description[:500],
        })

    if items:
        return jobs

    ns = ""
    if root.tag.startswith("{"):
        ns = root.tag.split("}")[0] + "}"

    entries = root.findall(f".//{ns}entry")

    for entry in entries[:limit]:
        title = clean_text(entry.findtext(f"{ns}title"))
        summary = clean_text(entry.findtext(f"{ns}summary"))
        link = ""

        link_element = entry.find(f"{ns}link")
        if link_element is not None:
            link = clean_text(link_element.attrib.get("href"))

        if not title:
            continue

        jobs.append({
            "title": title,
            "company": f"{country} Employer",
            "country": country,
            "location": country,
            "salary": "Келишилади",
            "job_type": "Full-time",
            "contact": "",
            "url": link,
            "source": source_name,
            "description": summary[:500],
        })

    return jobs


async def fetch_rss(
    client: httpx.AsyncClient,
    per_feed_limit: int = 15
) -> List[Dict[str, Any]]:

    async def fetch_one(country, name, url):
        try:
            response = await client.get(
                url,
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=15
            )
            response.raise_for_status()
            return parse_rss(
                response.text,
                country,
                name,
                per_feed_limit
            )
        except Exception as exc:
            print(f"[RSS warning] {name}: {exc}")
            return []

    results = await asyncio.gather(*[
        fetch_one(country, name, url)
        for country, name, url in COUNTRY_RSS_FEEDS
    ])

    merged = []
    for group in results:
        merged.extend(group)

    return merged


async def fetch_arbeitnow(
    client: httpx.AsyncClient,
    limit: int = 20
) -> List[Dict[str, Any]]:

    results = []

    urls = [
        "https://www.arbeitnow.com/api/job-board-api",
        "https://www.arbeitnow.co.uk/api/job-board-api",
    ]

    for url in urls:
        try:
            response = await client.get(url, timeout=15)
            response.raise_for_status()

            data = response.json().get("data", [])

            for row in data[:limit]:
                title = clean_text(row.get("title"))
                company = clean_text(row.get("company_name")) or "Employer"
                location = clean_text(row.get("location")) or "Europe"

                if not title:
                    continue

                results.append({
                    "title": title,
                    "company": company,
                    "country": detect_country(location),
                    "location": location,
                    "salary": "Келишилади",
                    "job_type": "Full-time",
                    "contact": "",
                    "url": row.get("url", ""),
                    "source": "arbeitnow",
                })

        except Exception as exc:
            print(f"[Arbeitnow warning]: {exc}")

    return results


async def fetch_remoteok(
    client: httpx.AsyncClient,
    limit: int = 20
) -> List[Dict[str, Any]]:

    results = []

    try:
        response = await client.get(
            "https://remoteok.com/api",
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=15
        )
        response.raise_for_status()

        data = response.json()

        if not isinstance(data, list):
            return results

        for row in data:
            if not isinstance(row, dict):
                continue

            title = clean_text(row.get("position"))
            if not title:
                continue

            company = clean_text(row.get("company")) or "Remote Company"
            location = clean_text(row.get("location")) or "Remote"

            salary_min = row.get("salary_min")
            salary_max = row.get("salary_max")

            if salary_min and salary_max:
                salary = f"${salary_min} - ${salary_max}"
            elif salary_max:
                salary = f"Up to ${salary_max}"
            else:
                salary = "Келишилади"

            results.append({
                "title": title,
                "company": company,
                "country": detect_country(location),
                "location": location,
                "salary": salary,
                "job_type": "Remote / Full-time",
                "contact": "",
                "url": row.get("url", ""),
                "source": "remoteok",
            })

            if len(results) >= limit:
                break

    except Exception as exc:
        print(f"[RemoteOK warning]: {exc}")

    return results


async def fetch_jooble(
    client: httpx.AsyncClient,
    limit: int = 15
) -> List[Dict[str, Any]]:

    if not JOOBLE_API_KEY:
        return []

    results = []
    queries = [
        ("driver", "Germany"),
        ("construction", "Poland"),
        ("warehouse", "Netherlands"),
        ("водитель", "Russia"),
        ("рабочий", "Kazakhstan"),
        ("менеджер", "Uzbekistan"),
    ]

    for keywords, country in queries:
        try:
            response = await client.post(
                f"https://jooble.org/api/{JOOBLE_API_KEY}",
                json={
                    "keywords": keywords,
                    "location": country,
                    "page": 1
                },
                timeout=15
            )

            response.raise_for_status()

            jobs = response.json().get("jobs", [])

            for job in jobs[:4]:
                title = clean_text(job.get("title"))

                if not title:
                    continue

                results.append({
                    "title": title,
                    "company": job.get("company") or "Jooble Employer",
                    "country": country,
                    "location": job.get("location") or country,
                    "salary": job.get("salary") or "Келишилади",
                    "job_type": job.get("type") or "Full-time",
                    "contact": "",
                    "url": job.get("link") or "",
                    "source": "jooble",
                })

        except Exception as exc:
            print(f"[Jooble warning]: {exc}")

    return results[:limit]


async def parse_foreign_jobs(
    limit: int = 30
) -> List[Dict[str, Any]]:

    combined = []

    async with httpx.AsyncClient() as client:
        combined.extend(await fetch_arbeitnow(client, limit))
        combined.extend(await fetch_remoteok(client, limit))
        combined.extend(await fetch_jooble(client, limit))
        combined.extend(await fetch_rss(client, limit))

    unique = []
    seen = set()

    for job in combined:
        key = (
            clean_text(job.get("title")).lower(),
            clean_text(job.get("location")).lower()
        )

        if key in seen:
            continue

        seen.add(key)
        unique.append(job)

        if len(unique) >= limit:
            break

    return unique


async def save_jobs(
    jobs: List[Dict[str, Any]],
    status: str = "pending"
) -> None:

    if _POOL is None or not jobs:
        return

    async with _POOL.acquire() as conn:
        for job in jobs:
            title = str(job.get("title", "")).strip()
            location = str(job.get("location", "Europe")).strip()

            if not title:
                continue

            exists = await conn.fetchval("""
                SELECT id FROM jobs
                WHERE LOWER(title) = LOWER($1)
                AND LOWER(location) = LOWER($2)
                LIMIT 1
            """, title, location)

            fit = evaluate_cis_fit(
                title,
                str(job.get("company", "")),
                location,
                str(job.get("description", ""))
            )

            if exists:
                continue

            await conn.execute("""
                INSERT INTO jobs (
                    title, company, country, location,
                    salary, job_type, contact, url, source,
                    cis_fit, cis_note, status
                )
                VALUES (
                    $1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12
                )
            """,
                title,
                str(job.get("company", "Employer")),
                str(job.get("country", "Europe")),
                location,
                str(job.get("salary", "Келишилади")),
                str(job.get("job_type", "Full-time")),
                str(job.get("contact", "")),
                str(job.get("url", "")),
                str(job.get("source", "parser")),
                bool(job.get("cis_fit", fit["cis_fit"])),
                str(job.get("cis_note", fit["cis_note"])),
                status
            )


async def get_jobs(
    search: Optional[str] = None,
    country: Optional[str] = None,
    cis_only: bool = False,
    limit: int = 50,
    status: Optional[str] = "approved"
) -> List[Dict[str, Any]]:

    if _POOL is None:
        return []

    conditions = []
    params = []
    idx = 1

    if status:
        conditions.append(f"status = ${idx}")
        params.append(status)
        idx += 1

    if search:
        conditions.append(
            f"(title ILIKE ${idx} OR company ILIKE ${idx} OR location ILIKE ${idx})"
        )
        params.append(f"%{search}%")
        idx += 1

    if country and country.lower() != "all":
        conditions.append(f"LOWER(country) = LOWER(${idx})")
        params.append(country)
        idx += 1

    if cis_only:
        conditions.append("cis_fit = TRUE")

    where = "WHERE " + " AND ".join(conditions) if conditions else ""

    params.append(limit)

    sql = f"""
        SELECT *
        FROM jobs
        {where}
        ORDER BY id DESC
        LIMIT ${idx}
    """

    async with _POOL.acquire() as conn:
        rows = await conn.fetch(sql, *params)
        return [dict(row) for row in rows]


async def delete_job(job_id: int) -> None:
    if _POOL is None:
        return

    async with _POOL.acquire() as conn:
        await conn.execute("DELETE FROM jobs WHERE id = $1", job_id)


async def approve_job(job_id: int) -> bool:
    if _POOL is None:
        return False

    async with _POOL.acquire() as conn:
        result = await conn.execute("""
            UPDATE jobs
            SET status = 'approved'
            WHERE id = $1 AND status = 'pending'
        """, job_id)

        return result.endswith("1")


async def reject_job(job_id: int) -> bool:
    if _POOL is None:
        return False

    async with _POOL.acquire() as conn:
        result = await conn.execute("""
            DELETE FROM jobs
            WHERE id = $1 AND status = 'pending'
        """, job_id)

        return result.endswith("1")
