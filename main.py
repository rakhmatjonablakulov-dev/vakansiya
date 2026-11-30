import asyncio
import os
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

from admin_handlers import router as admin_router
from parsing import close_db, evaluate_cis_fit, get_jobs, init_db, parse_foreign_jobs, save_jobs

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip()
MONETAG_ZONE_ID = os.getenv("MONETAG_ZONE_ID", "12375500").strip()

ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}

PENDING_JOBS: List[Dict[str, Any]] = []
APPROVED_JOBS: List[Dict[str, Any]] = []
_NEXT_JOB_ID = 1


def _next_id() -> int:
    global _NEXT_JOB_ID
    val = _NEXT_JOB_ID
    _NEXT_JOB_ID += 1
    return val


def is_admin_id(x_admin_id: Optional[str]) -> bool:
    if not ADMIN_IDS or not x_admin_id:
        return False
    try:
        return int(x_admin_id.strip()) in ADMIN_IDS
    except ValueError:
        return False


def require_admin(x_admin_id: Optional[str]) -> int:
    if not ADMIN_IDS:
        raise HTTPException(status_code=403, detail="Админлар рўйхати созланмаган (ADMIN_IDS)")
    if not x_admin_id:
        raise HTTPException(status_code=403, detail="Админ рухсати йўқ")
    try:
        uid = int(x_admin_id.strip())
    except ValueError:
        raise HTTPException(status_code=403, detail="Нотўғри админ ID")
    if uid not in ADMIN_IDS:
        raise HTTPException(status_code=403, detail="Админ рухсати йўқ")
    return uid


def _to_moderation_item(item: Dict[str, Any], default_source: str = "parser") -> Dict[str, Any]:
    title = str(item.get("title") or "No title").strip()
    company = str(item.get("company") or "Employer").strip()
    country = str(item.get("country") or "Europe").strip()
    location = str(item.get("location") or country).strip()
    salary = str(item.get("salary") or "Келишилади").strip()
    job_type = str(item.get("job_type") or "Full-time").strip()
    contact = str(item.get("contact") or "").strip()
    url = str(item.get("url") or "").strip()
    source = str(item.get("source") or default_source).strip()
    fit = evaluate_cis_fit(title, company, location)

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


async def _delete_job_from_db_by_id_or_item(job_id: int, job: Optional[Dict[str, Any]] = None) -> None:
    """Вакансияни PostgreSQL базасидан ID ёки title+location бўйича ўчиради."""
    import parsing

    if parsing._POOL is None:
        return
    try:
        async with parsing._POOL.acquire() as conn:
            await conn.execute("DELETE FROM jobs WHERE id = $1", job_id)
            if job:
                await conn.execute(
                    "DELETE FROM jobs WHERE LOWER(title) = LOWER($1) AND LOWER(location) = LOWER($2)",
                    str(job.get("title", "")),
                    str(job.get("location", "")),
                )
    except Exception as exc:
        print(f"[DB delete warning]: {exc}")


dp = Dispatcher()
dp.include_router(admin_router)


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
        "Барча хизматлардан фойдаланиш учун қуйидаги тугма орқали <b>Mini App</b>'ни очинг 👇",
        parse_mode="HTML",
        reply_markup=kb,
    )


async def run_bot() -> None:
    if not BOT_TOKEN:
        print("[Bot warning]: BOT_TOKEN киритилмаган, бот ишга тушмади.")
        return
    bot = Bot(token=BOT_TOKEN)
    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    global APPROVED_JOBS
    await init_db()
    existing = await get_jobs(limit=200)
    APPROVED_JOBS = [dict(j, status="approved") for j in existing]
    bot_task = asyncio.create_task(run_bot())
    try:
        yield
    finally:
        bot_task.cancel()
        try:
            await bot_task
        except asyncio.CancelledError:
            pass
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
    salary: str = "Келишилади"
    job_type: str = "Full-time"
    contact: str = ""
    url: str = ""
    source: str = "employer_miniapp"


@app.get("/")
async def serve_index() -> FileResponse:
    return FileResponse("index.html")


@app.get("/api/config")
async def get_config(x_admin_id: Optional[str] = Header(default=None)):
    return {
        "monetag_zone_id": MONETAG_ZONE_ID,
        "is_admin": is_admin_id(x_admin_id),
    }


@app.get("/api/jobs")
async def api_list_jobs(
    search: Optional[str] = Query(default=None),
    country: Optional[str] = Query(default=None),
    cis_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
):
    db_jobs = await get_jobs(search=search, country=country, cis_only=cis_only, limit=limit)
    return {"count": len(db_jobs), "jobs": db_jobs}


@app.post("/api/jobs")
async def api_create_job(payload: JobCreate):
    item = _to_moderation_item(payload.model_dump(), default_source=payload.source or "employer_miniapp")
    PENDING_JOBS.insert(0, item)
    return {"status": "ok", "pending_id": item["id"], "message": "Эълон модерацияга юборилди"}


@app.post("/api/parse")
async def api_parse_jobs(
    limit: int = Query(default=30, ge=1, le=100),
    target: str = Query(default="admin"),
    x_admin_id: Optional[str] = Header(default=None),
):
    global APPROVED_JOBS
    require_admin(x_admin_id)

    parsed_items = await parse_foreign_jobs(limit=limit)
    seen = {
        (str(j.get("title", "")).lower(), str(j.get("location", "")).lower())
        for j in PENDING_JOBS + APPROVED_JOBS
    }

    added = 0
    for raw in parsed_items:
        item = _to_moderation_item(raw, default_source=raw.get("source") or "parser")
        key = (item["title"].lower(), item["location"].lower())
        if key in seen:
            continue
        seen.add(key)

        if target == "approved":
            item["status"] = "approved"
            await save_jobs([item])
            added += 1
        else:
            PENDING_JOBS.insert(0, item)
            added += 1

    if target == "approved" and added > 0:
        existing = await get_jobs(limit=200)
        APPROVED_JOBS = [dict(j, status="approved") for j in existing]

    return {
        "status": "ok",
        "pending_added": added,
        "pending_total": len(PENDING_JOBS),
    }


@app.get("/api/admin/jobs")
async def api_admin_jobs(
    status: str = Query(default="pending"),
    x_admin_id: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id)

    if status == "pending":
        return {"jobs": PENDING_JOBS}
    if status == "approved":
        return {"jobs": APPROVED_JOBS}
    return {"jobs": PENDING_JOBS + APPROVED_JOBS}


@app.post("/api/admin/jobs/{job_id}/approve")
async def api_admin_approve_job(
    job_id: int,
    x_admin_id: Optional[str] = Header(default=None),
):
    global APPROVED_JOBS
    require_admin(x_admin_id)

    target: Optional[Dict[str, Any]] = None
    for idx, j in enumerate(PENDING_JOBS):
        if j.get("id") == job_id:
            target = PENDING_JOBS.pop(idx)
            break

    if not target:
        raise HTTPException(status_code=404, detail="Вакансия топилмади")

    target["status"] = "approved"
    await save_jobs([target])
    existing = await get_jobs(limit=200)
    APPROVED_JOBS = [dict(j, status="approved") for j in existing]
    return {"status": "ok", "job": target}


@app.delete("/api/admin/jobs/{job_id}")
async def api_admin_delete_job(
    job_id: int,
    x_admin_id: Optional[str] = Header(default=None),
):
    global PENDING_JOBS, APPROVED_JOBS
    require_admin(x_admin_id)

    removed_items = [j for j in PENDING_JOBS + APPROVED_JOBS if j.get("id") == job_id]
    PENDING_JOBS = [j for j in PENDING_JOBS if j.get("id") != job_id]
    APPROVED_JOBS = [j for j in APPROVED_JOBS if j.get("id") != job_id]

    if removed_items:
        for item in removed_items:
            await _delete_job_from_db_by_id_or_item(job_id, item)
    else:
        await _delete_job_from_db_by_id_or_item(job_id, None)

    existing = await get_jobs(limit=200)
    APPROVED_JOBS = [dict(j, status="approved") for j in existing]

    return {"status": "ok"}
