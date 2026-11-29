import asyncio
import os
import re
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

import aiohttp
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

from parsing import close_db, get_jobs, init_db, parse_foreign_jobs, save_jobs

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
WEBAPP_URL = os.getenv("WEBAPP_URL", "")
API_BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")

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


def is_admin_user(user_id: Optional[int]) -> bool:
    return bool(user_id and ADMIN_IDS and user_id in ADMIN_IDS)


def is_admin_header(x_admin_id: Optional[str]) -> bool:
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


async def run_parse_core(limit: int = 30, target: str = "admin") -> Dict[str, Any]:
    parsed_raw = await parse_foreign_jobs(limit=limit)
    jooble_items = await fetch_jooble_jobs(
        limit_per_country=max(2, limit // len(EUROPE_COUNTRIES))
    )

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


async def approve_job_core(job_id: int, updates: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    target_item: Optional[Dict[str, Any]] = None
    for idx, j in enumerate(PENDING_JOBS):
        if j.get("id") == job_id:
            target_item = PENDING_JOBS.pop(idx)
            break

    if target_item is None:
        raise HTTPException(status_code=404, detail="Вакансия топилмади")

    upd = updates or {}
    cis_fit = bool(upd.get("cis_fit", target_item.get("cis_fit", True)))

    target_item.update(
        {
            "title": str(upd.get("title", target_item["title"])).strip(),
            "company": str(upd.get("company", target_item["company"])).strip(),
            "country": str(upd.get("country", target_item["country"])).strip() or "Europe",
            "location": str(upd.get("location", target_item["location"])).strip(),
            "salary": str(upd.get("salary", target_item["salary"])).strip() or "Келишилади",
            "job_type": str(upd.get("job_type", target_item["job_type"])).strip() or "Full-time",
            "contact": str(upd.get("contact", target_item["contact"])).strip(),
            "url": str(upd.get("url", target_item["url"])).strip(),
            "cis_fit": cis_fit,
            "cis_note": (
                "✅ UZ / KZ / TJ / KG ва МДҲ учун мос" if cis_fit else "Европа / бошқа"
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


async def delete_job_core(job_id: int) -> Dict[str, Any]:
    global PENDING_JOBS, APPROVED_JOBS
    PENDING_JOBS = [j for j in PENDING_JOBS if j.get("id") != job_id]
    APPROVED_JOBS = [j for j in APPROVED_JOBS if j.get("id") != job_id]
    return {"status": "ok"}


# --- TELEGRAM BOT (/start ва /admin) ---

def admin_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🔄 Парс (Админга)", callback_data="adm:parse"),
                InlineKeyboardButton(text="📂 Манбалар / Вакансиялар", callback_data="adm:sources"),
            ],
            [
                InlineKeyboardButton(text="⏳ Кутилаётганлар", callback_data="adm:pending"),
                InlineKeyboardButton(text="✅ Тасдиқланганлар", callback_data="adm:approved"),
            ],
        ]
    )


def admin_job_kb(job_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Иловага ўтказиш", callback_data=f"adm:approve:{job_id}"),
                InlineKeyboardButton(text="❌ Ўчириш", callback_data=f"adm:reject:{job_id}"),
            ]
        ]
    )


dp = Dispatcher()


@dp.message(CommandStart())
async def cmd_start(message: Message) -> None:
    rows: List[List[InlineKeyboardButton]] = []
    if WEBAPP_URL:
        rows.append(
            [
                InlineKeyboardButton(
                    text="🚀 Иш топиш / Эълон бериш (Mini App)",
                    web_app=WebAppInfo(url=WEBAPP_URL),
                )
            ]
        )
    kb = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None

    await message.answer(
        "🌍 <b>Европа ва Хорижий Ишлар Платформаси</b>\n\n"
        "• Иш қидирувчилар учун: Европа давлатларидаги сараланган вакансиялар (UZ / KZ / TJ / KG ва МДҲ).\n"
        "• Иш берувчилар учун: вакансия жойлаштириш.\n\n"
        "Барча хизматлардан фойдаланиш учун қуйидаги тугма орқали <b>Mini App
