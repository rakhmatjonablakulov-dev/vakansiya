import asyncio
import base64
import os
from typing import Any, Dict, List, Optional

import asyncpg
import httpx

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
JOOBLE_API_KEY = os.getenv("JOOBLE_API_KEY", "").strip()

_POOL: Optional[asyncpg.Pool] = None

CATEGORY_KEYWORDS: Dict[str, List[str]] = {
    "construction": [
        "construction", "builder", "bricklayer", "mason", "rebar", "carpenter",
        "roofer", "plasterer", "scaffolder", "site worker", "handyman", "welder",
        "bau", "bauhelfer", "maurer", "zimmerer", "dachdecker", "trockenbau", "schweißer",
        "стройка", "строитель", "каменщик", "арматурщик", "монтажник", "сварщик", "бетонщик",
        "қурилиш", "қурувчи", "уста", "ғишт терувчи", "пайвандчи",
    ],
    "driver": [
        "driver", "truck", "lorry", "hgv", "lgv", "van driver", "delivery",
        "courier", "chauffeur", "forklift", "ce", "c+e", "code 95", "код 95",
        "fahrer", "lkw", "kraftfahrer", "auslieferungsfahrer", "staplerfahrer",
        "водитель", "дальнобойщик", "курьер", "экспедитор", "погрузчик", "категории с", "категории е",
        "ҳайдовчи", "юк машинаси", "курьер",
    ],
    "electrician": [
        "electrician", "electrical", "wireman", "cable", "linesman",
        "elektriker", "elektroniker", "elektroinstallateur", "strom",
        "электрик", "электромонтажник", "энергетик",
        "электр", "монтажчи",
    ],
    "agriculture": [
        "farm", "farmer", "farming", "agriculture", "agricultural",
        "harvest", "horticulture", "greenhouse", "livestock", "cattle", "poultry",
        "landwirt", "landwirtschaft", "erntehelfer", "tierpfleger", "gartenbau",
        "фермер", "фермерское", "сельское хозяйство", "агро", "животновод",
        "сбор урожая", "теплица",
        "фермер хўжалиги", "чорва", "иссиқхона", "ҳосил",
    ],
}

THIRD_COUNTRY_SPONSOR_KEYWORDS = [
    "uzbek", "uzbekistan", "o'zbekiston", "ўзбекистон", "toshkent", "ташкент",
    "kazakh", "kazakhstan", "қазақстан", "қозоғистон", "almaty", "astana",
    "russia", "россия", "москва", "tajik", "kyrgyz", "cis", "мдҳ", "снг",
    "third country", "third-country", "third country nationals", "non-eu", "no eu passport",
    "drittstaatsangehörige", "drittstaaten", "ohne eu", "arbeitserlaubnis",
    "visa sponsorship", "visa sponsor", "sponsorship", "relocation",
    "work permit", "residence permit", "blue card", "eu work permit",
    "westbalkanregelung", "chancenkarte", "fachkräfteeinwanderungsgesetz",
    "visa provided", "employment visa", "iqama", "e-9", "e-7", "tokutei ginou",
    "specified skilled worker", "accommodation provided", "free accommodation",
    "оформление документов", "рабочая виза", "приглашение", "воеводское",
    "освядчение", "внж", "жилье бесплатно", "проживание", "вахта", "патент",
]

COUNTRY_KEYWORDS: Dict[str, List[str]] = {
    "South Korea": ["south korea", "korea", "seoul", "busan", "incheon", "южная корея", "корея", "сеул"],
    "Japan": ["japan", "tokyo", "osaka", "nagoya", "япония", "токио"],
    "UAE": ["uae", "united arab emirates", "dubai", "abu dhabi", "sharjah", "оаэ", "дубай"],
    "Saudi Arabia": ["saudi arabia", "riyadh", "jeddah", "dammam", "саудовская аравия", "эр-рияд"],
    "Qatar": ["qatar", "doha", "катар", "доха"],
    "Turkey": ["turkey", "türkiye", "istanbul", "ankara", "antalya", "турция", "стамбул"],
    "Uzbekistan": ["uzbekistan", "uzbek", "tashkent", "toshkent", "ташкент", "samarkand", "bukhara"],
    "Russia": ["russia", "россия", "moscow", "москва", "saint petersburg", "санкт-петербург", "kazan"],
    "Kazakhstan": ["kazakhstan", "almaty", "алматы", "astana", "астана", "shymkent"],
    "Germany": ["germany", "deutschland", "berlin", "munich", "münchen", "hamburg", "frankfurt", "köln"],
    "Poland": ["poland", "polska", "warsaw", "warszawa", "krakow", "kraków", "wroclaw", "wrocław"],
    "Czech Republic": ["czech", "czechia", "prague", "praha", "brno"],
    "Lithuania": ["lithuania", "lietuva", "vilnius", "kaunas"],
    "Latvia": ["latvia", "latvija", "riga"],
    "Netherlands": ["netherlands", "nederland", "amsterdam", "rotterdam"],
    "United Kingdom": ["united kingdom", "england", "london", "uk"],
}

JOOBLE_REGIONAL_HOSTS: Dict[str, str] = {
    "Germany": "de.jooble.org",
    "Poland": "pl.jooble.org",
    "Czech Republic": "cz.jooble.org",
    "Netherlands": "nl.jooble.org",
    "United Kingdom": "uk.jooble.org",
    "UAE": "ae.jooble.org",
    "Saudi Arabia": "sa.jooble.org",
    "South Korea": "kr.jooble.org",
    "Kazakhstan": "kz.jooble.org",
    "Uzbekistan": "uz.jooble.org",
}


async def init_db() -> None:
    global _POOL

    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL не настроен")

    if _POOL is None:
        _POOL = await asyncpg.create_pool(
            dsn=DATABASE_URL,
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
                location TEXT NOT NULL,
                salary TEXT DEFAULT 'Келишилади',
                job_type TEXT DEFAULT 'Full-time',
                category TEXT DEFAULT '',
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
            ("category", "TEXT DEFAULT ''"),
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

        await conn.execute("CREATE INDEX IF NOT EXISTS jobs_status_idx ON jobs(status)")
        await conn.execute("CREATE INDEX IF NOT EXISTS jobs_title_location_idx ON jobs(title, location)")

    print("[DB] Database initialized successfully")


async def close_db() -> None:
    global _POOL
    if _POOL is not None:
        await _POOL.close()
        _POOL = None


def clean_text(value: Optional[str]) -> str:
    if not value:
        return ""
    return " ".join(value.split()).strip()


def detect_country(location_text: str) -> str:
    low = (location_text or "").lower()
    for country, words in COUNTRY_KEYWORDS.items():
        if any(word in low for word in words):
            return country
    return "Europe / Asia"


def detect_job_category(
    title: str,
    company: str = "",
    location: str = "",
    description: str = "",
) -> Optional[str]:
    blob = f"{title} {company} {location} {description}".lower()
    for category, keywords in CATEGORY_KEYWORDS.items():
        if any(kw in blob for kw in keywords):
            return category
    return None


def evaluate_third_country_fit(
    title: str,
    company: str,
    location: str,
    description: str = "",
) -> Dict[str, Any]:
    blob = f"{title} {company} {location} {description}".lower()
    matched = [kw for kw in THIRD_COUNTRY_SPONSOR_KEYWORDS if kw in blob]

    return {
        "cis_fit": bool(matched),
        "cis_note": (
            "Виза / 3-стран / МДҲ: " + ", ".join(matched[:3])
            if matched else "Умумий вакансия (виза шартларини аниқлаштириш керак)"
        ),
    }


def evaluate_cis_fit(
    title: str,
    company: str,
    location: str,
    description: str = "",
) -> Dict[str, Any]:
    return evaluate_third_country_fit(title, company, location, description)


async def _fetch_arbeitsagentur_details(client: httpx.AsyncClient, refnr: str) -> str:
    if not refnr:
        return ""
    try:
        encoded = base64.b64encode(refnr.encode("utf-8")).decode("utf-8")
        url = f"https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v4/jobdetails/{encoded}"
        resp = await client.get(
            url,
            headers={"X-API-Key": "jobboerse-jobsuche", "User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
        if resp.status_code == 200:
            data = resp.json()
            return clean_text(data.get("stellenangebotsBeschreibung", ""))
    except Exception:
        pass
    return ""


async def fetch_arbeitsagentur(client: httpx.AsyncClient, limit: int = 20) -> List[Dict[str, Any]]:
    url = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v4/jobs"
    headers = {
        "X-API-Key": "jobboerse-jobsuche",
        "User-Agent": "Mozilla/5.0",
    }
    queries = ["Bauhelfer", "LKW Fahrer", "Elektriker", "Landwirt"]
    results: List[Dict[str, Any]] = []
    per_query = max(3, (limit + len(queries) - 1) // len(queries))

    for keyword in queries:
        try:
            response = await client.get(
                url,
                headers=headers,
                params={
                    "was": keyword,
                    "angebotsart": 1,
                    "page": 1,
                    "size": per_query,
                    "veroeffentlichtseit": 7,
                },
                timeout=15,
            )
            response.raise_for_status()
            data = response.json()

            for row in data.get("stellenangebote", [])[:per_query]:
                if not isinstance(row, dict):
                    continue

                title = clean_text(row.get("titel") or row.get("beruf"))
                if not title:
                    continue

                company = clean_text(row.get("arbeitgeber")) or "Germany Employer"
                arbeitsort = row.get("arbeitsort") or {}
                city = clean_text(arbeitsort.get("ort"))
                location = f"{city}, Germany" if city else "Germany"
                refnr = clean_text(row.get("refnr"))
                job_url = f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{refnr}" if refnr else ""

                full_desc = await _fetch_arbeitsagentur_details(client, refnr)
                description = full_desc[:800] if full_desc else f"Germany Arbeitsagentur ({keyword}) {location}"

                results.append({
                    "title": title,
                    "company": company,
                    "country": "Germany",
                    "location": location,
                    "salary": "Келишилади",
                    "job_type": "Full-time",
                    "contact": "",
                    "url": job_url,
                    "source": "arbeitsagentur",
                    "description": description,
                })

                if len(results) >= limit:
                    return results
        except Exception as exc:
            print(f"[Arbeitsagentur warning] {keyword}: {exc}")

    return results[:limit]


async def fetch_arbeitnow(client: httpx.AsyncClient, limit: int = 20) -> List[Dict[str, Any]]:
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
                tags = " ".join(row.get("tags") or [])
                visa = "visa sponsorship" if row.get("visa_sponsorship") else ""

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
                    "description": f"{tags} {visa} {clean_text(row.get('description', ''))[:400]}".strip(),
                })
        except Exception as exc:
            print(f"[Arbeitnow warning]: {exc}")

    return results


async def fetch_jooble(client: httpx.AsyncClient, limit: int = 25) -> List[Dict[str, Any]]:
    if not JOOBLE_API_KEY:
        return []

    results = []
    queries = [
        ("construction visa", "Germany"),
        ("truck driver code 95", "Poland"),
        ("electrician", "Czech Republic"),
        ("greenhouse farm", "Netherlands"),
        ("construction worker visa", "UAE"),
        ("driver visa", "Saudi Arabia"),
        ("factory worker", "South Korea"),
        ("строитель", "Kazakhstan"),
    ]

    for keywords, country in queries:
        host = JOOBLE_REGIONAL_HOSTS.get(country, "jooble.org")
        try:
            response = await client.post(
                f"https://{host}/api/{JOOBLE_API_KEY}",
                json={
                    "keywords": keywords,
                    "location": country,
                    "page": 1,
                },
                timeout=15,
            )
            response.raise_for_status()
            jobs = response.json().get("jobs", [])

            for job in jobs[:4]:
                title = clean_text(job.get("title"))
                if not title:
                    continue

                results.append({
                    "title": title,
                    "company": clean_text(job.get("company")) or f"{country} Employer",
                    "country": country,
                    "location": clean_text(job.get("location")) or country,
                    "salary": clean_text(job.get("salary")) or "Келишилади",
                    "job_type": clean_text(job.get("type")) or "Full-time",
                    "contact": "",
                    "url": job.get("link") or "",
                    "source": f"jooble_{host}",
                    "description": clean_text(job.get("snippet"))[:500],
                })
        except Exception as exc:
            print(f"[Jooble warning] {country}: {exc}")

    return results[:limit]


async def parse_foreign_jobs(
    limit: int = 30,
    only_cis_or_sponsor: bool = False,
) -> List[Dict[str, Any]]:
    async with httpx.AsyncClient() as client:
        batches = await asyncio.gather(
            fetch_arbeitsagentur(client, limit),
            fetch_arbeitnow(client, limit),
            fetch_jooble(client, limit),
            return_exceptions=True,
        )

    combined = []
    for batch in batches:
        if isinstance(batch, list):
            combined.extend(batch)

    unique = []
    seen = set()

    for job in combined:
        title = clean_text(job.get("title"))
        company = clean_text(job.get("company"))
        location = clean_text(job.get("location"))
        description = clean_text(job.get("description"))

        category = detect_job_category(title, company, location, description)
        if not category:
            continue

        fit = evaluate_third_country_fit(title, company, location, description)
        if only_cis_or_sponsor and not fit["cis_fit"]:
            continue

        job["category"] = category
        job["cis_fit"] = fit["cis_fit"]
        job["cis_note"] = fit["cis_note"]

        key = (title.lower(), location.lower())
        if key in seen:
            continue

        seen.add(key)
        unique.append(job)

        if len(unique) >= limit:
            break

    return unique


async def save_jobs(jobs: List[Dict[str, Any]], status: str = "pending") -> None:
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

            if exists:
                continue

            fit = evaluate_third_country_fit(
                title,
                str(job.get("company", "")),
                location,
                str(job.get("description", "")),
            )

            category = str(job.get("category") or detect_job_category(
                title,
                str(job.get("company", "")),
                location,
                str(job.get("description", "")),
            ) or "")

            await conn.execute("""
                INSERT INTO jobs (
                    title, company, country, location,
                    salary, job_type, category, contact, url, source,
                    cis_fit, cis_note, status
                )
                VALUES (
                    $1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13
                )
            """,
                title,
                str(job.get("company", "Employer")),
                str(job.get("country", "Europe")),
                location,
                str(job.get("salary", "Келишилади")),
                str(job.get("job_type", "Full-time")),
                category,
                str(job.get("contact", "")),
                str(job.get("url", "")),
                str(job.get("source", "parser")),
                bool(job.get("cis_fit", fit["cis_fit"])),
                str(job.get("cis_note", fit["cis_note"])),
                status,
            )


async def get_jobs(
    search: Optional[str] = None,
    country: Optional[str] = None,
    cis_only: bool = False,
    category: Optional[str] = None,
    limit: int = 50,
    status: Optional[str] = "approved",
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

    if category and category.lower() != "all":
        conditions.append(f"LOWER(category) = LOWER(${idx})")
        params.append(category)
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
