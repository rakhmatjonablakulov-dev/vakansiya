import asyncio
import base64
import os
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional

import asyncpg
import httpx

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
# Для Jooble лучше хранить ключи по регионам или использовать мультирегиональный словарь:
# Пример: JOOBLE_KEYS = {"de": "key1", "pl": "key2", "ae": "key3"}
JOOBLE_API_KEY = os.getenv("JOOBLE_API_KEY", "").strip()

_POOL: Optional[asyncpg.Pool] = None

# 1. Ключевые слова по 4 основным сферам (EN, DE, RU, UZ, KO/AR транслит)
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

# 2. Маркеры для граждан Узбекистана, СНГ и "третьих стран" (Non-EU / Visa Sponsorship)
THIRD_COUNTRY_SPONSOR_KEYWORDS = [
    # Узбекистан и СНГ
    "uzbek", "uzbekistan", "o'zbekiston", "ўзбекистон", "toshkent", "ташкент",
    "kazakh", "kazakhstan", "қазақстан", "қозоғистон", "almaty", "astana",
    "russia", "россия", "москва", "tajik", "kyrgyz", "cis", "мдҳ", "снг",
    # Третьи страны (Европа)
    "third country", "third-country", "third country nationals", "non-eu", "no eu passport",
    "drittstaatsangehörige", "drittstaaten", "ohne eu", "arbeitserlaubnis",
    "visa sponsorship", "visa sponsor", "sponsorship", "relocation",
    "work permit", "residence permit", "blue card", "eu work permit",
    "westbalkanregelung", "chancenkarte", "fachkräfteeinwanderungsgesetz",
    # Азия и Ближний Восток
    "visa provided", "employment visa", "iqama", "e-9", "e-7", "tokutei ginou",
    "specified skilled worker", "accommodation provided", "free accommodation",
    # Русскоязычные маркеры легального найма
    "оформление документов", "рабочая виза", "приглашение", "воеводское",
    "освядчение", "внж", "жилье бесплатно", "проживание", "вахта", "патент",
]

# 3. Страны Европы, СНГ и Азии
COUNTRY_KEYWORDS: Dict[str, List[str]] = {
    # Азия и Ближний Восток
    "South Korea": ["south korea", "korea", "seoul", "busan", "incheon", "южная корея", "корея", "сеул"],
    "Japan": ["japan", "tokyo", "osaka", "nagoya", "япония", "токио"],
    "UAE": ["uae", "united arab emirates", "dubai", "abu dhabi", "sharjah", "оаэ", "дубай"],
    "Saudi Arabia": ["saudi arabia", "riyadh", "jeddah", "dammam", "саудовская аравия", "эр-рияд"],
    "Qatar": ["qatar", "doha", "катар", "доха"],
    "Turkey": ["turkey", "türkiye", "istanbul", "ankara", "antalya", "турция", "стамбул"],
    # СНГ
    "Uzbekistan": ["uzbekistan", "uzbek", "tashkent", "toshkent", "ташкент", "samarkand", "bukhara"],
    "Russia": ["russia", "россия", "moscow", "москва", "saint petersburg", "санкт-петербург", "kazan"],
    "Kazakhstan": ["kazakhstan", "almaty", "алматы", "astana", "астана", "shymkent"],
    # Европа
    "Germany": ["germany", "deutschland", "berlin", "munich", "münchen", "hamburg", "frankfurt", "köln"],
    "Poland": ["poland", "polska", "warsaw", "warszawa", "krakow", "kraków", "wroclaw", "wrocław"],
    "Czech Republic": ["czech", "czechia", "prague", "praha", "brno"],
    "Lithuania": ["lithuania", "lietuva", "vilnius", "kaunas"],
    "Latvia": ["latvia", "latvija", "riga"],
    "Netherlands": ["netherlands", "nederland", "amsterdam", "rotterdam"],
    "United Kingdom": ["united kingdom", "england", "london", "uk"],
}

# Региональные домены Jooble (в зависимости от того, под какую страну выдан ключ)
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

COUNTRY_RSS_FEEDS = [
    ("Germany", "arbeitnow_rss", "https://www.arbeitnow.com/jobs/feed"),
    # Можно добавить RSS европейских и азиатских джоб-бордов
]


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
    description: str = ""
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
    description: str = ""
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


async def _fetch_arbeitsagentur_details(client: httpx.AsyncClient, refnr: str) -> str:
    """Получает полное описание немецкой вакансии для поиска условий визы/иностранцев."""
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


async def fetch_arbeitsagentur(
    client: httpx.AsyncClient,
    limit: int = 20
) -> List[Dict[str, Any]]:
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

                # Подгружаем описание, чтобы проверить упоминания визы / Drittstaaten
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


async def fetch_jooble(
    client: httpx.AsyncClient,
    limit: int = 25
) -> List[Dict[str, Any]]:
    if not JOOBLE_API_KEY:
        return []

    results = []
    # Запросы по Европе, Азии и СНГ с акцентом на визу / иностранцев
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
    only_third_country_or_sponsor: bool = False
) -> List[Dict[str, Any]]:
    async with httpx.AsyncClient() as client:
        # Запускаем все источники одновременно, а не по очереди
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

        # 1. Фильтрация по 4 рабочим профессиям
        category = detect_job_category(title, company, location, description)
        if not category:
            continue

        # 2. Проверка доступности для граждан Узбекистана / 3-х стран
        fit = evaluate_third_country_fit(title, company, location, description)
        if only_third_country_or_sponsor and not fit["cis_fit"]:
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
