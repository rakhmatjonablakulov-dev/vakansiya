import asyncio
import html
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)
from fastapi import FastAPI, Header, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from admin_handlers import router as admin_router
from parsing import (
    approve_job,
    close_db,
    delete_job,
    evaluate_cis_fit,
    get_jobs,
    init_db,
    parse_foreign_jobs,
    reject_job,
    save_jobs,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
FAVICON_PATH = STATIC_DIR / "favicon.ico"
INDEX_PATH = BASE_DIR / "index.html"

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip()
MONETAG_ZONE_ID = (os.getenv("MONETAG_ZONE_ID") or "12388911").strip()

ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}


def is_admin_id(value: Optional[str]) -> bool:
    try:
        return value is not None and int(value.strip()) in ADMIN_IDS
    except (ValueError, TypeError):
        return False


def require_admin(value: Optional[str]) -> int:
    if not value:
        raise HTTPException(403, "Admin ID отсутствует")

    try:
        uid = int(value.strip())
    except ValueError:
        raise HTTPException(403, "Неверный Admin ID")

    if uid not in ADMIN_IDS:
        raise HTTPException(403, "Доступ запрещён")

    return uid


dp = Dispatcher()
dp.include_router(admin_router)
bot_instance: Optional[Bot] = None


@dp.message(CommandStart())
async def cmd_start(message: Message):
    rows = []

    if WEBAPP_URL:
        rows.append([
            InlineKeyboardButton(
                text="🚀 Открыть приложение",
                web_app=WebAppInfo(url=WEBAPP_URL),
            )
        ])

    kb = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None

    await message.answer(
        "🌍 <b>Европа, СНГ и зарубежные вакансии</b>\n\n"
        "Поиск вакансий в Узбекистане, России, Казахстане и странах Европы.\n"
        "Работодатели также могут отправлять объявления.\n\n"
        "Нажмите кнопку ниже:",
        parse_mode="HTML",
        reply_markup=kb,
    )


async def run_bot():
    global bot_instance
    if not BOT_TOKEN:
        print("[Bot] BOT_TOKEN отсутствует")
        return

    bot_instance = Bot(token=BOT_TOKEN)

    try:
        await bot_instance.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot_instance)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        print(f"[Bot] Ошибка polling: {exc}")
    finally:
        await bot_instance.session.close()
        bot_instance = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()

    bot_task = None
    if BOT_TOKEN:
        bot_task = asyncio.create_task(run_bot())

    try:
        yield
    finally:
        if bot_task:
            bot_task.cancel()
            try:
                await bot_task
            except asyncio.CancelledError:
                pass

        await close_db()


app = FastAPI(title="Europe & CIS Jobs", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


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


class SupportMessageCreate(BaseModel):
    message: str = Field(..., min_length=2, max_length=2000)
    lang: str = Field(default="uz", max_length=10)
    user_id: Optional[int] = None
    username: Optional[str] = None
    full_name: Optional[str] = None


def prepare_job(data: dict, status: str = "pending") -> dict:
    title = str(data.get("title") or "No title")
    company = str(data.get("company") or "Employer")
    location = str(data.get("location") or data.get("country") or "Europe")

    fit = evaluate_cis_fit(
        title,
        company,
        location,
        str(data.get("description", "")),
    )

    raw_source = str(data.get("source") or "employer_miniapp")
    if status == "pending" and raw_source not in (
        "employer_miniapp",
        "parser",
        "arbeitnow",
        "arbeitnow_rss",
        "remoteok",
        "jooble",
    ):
        raw_source = "employer_miniapp"

    return {
        "title": title,
        "company": company,
        "country": data.get("country") or "Europe",
        "location": location,
        "salary": data.get("salary") or "Келишилади",
        "job_type": data.get("job_type") or "Full-time",
        "contact": data.get("contact") or "",
        "url": data.get("url") or "",
        "source": raw_source,
        "cis_fit": fit["cis_fit"],
        "cis_note": fit["cis_note"],
        "status": status,
    }


@app.api_route("/", methods=["GET", "HEAD"])
async def index():
    if INDEX_PATH.is_file():
        return FileResponse(INDEX_PATH)
    return Response(status_code=200)


@app.api_route("/health", methods=["GET", "HEAD"])
async def health():
    return {"status": "ok"}


@app.api_route("/favicon.ico", methods=["GET", "HEAD"], include_in_schema=False)
async def favicon():
    if FAVICON_PATH.is_file():
        return FileResponse(FAVICON_PATH, media_type="image/x-icon")
    return Response(status_code=204)


@app.get("/api/config")
async def config(x_admin_id: Optional[str] = Header(default=None)):
    return {
        "monetag_zone_id": MONETAG_ZONE_ID,
        "is_admin": is_admin_id(x_admin_id),
    }


@app.post("/api/support")
async def send_support_message(payload: SupportMessageCreate):
    if not BOT_TOKEN or bot_instance is None:
        raise HTTPException(503, "Бот временно недоступен")

    if not ADMIN_IDS:
        raise HTTPException(503, "Администраторы не настроены")

    clean_text = payload.message.strip()
    if not clean_text:
        raise HTTPException(400, "Сообщение не может быть пустым")

    safe_name = html.escape(payload.full_name or "Пользователь")
    safe_username = (
        f"@{html.escape(payload.username.lstrip('@'))}"
        if payload.username
        else "нет"
    )
    safe_uid = str(payload.user_id) if payload.user_id is not None else "не указан"
    safe_lang = html.escape(payload.lang)
    safe_msg = html.escape(clean_text)

    admin_text = (
        "📩 <b>Новое обращение из мини-приложения (бот)</b>\n\n"
        f"👤 Имя: <b>{safe_name}</b>\n"
        f"🔗 Username: {safe_username}\n"
        f"🆔 Telegram ID: <code>{safe_uid}</code>\n"
        f"🌐 Язык интерфейса: <code>{safe_lang}</code>\n\n"
        f"💬 <b>Сообщение:</b>\n{safe_msg}"
    )

    reply_markup = None
    if payload.user_id is not None:
        reply_markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="✉️ Ответить пользователю через бота",
                        callback_data=f"reply_support:{payload.user_id}",
                    )
                ]
            ]
        )

    sent_count = 0
    for admin_id in ADMIN_IDS:
        try:
            await bot_instance.send_message(
                chat_id=admin_id,
                text=admin_text,
                parse_mode="HTML",
                reply_markup=reply_markup,
            )
            sent_count += 1
        except Exception as exc:
            print(f"[Support] Не удалось отправить админу {admin_id}: {exc}")

    if sent_count == 0:
        raise HTTPException(502, "Не удалось доставить сообщение в бот администраторам")

    return {"status": "ok", "delivered": sent_count}


@app.get("/api/jobs")
async def list_jobs(
    search: Optional[str] = Query(default=None),
    country: Optional[str] = Query(default=None),
    cis_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
):
    jobs = await get_jobs(
        search=search,
        country=country,
        cis_only=cis_only,
        limit=limit,
        status="approved",
    )

    parser_sources = {"parser", "arbeitnow", "arbeitnow_rss", "remoteok", "jooble"}
    filtered_jobs = [
        job
        for job in jobs
        if str(job.get("source") or "").lower() not in parser_sources
    ]

    return {"count": len(filtered_jobs), "jobs": filtered_jobs}


@app.post("/api/jobs")
async def create_job(payload: JobCreate):
    data = payload.model_dump()
    if data.get("source") in ("parser", "arbeitnow", "arbeitnow_rss", "remoteok", "jooble"):
        data["source"] = "employer_miniapp"

    item = prepare_job(data, status="pending")
    await save_jobs([item], status="pending")

    return {
        "status": "ok",
        "message": "Вакансия отправлена на модерацию",
    }


@app.post("/api/parse")
async def parse_jobs(
    limit: int = Query(default=30, ge=1, le=100),
    x_admin_id: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id)

    parsed = await parse_foreign_jobs(limit=limit)
    added = 0

    for raw in parsed:
        item = prepare_job(raw, status="pending")
        await save_jobs([item], status="pending")
        added += 1

    return {
        "status": "ok",
        "parsed": len(parsed),
        "processed": added,
        "target": "pending",
    }


@app.get("/api/admin/jobs")
async def admin_jobs(
    status: str = Query(default="pending"),
    x_admin_id: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id)

    if status not in ("pending", "approved", "all"):
        raise HTTPException(400, "Неверный статус")

    if status == "all":
        pending = await get_jobs(status="pending", limit=200)
        approved = await get_jobs(status="approved", limit=200)
        return {"jobs": pending + approved}

    jobs = await get_jobs(status=status, limit=200)
    return {"jobs": jobs}


@app.post("/api/admin/jobs/{job_id}/approve")
async def admin_approve(
    job_id: int,
    x_admin_id: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id)

    ok = await approve_job(job_id)
    if not ok:
        raise HTTPException(404, "Вакансия не найдена или уже одобрена")

    return {"status": "ok"}


@app.post("/api/admin/jobs/{job_id}/reject")
async def admin_reject(
    job_id: int,
    x_admin_id: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id)

    ok = await reject_job(job_id)
    if not ok:
        raise HTTPException(404, "Вакансия не найдена")

    return {"status": "ok"}


@app.delete("/api/admin/jobs/{job_id}")
async def admin_delete(
    job_id: int,
    x_admin_id: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id)

    await delete_job(job_id)
    return {"status": "ok"}
