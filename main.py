import asyncio
import os
import re
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

import aiohttp
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

from parsing import close_db, get_jobs, init_db, parse_foreign_jobs, save_jobs

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
WEBAPP_URL = os.getenv("WEBAPP_URL", "")

# Monetag созламалари (12375500 / show_12375500)
MONETAG_ZONE_ID = os.getenv("MONETAG_ZONE_ID", "12375500").strip()
MONETAG_SDK_NAME = os.getenv("MONETAG_SDK_NAME", f"show_{MONETAG_ZONE_ID}").strip()
MONETAG_SCRIPT_SRC = os.getenv("MONETAG_SCRIPT_SRC", "//libtl.com/sdk.js").strip()

JOOBLE_API_KEY = os.getenv("JOOBLE_API_KEY", "").strip()

ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}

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

# Модерация ва тасдиқланган эълонлар рўйхати
PENDING_JOBS: List[Dict[str, Any]] = []
APPROVED_JOBS: List[Dict[str, Any]] = []
_NEXT_JOB_ID = 1


def _next_id() -> int:
    global _NEXT_JOB_ID
    val = _NEXT_JOB_ID
    _NEXT_JOB_ID += 1
    return val


def is_admin(x_admin_id: Optional[str]) -> bool:
    if not x_admin_id or not ADMIN_IDS:
        return False
    try:
        return int(x_admin_id.strip()) in ADMIN_IDS
    except ValueError:
        return False


def evaluate_cis_fit(
    title: str, company: str = "", location: str = "", extra: str = ""
) -> Dict[str, Any]:
    text = f"{title} {company} {location} {extra}".lower()
    is_eu_only = any(re.search(p, text) for p in EU_ONLY_BLOCK_PATTERNS)
    matched = [p for p in CIS_POSITIVE_PATTERNS if re.search(p, text)]

    if is_eu_only:
        return {
            "cis_fit": False,
            "cis_note": "⚠️ Фақат ЕИ/ЕИИ фуқароларига (МДҲга мос эмас)",
        }
    if matched:
        return {
            "cis_fit": True,
            "cis_note": "✅ UZ / KZ / TJ / KG ва МДҲ учун мос келиши мумкин",
        }
    return {
        "cis_fit": False,
        "cis_note": "🔍 Текшириш керак (UZ/KZ/TJ/KG ёки виза аниқ эмас)",
    }


def _normalize_to_moderation_item(item: Dict[str, Any], default_source: str) -> Dict[str, Any]:
    title = str(item.get("title") or "No title").strip()
    company = str(item.get("company") or "Employer").strip()
    country = str(item.get("country") or "Europe").strip()
    location = str(item.get("location") or country).strip()
    salary = str(item.get("salary") or "Келишилади").strip()
    job_type = str(item.get("job_type") or "Full-time").strip()
    contact = str(item.get("contact") or "").strip()
    url = str(item.get("url") or "").strip()
    source = str(item.get("source") or default_source).strip()
    snippet = str(item.get("snippet") or "").strip()

    fit = evaluate_cis_fit(title, company, location, snippet)
    return {
        "id": _next_id(),
        "title": title,
        "company": company,
        "country": country,
        "location": location,
        "salary": salary,
        "job_type": job_type,
        "contact": contact,
        "url": url,
        "source": source,
        "cis_fit": fit["cis_fit"],
        "cis_note": fit["cis_note"],
        "status": "pending",
    }


async def fetch_jooble_jobs(
    keywords: str = "driver OR construction OR warehouse OR welder",
    limit_per_country: int = 5,
) -> List[Dict[str, Any]]:
    if not JOOBLE_API_KEY:
        return []

    url = f"https://jooble.org/api/{JOOBLE_API_KEY}"
    headers = {"Content-Type": "application/json"}
    results: List[Dict[str, Any]] = []

    timeout = aiohttp.ClientTimeout(total=12)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        for country in EUROPE_COUNTRIES:
            payload = {
                "keywords": keywords,
                "location": country,
                "page": 1,
            }
            try:
                async with session.post(url, json=payload, headers=headers) as resp:
                    if resp.status != 200:
                        continue
                    data = await resp.json(content_type=None)
                    for raw in (data.get("jobs") or [])[:limit_per_country]:
                        results.append(
                            _normalize_to_moderation_item(
                                {
                                    "title": raw.get("title") or "Vacancy",
                                    "company": raw.get("company") or "Jooble Employer",
                                    "country": country,
                                    "location": raw.get("location") or country,
                                    "salary": raw.get("salary") or "Келишилади",
                                    "url": raw.get("link") or "",
                                    "source": "jooble",
                                    "snippet": raw.get("snippet") or "",
                                },
                                default_source="jooble",
                            )
                        )
            except Exception as exc:
                print(f"[Jooble error - {country}]: {exc}")

    return results


dp = Dispatcher()


@dp.message(CommandStart())
async def cmd_start(message: Message) -> None:
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🚀 Иш топиш / Эълон бериш (Mini App)",
                    web_app=WebAppInfo(url=WEBAPP_URL),
                )
            ]
        ]
    )
    await message.answer(
        "🌍 <b>Европа ва Хорижий Ишлар Платформаси</b>\n\n"
        "• Иш қидирувчилар учун: Европа давлатларидаги сараланган вакансиялар (UZ / KZ / TJ / KG ва МДҲ).\n"
        "• Иш берувчилар учун: вакансия жойлаштириш.\n\n"
        "Барча хизматлардан фойдаланиш учун қуйидаги тугма орқали <b>Mini App</b>'ни очинг 👇",
        parse_mode="HTML",
        reply_markup=kb,
    )


async def run_bot() -> None:
    if not BOT_TOKEN:
        return
    bot = Bot(token=BOT_TOKEN)
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    bot_task = asyncio.create_task(run_bot())
    yield
    bot_task.cancel()
    await close_db()


app = FastAPI(title="Europe Jobs Mini App", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class JobCreate(BaseModel):
    title: str
    company: str
    country: str = "Europe"
    location: str
    salary: str = "Kelishiladi"
    job_type: str = "Full-time"
    contact: str = ""
    url: str = ""


class AdminJobApprove(BaseModel):
    title: str
    company: str
    country: str = "Europe"
    location: str
    salary: str = "Келишилади"
    job_type: str = "Full-time"
    contact: str = ""
    url: str = ""
    cis_fit: bool = True


@app.get("/")
async def serve_index() -> FileResponse:
    return FileResponse("index.html")


@app.get("/api/config")
async def get_config():
    return {
        "monetag_zone_id": MONETAG_ZONE_ID,
        "monetag_sdk_name": MONETAG_SDK_NAME,
        "monetag_script_src": MONETAG_SCRIPT_SRC,
    }


@app.get("/api/jobs")
async def api_list_jobs(
    search: Optional[str] = Query(default=None),
    country: Optional[str] = Query(default=None),
    source: Optional[str] = Query(default=None),
    cis_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
):
    db_jobs = await get_jobs(search=None, country=None, limit=limit)
    combined: List[Dict[str, Any]] = list(APPROVED_JOBS)

    existing_keys = {
        (str(j.get("title", "")).lower(), str(j.get("url", "")).lower())
        for j in combined
    }
    for dj in db_jobs:
        if str(dj.get("status", "approved")).lower() == "approved":
            key = (str(dj.get("title", "")).lower(), str(dj.get("url", "")).lower())
            if key not in existing_keys:
                item = dict(dj)
                if "cis_fit" not in item:
                    fit = evaluate_cis_fit(
                        item.get("title", ""),
                        item.get("company", ""),
                        item.get("location", ""),
                    )
                    item["cis_fit"] = fit["cis_fit"]
                    item["cis_note"] = fit["cis_note"]
                combined.append(item)
                existing_keys.add(key)

    if country and country != "all":
        c_low = country.lower()
        combined = [j for j in combined if c_low in str(j.get("country", "")).lower()]

    if source and source != "all":
        s_low = source.lower()
        combined = [j for j in combined if s_low in str(j.get("source", "")).lower()]

    if cis_only:
        combined = [j for j in combined if bool(j.get("cis_fit"))]

    if search:
        q_low = search.lower()
        combined = [
            j
            for j in combined
            if q_low in str(j.get("title", "")).lower()
            or q_low in str(j.get("company", "")).lower()
            or q_low in str(j.get("location", "")).lower()
        ]

    sliced = combined[:limit]
    return {"count": len(sliced), "jobs": sliced}


@app.post("/api/jobs")
async def api_create_job(payload: JobCreate):
    mod_item = _normalize_to_moderation_item(
        {
            "title": payload.title.strip(),
            "company": payload.company.strip(),
            "country": payload.country.strip() or "Europe",
            "location": payload.location.strip(),
            "salary": payload.salary.strip() or "Келишилади",
            "job_type": payload.job_type.strip() or "Full-time",
            "contact": payload.contact.strip(),
            "url": payload.url.strip(),
            "source": "employer_miniapp",
        },
        default_source="employer_miniapp",
    )
    PENDING_JOBS.insert(0, mod_item)
    return {"status": "pending", "job": mod_item}


@app.post("/api/parse")
async def api_parse_jobs(
    limit: int = Query(default=30, ge=1, le=100),
    target: str = Query(default="admin"),
):
    parsed_raw = await parse_foreign_jobs(limit=limit)
    jooble_items = await fetch_jooble_jobs(limit_per_country=max(2, limit // len(EUROPE_COUNTRIES)))

    added_to_pending = 0
    seen_titles = {
        (str(j.get("title", "")).lower(), str(j.get("location", "")).lower())
        for j in PENDING_JOBS + APPROVED_JOBS
    }

    all_incoming: List[Dict[str, Any]] = []
    if isinstance(parsed_raw, list):
        for p in parsed_raw:
            all_incoming.append(_normalize_to_moderation_item(p, default_source="parser"))
    all_incoming.extend(jooble_items)

    for item in all_incoming:
        dedup_key = (item["title"].lower(), item["location"].lower())
        if dedup_key in seen_titles:
            continue
        seen_titles.add(dedup_key)

        if target == "approved":
            item["status"] = "approved"
            APPROVED_JOBS.insert(0, item)
        else:
            item["status"] = "pending"
            PENDING_JOBS.insert(0, item)
            added_to_pending += 1

    return {
        "status": "ok",
        "target": target,
        "pending_added": added_to_pending,
        "pending_total": len(PENDING_JOBS),
        "jooble_enabled": bool(JOOBLE_API_KEY),
    }


@app.get("/api/admin/jobs")
async def api_admin_jobs(
    status: str = Query(default="pending"),
    x_admin_id: Optional[str] = Header(default=None),
):
    if not is_admin(x_admin_id):
        raise HTTPException(status_code=403, detail="Админ ҳуқуқи йўқ")

    if status == "approved":
        return {"jobs": APPROVED_JOBS}
    if status == "all":
        return {"jobs": PENDING_JOBS + APPROVED_JOBS}
    return {"jobs": PENDING_JOBS}


@app.post("/api/admin/jobs/{job_id}/approve")
async def api_admin_approve_job(
    job_id: int,
    payload: AdminJobApprove,
    x_admin_id: Optional[str] = Header(default=None),
):
    if not is_admin(x_admin_id):
        raise HTTPException(status_code=403, detail="Админ ҳуқуқи йўқ")

    target_item: Optional[Dict[str, Any]] = None
    for idx, j in enumerate(PENDING_JOBS):
        if j.get("id") == job_id:
            target_item = PENDING_JOBS.pop(idx)
            break

    if target_item is None:
        raise HTTPException(status_code=404, detail="Вакансия топилмади")

    target_item.update(
        {
            "title": payload.title.strip(),
            "company": payload.company.strip(),
            "country": payload.country.strip() or "Europe",
            "location": payload.location.strip(),
            "salary": payload.salary.strip() or "Келишилади",
            "job_type": payload.job_type.strip() or "Full-time",
            "contact": payload.contact.strip(),
            "url": payload.url.strip(),
            "cis_fit": bool(payload.cis_fit),
            "cis_note": (
                "✅ UZ / KZ / TJ / KG ва МДҲ учун мос"
                if payload.cis_fit
                else "Европа / бошқа"
            ),
            "status": "approved",
        }
    )

    APPROVED_JOBS.insert(0, target_item)

    await save_jobs(
        [
            {
                "title": target_item["title"],
                "company": target_item["company"],
                "country": target_item["country"],
                "location": target_item["location"],
                "salary": target_item["salary"],
                "job_type": target_item["job_type"],
                "contact": target_item["contact"],
                "url": target_item["url"],
                "source": target_item["source"],
            }
        ]
    )

    return {"status": "ok", "job": target_item}


@app.delete("/api/admin/jobs/{job_id}")
async def api_admin_delete_job(
    job_id: int,
    x_admin_id: Optional[str] = Header(default=None),
):
    if not is_admin(x_admin_id):
        raise HTTPException(status_code=403, detail="Админ ҳуқуқи йўқ")

    global PENDING_JOBS, APPROVED_JOBS
    PENDING_JOBS = [j for j in PENDING_JOBS if j.get("id") != job_id]
    APPROVED_JOBS = [j for j in APPROVED_JOBS if j.get("id") != job_id]
    return {"status": "ok"}
