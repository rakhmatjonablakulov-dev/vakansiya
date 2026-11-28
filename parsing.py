import asyncio
import re
from typing import Any
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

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

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


def detect_country(text: str, fallback: str = "Europe") -> str:
    lowered = (text or "").lower()
    for country, keywords in COUNTRY_KEYWORDS:
        if any(re.search(rf"\b{re.escape(kw)}\b", lowered) for kw in keywords):
            return country
    return fallback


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
) -> dict[str, str] | None:
    title = (title or "").strip()
    url = (url or "").strip()
    if not title or not url.startswith(("http://", "https://")):
        return None

    clean_company = (company or source or "Company").strip()
    clean_location = (location or "Europe").strip()
    resolved_country = country or detect_country(f"{title} {clean_location} {source}")

    return {
        "title": title[:200],
        "company": clean_company[:150],
        "country": resolved_country,
        "location": clean_location[:150],
        "salary": (salary or "Negotiable").strip()[:100],
        "contact": (contact or "").strip()[:150],
        "url": url[:500],
        "source": (source or "")[:100],
    }


async def fetch_arbeitnow(
    client: httpx.AsyncClient, limit: int = 25
) -> list[dict[str, str]]:
    """Pulls jobs with strong Germany/Europe coverage from Arbeitnow public JSON feed."""
    url = "https://www.arbeitnow.com/api/job-board-api"
    resp = await client.get(url, timeout=15)
    resp.raise_for_status()
    payload = resp.json()

    jobs: list[dict[str, str]] = []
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
        )
        if job:
            jobs.append(job)
    return jobs


async def fetch_remoteok(
    client: httpx.AsyncClient, limit: int = 25
) -> list[dict[str, str]]:
    """Pulls international/remote roles from RemoteOK public JSON feed."""
    url = "https://remoteok.com/api"
    resp = await client.get(url, timeout=15)
    resp.raise_for_status()
    rows = resp.json()

    jobs: list[dict[str, str]] = []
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
) -> list[dict[str, str]]:
    """Generic async RSS/Atom parser for country or niche job feeds."""
    resp = await client.get(feed_url, timeout=15)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "xml")

    entries = soup.find_all(["item", "entry"])[:limit]
    jobs: list[dict[str, str]] = []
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
) -> list[dict[str, str]]:
    """Generic async HTML parser for job listing pages using a CSS selector."""
    resp = await client.get(page_url, timeout=15)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    anchors = soup.select(link_selector)[:limit]
    jobs: list[dict[str, str]] = []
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


# Мўлжалдаги давлатлар (Германия, Польша, Чехия, Литва, Нидерландия ва бошқалар) учун
# ҳақиқий RSS/JSON/HTML манбаларингизни шу рўйхатга қўшинг:
RSS_SOURCES: list[dict[str, str]] = [
    # Мисол:
    # {"url": "https://example.de/jobs.rss", "country": "Germany", "source": "DE Feed"},
    # {"url": "https://example.pl/jobs.rss", "country": "Poland", "source": "PL Feed"},
    # {"url": "https://example.cz/jobs.rss", "country": "Czech", "source": "CZ Feed"},
    # {"url": "https://example.lt/jobs.rss", "country": "Lithuania", "source": "LT Feed"},
    # {"url": "https://example.nl/jobs.rss", "country": "Netherlands", "source": "NL Feed"},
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
        tasks = [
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
            # Манба вақтинча ишламаса ёки тармоқ хатоси бўлса, қолганларини тўхтатмайди
            continue
        for job in res:
            if job["url"] in seen_urls:
                continue
            if allowed and job["country"].lower() not in allowed:
                continue
            seen_urls.add(job["url"])
            all_jobs.append(job)

    return all_jobs


if __name__ == "__main__":
    target_countries = ["Germany", "Poland", "Czech", "Lithuania", "Netherlands", "Europe"]
    found_jobs = asyncio.run(collect_all_jobs(countries=target_countries, limit_per_source=15))
    print(f"Топилган вакансиялар сони: {len(found_jobs)}")
    for j in found_jobs[:10]:
        print(f"[{j['country']}] {j['title']} — {j['company']} ({j['url']})")
