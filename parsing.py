import asyncio
import json
import os
import re
from typing import Any
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

JOOBLE_API_KEY = os.getenv("JOOBLE_API_KEY", "").strip()
# Ixtiyoriy: davlatlar bo'yicha alohida kalitlar bo'lsa, masalan:
# JOOBLE_API_KEYS_JSON='{"Germany":"key_de","Poland":"key_pl","United Kingdom":"key_uk"}'
JOOBLE_API_KEYS_RAW = os.getenv("JOOBLE_API_KEYS_JSON", "").strip()

EUROPE_COUNTRIES: list[str] = [
    "Germany",
    "Poland",
    "Czech",
    "Lithuania",
    "Netherlands",
    "United Kingdom",
]

JOOBLE_DOMAINS: dict[str, str] = {
    "Germany": "https://de.jooble.org/api/",
    "Poland": "https://pl.jooble.org/api/",
    "Czech": "https://cz.jooble.org/api/",
    "Lithuania": "https://lt.jooble.org/api/",
    "Netherlands": "https://nl.jooble.org/api/",
    "United Kingdom": "https://uk.jooble.org/api/",
}

COUNTRY_KEYWORDS: list[tuple[str, list[str]]] = [
    (
        "Germany",
        [
            "germany", "deutschland", "berlin", "munich", "münchen",
            "hamburg", "frankfurt", "cologne", "köln", "stuttgart",
        ],
    ),
    (
        "Poland",
        [
            "poland", "polska", "warsaw", "warszawa", "krakow", "kraków",
            "wroclaw", "wrocław", "gdansk", "gdańsk", "poznan", "poznań",
        ],
    ),
    (
        "Czech",
        ["czech", "czechia", "česko", "prague", "praha", "brno", "ostrava"],
    ),
    (
        "Lithuania",
        ["lithuania", "lietuva", "vilnius", "kaunas", "klaipeda", "klaipėda"],
    ),
    (
        "Netherlands",
        [
            "netherlands", "nederland", "holland", "amsterdam",
            "rotterdam", "utrecht", "eindhoven", "hague", "den haag",
        ],
    ),
    (
        "United Kingdom",
        [
            "united kingdom", "uk", "britain", "england",
            "london", "manchester", "birmingham", "edinburgh",
        ],
    ),
]

CIS_POSITIVE_PATTERNS: list[str] = [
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

EU_ONLY_BLOCK_PATTERNS: list[str] = [
    r"\beu citizens only\b",
    r"\beea citizens only\b",
    r"\beu passport required\b",
    r"\bonly eu\b",
    r"только граждане ес",
    r"гражданство ес обязательно",
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

# База/хотира буфери (main.py модерация орқали approved қилган эълонлар)
_STORED_JOBS: list[dict[str, Any]] = []


def _get_jooble_key_for_country(country: str) -> str:
    if JOOBLE_API_KEYS_RAW:
        try:
            mapping = json.loads(JOOBLE_API_KEYS_RAW)
            if isinstance(mapping, dict) and mapping.get(country):
                return str(mapping[country]).strip()
        except Exception:
            pass
    return JOOBLE_API_KEY


def detect_country(text: str, fallback: str = "Europe") -> str:
    lowered = (text or "").lower()
    for country, keywords in COUNTRY_KEYWORDS:
        if any(re.search(rf"\b{re.escape(kw)}\b", lowered) for kw in keywords):
            return country
    return fallback


def evaluate_cis_fit(
    title: str, company: str = "", location: str = "", extra: str = ""
) -> tuple[bool, str]:
    text = f"{title} {company} {location} {extra}".lower()
    is_eu_only = any(re.search(p, text) for p in EU_ONLY_BLOCK_PATTERNS)
    matched = [p for p in CIS_POSITIVE_PATTERNS if re.search(p, text)]

    if is_eu_only:
        return False, "⚠️ Фақат ЕИ/ЕИИ фуқароларига (МДҲга мос эмас)"
    if matched:
        return True, "✅ UZ / KZ / TJ / KG ва МДҲ учун мос келиши мумкин"
    return False, "🔍 Текшириш керак (UZ/KZ/TJ/KG ёки виза аниқ эмас)"


def normalize_job(
    *,
    title: str,
    company: str,
    location: str,
    url: str,
    salary: str = "Negotiable",
    contact: str = "",
    country: str | None = None,
    source: str = "",
    extra_text: str = "",
) -> dict[str, Any] | None:
    title = (title or "").strip()
    url = (url or "").strip()
    if not title or not url.startswith(("http://", "https://")):
        return None

    clean_company = (company or source or "Company").strip()
    clean_location = (location or "Europe").strip()
    resolved_country = country or detect_country(f"{title} {clean_location} {source}")
    cis_fit, cis_note = evaluate_cis_fit(
        title, clean_company, clean_location, extra_text
    )

    return {
        "title": title[:200],
        "company": clean_company[:150],
        "country": resolved_country,
        "location": clean_location[:150],
        "salary": (salary or "Negotiable").strip()[:100],
        "contact": (contact or "").strip()[:150],
        "url": url[:500],
        "source": (source or "")[:100],
        "cis_fit": cis_fit,
        "cis_note": cis_note,
    }


async def fetch_jooble(
    client: httpx.AsyncClient,
    keywords: str = "driver OR construction OR warehouse OR welder",
    limit_per_country: int = 5,
    countries: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Pulls Europe vacancies from Jooble REST API."""
    target = countries or EUROPE_COUNTRIES
    jobs: list[dict[str, Any]] = []

    for country in target:
        api_key = _get_jooble_key_for_country(country)
        if not api_key:
            continue

        base_endpoint = JOOBLE_DOMAINS.get(country, "https://jooble.org/api/")
        url = f"{base_endpoint}{api_key}"
        location_query = "Czech Republic" if country == "Czech" else country

        payload: dict[str, Any] = {
            "keywords": keywords,
            "location": location_query,
            "page": 1,
            "ResultOnPage": max(1, min(limit_per_country, 50)),
        }

        try:
            resp = await client.post(
                url,
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()
            for item in (data.get("jobs") or [])[:limit_per_country]:
                job = normalize_job(
                    title=item.get("title", ""),
                    company=item.get("company") or "Jooble Employer",
                    location=item.get("location") or country,
                    url=item.get("link", ""),
                    salary=item.get("salary") or "Negotiable",
                    country=country,
                    source="Jooble",
                    extra_text=item.get("snippet", ""),
                )
                if job:
                    jobs.append(job)
        except Exception:
            continue

    return jobs


async def fetch_arbeitnow(
    client: httpx.AsyncClient, limit: int = 25
) -> list[dict[str, Any]]:
    """Pulls jobs with strong Germany/Europe coverage from Arbeitnow public JSON feed."""
    url = "https://www.arbeitnow.com/api/job-board-api"
    resp = await client.get(url, timeout=15)
    resp.raise_for_status()
    payload = resp.json()

    jobs: list[dict[str, Any]] = []
    for item in payload.get("data", [])[:limit]:
        loc = item.get("location") or ("Remote" if item.get("remote") else "Europe")
        job = normalize_job(
            title=item.get("title", ""),
            company=item.get("company_name", ""),
            location=loc,
            url=item.get("url", ""),
            salary="See listing",
            country=detect_country(
                loc, fallback="Germany" if "germany" in loc.lower() else "Europe"
            ),
            source="Arbeitnow",
            extra_text=item.get("description", ""),
        )
        if job:
            jobs.append(job)
    return jobs


async def fetch_remoteok(
    client: httpx.AsyncClient, limit: int = 25
) -> list[dict[str, Any]]:
    """Pulls international/remote roles from RemoteOK public JSON feed."""
    url = "https://remoteok.com/api"
    resp = await client.get(url, timeout=15)
    resp.raise_for_status()
    rows = resp.json()

    jobs: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict) or not item.get("position"):
            continue
        loc = item.get("location") or "Worldwide / Europe"
        sal_min = item.get("salary_min")
        sal_max = item.get("salary_max")
        if sal_min and sal_max:
            salary = f"${sal_min:,} - ${sal_max:,}"
        else:
            salary = "Negotiable"

        job = normalize_job(
            title=item.get("position", ""),
            company=item.get("company", ""),
            location=loc,
            url=item.get("url") or item.get("apply_url") or "",
            salary=salary,
            country=detect_country(loc, fallback="Europe"),
            source="RemoteOK",
            extra_text=" ".join(item.get("tags") or []),
        )
        if job:
            jobs.append(job)
        if len(jobs) >= limit:
            break
    return jobs


async def fetch_rss_feed(
    client: httpx.AsyncClient,
    feed_url: str,
    default_country: str,
    source_name: str,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Generic async RSS/Atom parser for country or niche job feeds."""
    resp = await client.get(feed_url, timeout=15)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "xml")

    entries = soup.find_all(["item", "entry"])[:limit]
    jobs: list[dict[str, Any]] = []
    for entry in entries:
        title_el = entry.find("title")
        link_el = entry.find("link")
        desc_el = entry.find(["description", "summary", "content"])

        title = title_el.get_text(" ", strip=True) if title_el else ""
        link = ""
        if link_el:
            link = (link_el.get("href") or link_el.get_text(strip=True) or "").strip()

        summary_text = desc_el.get_text(" ", strip=True) if desc_el else ""
        detected = detect_country(f"{title} {summary_text}", fallback=default_country)

        job = normalize_job(
            title=title,
            company=source_name,
            location=detected,
            url=urljoin(feed_url, link) if link else "",
            salary="See listing",
            country=detected,
            source=source_name,
            extra_text=summary_text,
        )
        if job:
            jobs.append(job)
    return jobs


async def fetch_html_links(
    client: httpx.AsyncClient,
    page_url: str,
    link_selector: str,
    default_country: str,
    source_name: str,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Generic async HTML parser for job listing pages using a CSS selector."""
    resp = await client.get(page_url, timeout=15)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    anchors = soup.select(link_selector)[:limit]
    jobs: list[dict[str, Any]] = []
    for a in anchors:
        title = a.get_text(" ", strip=True)
        href = (a.get("href") or "").strip()
        full_url = urljoin(page_url, href) if href else ""
        detected = detect_country(title, fallback=default_country)

        job = normalize_job(
            title=title,
            company=source_name,
            location=detected,
            url=full_url,
            salary="See listing",
            country=detected,
            source=source_name,
        )
        if job:
            jobs.append(job)
    return jobs


RSS_SOURCES: list[dict[str, str]] = [
    # {"url": "https://example.de/jobs.rss", "country": "Germany", "source": "DE Feed"},
]


async def collect_all_jobs(
    countries: list[str] | None = None,
    limit_per_source: int = 25,
) -> list[dict[str, Any]]:
    """Runs all job fetchers concurrently, deduplicates by URL, and filters by country if given."""
    limits = httpx.Limits(max_keepalive_connections=10, max_connections=20)
    async with httpx.AsyncClient(
        headers=HEADERS, follow_redirects=True, limits=limits
    ) as client:
        jooble_countries = [c for c in (countries or EUROPE_COUNTRIES) if c != "Europe"]
        tasks = [
            fetch_jooble(
                client,
                limit_per_country=max(3, limit_per_source // max(1, len(jooble_countries))),
                countries=jooble_countries,
            ),
            fetch_arbeitnow(client, limit=limit_per_source),
            fetch_remoteok(client, limit=limit_per_source),
        ]
        for src in RSS_SOURCES:
            tasks.append(
                fetch_rss_feed(
                    client,
                    feed_url=src["url"],
                    default_country=src["country"],
                    source_name=src["source"],
                    limit=limit_per_source,
                )
            )

        results = await asyncio.gather(*tasks, return_exceptions=True)

    seen_urls: set[str] = set()
    all_jobs: list[dict[str, Any]] = []
    allowed = {c.lower() for c in countries} if countries else None

    for res in results:
        if isinstance(res, Exception):
            continue
        for job in res:
            if job["url"] in seen_urls:
                continue
            if allowed and job["country"].lower() not in allowed:
                continue
            seen_urls.add(job["url"])
            all_jobs.append(job)

    return all_jobs


async def init_db() -> None:
    return None


async def close_db() -> None:
    return None


async def save_jobs(jobs: list[dict[str, Any]]) -> int:
    existing = {str(j.get("url", "")).strip() for j in _STORED_JOBS if j.get("url")}
    added = 0
    for j in jobs:
        u = str(j.get("url", "")).strip()
        if u and u in existing:
            continue
        item = dict(j)
        if "cis_fit" not in item:
            fit, note = evaluate_cis_fit(
                item.get("title", ""),
                item.get("company", ""),
                item.get("location", ""),
            )
            item["cis_fit"] = fit
            item["cis_note"] = note
        _STORED_JOBS.insert(0, item)
        if u:
            existing.add(u)
        added += 1
    return added


async def get_jobs(
    search: str | None = None,
    country: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    items = list(_STORED_JOBS)
    if country and country.lower() != "all":
        c_low = country.lower()
        items = [j for j in items if c_low in str(j.get("country", "")).lower()]
    if search:
        s_low = search.lower()
        items = [
            j
            for j in items
            if s_low in str(j.get("title", "")).lower()
            or s_low in str(j.get("company", "")).lower()
            or s_low in str(j.get("location", "")).lower()
        ]
    return items[:limit]


async def parse_foreign_jobs(limit: int = 30) -> list[dict[str, Any]]:
    target_countries = [
        "Germany", "Poland", "Czech", "Lithuania",
        "Netherlands", "United Kingdom", "Europe",
    ]
    per_source = max(5, limit // 2)
    return await collect_all_jobs(countries=target_countries, limit_per_source=per_source)


if __name__ == "__main__":
    target_countries = [
        "Germany", "Poland", "Czech", "Lithuania",
        "Netherlands", "United Kingdom", "Europe",
    ]
    found_jobs = asyncio.run(collect_all_jobs(countries=target_countries, limit_per_source=15))
    print(f"Топилган вакансиялар сони: {len(found_jobs)}")
    for j in found_jobs[:10]:
        print(f"[{j['country']} | {j['source']} | CIS={j['cis_fit']}] {j['title']} — {j['company']} ({j['url']})")
