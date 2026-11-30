import asyncio
import os
import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple

import asyncpg
import httpx

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
JOOBLE_API_KEY = os.getenv("JOOBLE_API_KEY", "").strip()

_POOL: Optional[asyncpg.Pool] = None

EUROPEAN_COUNTRIES: Dict[str, List[str]] = {
    "Germany": ["germany", "deutschland", "berlin", "munich", "münchen", "hamburg", "frankfurt", "cologne", "köln", "stuttgart"],
    "Poland": ["poland", "polska", "warsaw", "warszawa", "kraków", "krakow", "wrocław", "wroclaw", "gdansk", "gdańsk", "poznan", "poznań"],
    "Czech Republic": ["czech", "czechia", "prague", "praha", "brno", "ostrava"],
    "Lithuania": ["lithuania", "lietuva", "vilnius", "kaunas", "klaipėda", "klaipeda"],
    "Netherlands": ["netherlands", "nederland", "amsterdam", "rotterdam", "the hague", "den haag", "utrecht", "eindhoven"],
    "United Kingdom": ["united kingdom", "uk", "england", "london", "manchester", "birmingham", "scotland", "wales"],
}

CIS_KEYWORDS = [
    "uzbek", "uzbekistan", "kazakh", "kazakhstan", "tajik", "tajikistan",
    "kyrgyz", "kyrgyzstan", "cis", "мдҳ", "снг", "visa sponsorship",
    "relocation", "work permit", "eu blue card", "driver", "truck", "ce",
    "construction", "welder", "warehouse", "picker", "packer", "mechanic",
]

# Польша, Германия ва Литва учун RSS/Atom манбалар рўйхати
# Сиз бу рўйхатга ўзингиз топган янги RSS URL'ларни бемалол қўшаверасиз
COUNTRY_RSS_FEEDS: List[Tuple[str, str, str]] = [
    # (Country, Source Name, RSS/Atom URL)
    ("Germany", "arbeitnow_rss", "https://www.arbeitnow.com/jobs/feed"),
    # Зарурат бўлса, қўшимча RSS манбаларни шу ерга қўшинг:
    # ("Poland", "pracuj_rss", "https://..."),
    # ("Germany", "arbeitsagentur_rss", "https://..."),
    # ("Lithuania", "cvonline_rss", "https://..."),
]


async def init_db() -> None:
    global _POOL
    if not DATABASE_URL:
        print("[DB warning]: DATABASE_URL киритилмаган.")
        return
    if _POOL is None:
        _POOL = await asyncpg.create_pool(dsn=DATABASE_URL, min_size=1, max_size=5)
    async with _POOL.acquire() as conn:
        await conn.execute(
            """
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
                created_at TIMESTAMP DEFAULT NOW()
            );
            """
        )


async def close_db() -> None:
    global _POOL
    if _POOL is not None:
        await _POOL.close()
        _POOL = None


def detect_country(location_text: str) -> str:
    low = (location_text or "").lower()
    for country_name, keywords in EUROPEAN_COUNTRIES.items():
        if any(re.search(rf"\b{re.escape(kw)}\b", low) for kw in keywords):
            return country_name
    return "Europe"


def evaluate_cis_fit(title: str, company: str, location: str, description: str = "") -> Dict[str, Any]:
    blob = f"{title} {company} {location} {description}".lower()
    matched = [kw for kw in CIS_KEYWORDS if kw in blob]
    fit = len(matched) > 0
    note = f"Мос калит сўзлар: {', '.join(matched[:3])}" if fit else "Умумий Европа вакансияси"
    return {"cis_fit": fit, "cis_note": note}


def _clean_text(val: Optional[str]) -> str:
    if not val:
        return ""
    return " ".join(val.split()).strip()


def _parse_rss_or_atom_xml(
    xml_text: str,
    country: str,
    source_name: str,
    limit: int = 15,
) -> List[Dict[str, Any]]:
    """RSS (<item>) ёки Atom (<entry>) XML матнидан вакансияларни ажратиб олади."""
    jobs: List[Dict[str, Any]] = []
    if not xml_text.strip():
        return jobs

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        print(f"[{source_name} XML parse warning]: {exc}")
        return jobs

    # 1. Стандарт RSS 2.0: //item
    items = root.findall(".//item")
    if items:
        for item in items[:limit]:
            title = _clean_text(item.findtext("title"))
            link = _clean_text(item.findtext("link"))
            desc = _clean_text(item.findtext("description"))
            if not title:
                continue

            company = f"{country} Employer"
            location = country
            if " - " in title:
                parts = title.split(" - ", 1)
                title = parts[0].strip()
                company = parts[1].strip() or company

            jobs.append(
                {
                    "title": title,
                    "company": company,
                    "country": country,
                    "location": location,
                    "salary": "Келишилади",
                    "job_type": "Full-time",
                    "contact": "",
                    "url": link,
                    "source": source_name,
                    "description": desc[:500],
                }
            )
        return jobs

    # 2. Atom формат: //{ns}entry
    ns = ""
    if root.tag.startswith("{"):
        ns = root.tag.split("}")[0] + "}"

    entries = root.findall(f".//{ns}entry")
    for entry in entries[:limit]:
        title = _clean_text(entry.findtext(f"{ns}title"))
        summary = _clean_text(entry.findtext(f"{ns}summary")) or _clean_text(entry.findtext(f"{ns}content"))
        link = ""
        link_el = entry.find(f"{ns}link")
        if link_el is not None:
            link = _clean_text(link_el.attrib.get("href")) or _clean_text(link_el.text)

        if not title:
            continue

        jobs.append(
            {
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
            }
        )

    return jobs


async def _fetch_country_rss_jobs(
    client: httpx.AsyncClient,
    per_feed_limit: int = 15,
) -> List[Dict[str, Any]]:
    """COUNTRY_RSS_FEEDS рўйхатидаги барча RSS/Atom манбаларни параллел юклайди."""
    if not COUNTRY_RSS_FEEDS:
        return []

    async def _one(country: str, src_name: str, url: str) -> List[Dict[str, Any]]:
        try:
            resp = await client.get(
                url,
                headers={"User-Agent": "Mozilla/5.0 EuropeJobsBot/1.0"},
                timeout=15.0,
            )
            resp.raise_for_status()
            return _parse_rss_or_atom_xml(resp.text, country=country, source_name=src_name, limit=per_feed_limit)
        except Exception as exc:
            print(f"[{src_name} RSS fetch warning]: {exc}")
            return []

    tasks = [_one(country, src_name, url) for country, src_name, url in COUNTRY_RSS_FEEDS]
    results = await asyncio.gather(*tasks)
    merged: List[Dict[str, Any]] = []
    for chunk in results:
        merged.extend(chunk)
    return merged


async def _fetch_arbeitnow_jobs(client: httpx.AsyncClient, limit: int = 20) -> List[Dict[str, Any]]:
    """Arbeitnow (EU ва UK) API орқали вакансияларни олади."""
    endpoints = [
        ("https://www.arbeitnow.com/api/job-board-api", "arbeitnow"),
        ("https://www.arbeitnow.co.uk/api/job-board-api", "arbeitnow_uk"),
    ]
    results: List[Dict[str, Any]] = []

    for url, src_name in endpoints:
        try:
            resp = await client.get(url, timeout=15.0)
            resp.raise_for_status()
            payload = resp.json()
            items = payload.get("data") or []
            for row in items[:limit]:
                title = str(row.get("title") or "").strip()
                company = str(row.get("company_name") or "Employer").strip()
                loc = str(row.get("location") or "Europe").strip()
                job_url = str(row.get("url") or "").strip()
                if not title:
                    continue
                country = "United Kingdom" if src_name == "arbeitnow_uk" else detect_country(loc)
                results.append(
                    {
                        "title": title,
                        "company": company,
                        "country": country,
                        "location": loc,
                        "salary": "Келишилади",
                        "job_type": "Full-time",
                        "contact": "",
                        "url": job_url,
                        "source": src_name,
                    }
                )
        except Exception as exc:
            print(f"[{src_name} parse warning]: {exc}")

    return results


async def _fetch_remoteok_jobs(client: httpx.AsyncClient, limit: int = 20) -> List[Dict[str, Any]]:
    """RemoteOK API орқали халқаро/масофавий вакансияларни олади."""
    results: List[Dict[str, Any]] = []
    try:
        resp = await client.get(
            "https://remoteok.com/api",
            headers={"User-Agent": "Mozilla/5.0 EuropeJobsBot/1.0"},
            timeout=15.0,
        )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, list):
            return results

        for row in data:
            if not isinstance(row, dict) or not row.get("position"):
                continue
            title = str(row.get("position") or "").strip()
            company = str(row.get("company") or "Remote Company").strip()
            loc = str(row.get("location") or "Europe / Remote").strip()
            job_url = str(row.get("url") or "").strip()

            sal_min = row.get("salary_min")
            sal_max = row.get("salary_max")
            if sal_min and sal_max:
                salary = f"${sal_min} - ${sal_max}"
            elif sal_max:
                salary = f"Up to ${sal_max}"
            else:
                salary = "Келишилади"

            results.append(
                {
                    "title": title,
                    "company": company,
                    "country": detect_country(loc),
                    "location": loc,
                    "salary": salary,
                    "job_type": "Remote / Full-time",
                    "contact": "",
                    "url": job_url,
                    "source": "remoteok",
                }
            )
            if len(results) >= limit:
                break
    except Exception as exc:
        print(f"[remoteok parse warning]: {exc}")

    return results


async def _fetch_jooble_jobs(client: httpx.AsyncClient, limit: int = 15) -> List[Dict[str, Any]]:
    """JOOBLE_API_KEY мавжуд бўлса, Jooble API'дан Европа вакансияларини олади."""
    if not JOOBLE_API_KEY:
        return []
    results: List[Dict[str, Any]] = []
    queries = [
        ("driver", "Germany"),
        ("construction", "Poland"),
        ("warehouse", "Netherlands"),
    ]
    for keywords, country in queries:
        try:
            resp = await client.post(
                f"https://jooble.org/api/{JOOBLE_API_KEY}",
                json={"keywords": keywords, "location": country, "page": 1},
                timeout=15.0,
            )
            resp.raise_for_status()
            jobs = (resp.json() or {}).get("jobs") or []
            for j in jobs[: max(1, limit // len(queries))]:
                title = str(j.get("title") or "").strip()
                if not title:
                    continue
                loc = str(j.get("location") or country).strip()
                results.append(
                    {
                        "title": title,
                        "company": str(j.get("company") or "Jooble Employer").strip(),
                        "country": country,
                        "location": loc,
                        "salary": str(j.get("salary") or "Келишилади").strip() or "Келишилади",
                        "job_type": str(j.get("type") or "Full-time").strip(),
                        "contact": "",
                        "url": str(j.get("link") or "").strip(),
                        "source": "jooble",
                    }
                )
        except Exception as exc:
            print(f"[jooble parse warning]: {exc}")
    return results


async def parse_foreign_jobs(limit: int = 30) -> List[Dict[str, Any]]:
    """Бир нечта Европа ва халқаро манбадан вакансияларни йиғиб, дубликатларни тозалайди."""
    per_source = max(5, limit // 4)
    combined: List[Dict[str, Any]] = []

    async with httpx.AsyncClient() as client:
        combined.extend(await _fetch_arbeitnow_jobs(client, limit=per_source))
        combined.extend(await _fetch_remoteok_jobs(client, limit=per_source))
        combined.extend(await _fetch_jooble_jobs(client, limit=per_source))
        combined.extend(await _fetch_country_rss_jobs(client, per_feed_limit=per_source))

    unique: List[Dict[str, Any]] = []
    seen: set[Tuple[str, str]] = set()
    for item in combined:
        key = (item["title"].strip().lower(), item["location"].strip().lower())
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
        if len(unique) >= limit:
            break

    return unique


async def save_jobs(jobs: List[Dict[str, Any]]) -> None:
    if _POOL is None or not jobs:
        return
    async with _POOL.acquire() as conn:
        for job in jobs:
            fit = evaluate_cis_fit(
                str(job.get("title", "")),
                str(job.get("company", "")),
                str(job.get("location", "")),
                str(job.get("description", "")),
            )
            exists = await conn.fetchval(
                "SELECT id FROM jobs WHERE LOWER(title) = LOWER($1) AND LOWER(location) = LOWER($2) LIMIT 1",
                str(job.get("title", "")),
                str(job.get("location", "")),
            )
            if exists:
                continue
            await conn.execute(
                """
                INSERT INTO jobs (title, company, country, location, salary, job_type, contact, url, source, cis_fit, cis_note)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
                """,
                str(job.get("title", "")),
                str(job.get("company", "Employer")),
                str(job.get("country", "Europe")),
                str(job.get("location", "Europe")),
                str(job.get("salary", "Келишилади")),
                str(job.get("job_type", "Full-time")),
                str(job.get("contact", "")),
                str(job.get("url", "")),
                str(job.get("source", "parser")),
                bool(job.get("cis_fit", fit["cis_fit"])),
                str(job.get("cis_note", fit["cis_note"])),
            )


async def get_jobs(
    search: Optional[str] = None,
    country: Optional[str] = None,
    cis_only: bool = False,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    if _POOL is None:
        return []

    conditions: List[str] = []
    params: List[Any] = []
    idx = 1

    if search and search.strip():
        q = f"%{search.strip()}%"
        conditions.append(f"(title ILIKE ${idx} OR company ILIKE ${idx} OR location ILIKE ${idx})")
        params.append(q)
        idx += 1

    if country and country.strip() and country.strip().lower() != "all":
        conditions.append(f"LOWER(country) = LOWER(${idx})")
        params.append(country.strip())
        idx += 1

    if cis_only:
        conditions.append("cis_fit = TRUE")

    where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    sql = f"""
        SELECT id, title, company, country, location, salary, job_type, contact, url, source, cis_fit, cis_note
        FROM jobs
        {where_sql}
        ORDER BY id DESC
        LIMIT ${idx}
    """
    params.append(limit)

    async with _POOL.acquire() as conn:
        rows = await conn.fetch(sql, *params)
        return [dict(r) for r in rows]
