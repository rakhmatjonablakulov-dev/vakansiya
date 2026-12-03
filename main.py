import asyncio
import html
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs

from aiogram import Bot, Dispatcher, F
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
from storage import (
    add_chat_message,
    get_all_users,
    get_chat_messages,
    get_unread_messages_count,
    mark_user_messages_read,
    upsert_user,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
FAVICON_PATH = STATIC_DIR / "favicon.ico"
INDEX_PATH = BASE_DIR / "index.html"

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip()
MONETAG_ZONE_ID = (os.getenv("MONETAG_ZONE_ID") or "12388911").strip()
SUPPORT_USERNAME = (os.getenv("SUPPORT_USERNAME") or "rakhmatjonablakulov").strip()

ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}


def parse_user_from_init_data(init_data: Optional[str]) -> dict[str, Any]:
    if not init_data:
        return {}
    try:
        parsed = parse_qs(init_data, keep_blank_values=False)
        raw_user = parsed.get("user", [None])[0]
        if not raw_user:
            return {}
        user_obj = json.loads(raw_user)
        return user_obj if isinstance(user_obj, dict) else {}
    except Exception:
        return {}


def resolve_user_info(
    user_id: Optional[int] = None,
    username: Optional[str] = None,
    full_name: Optional[str] = None,
    user_dict: Optional[dict[str, Any]] = None,
    init_data: Optional[str] = None,
    header_uid: Optional[str] = None,
) -> tuple[Optional[int], Optional[str], Optional[str]]:
    tg_user = parse_user_from_init_data(init_data)
    u_dict = user_dict or {}

    resolved_id = (
        user_id
        or u_dict.get("id")
        or tg_user.get("id")
        or (int(header_uid.strip()) if header_uid and header_uid.strip().isdigit() else None)
    )
    try:
        resolved_id = int(resolved_id) if resolved_id is not None else None
    except (ValueError, TypeError):
        resolved_id = None

    resolved_username = (
        username
        or u_dict.get("username")
        or tg_user.get("username")
    )

    if not full_name:
        fn = u_dict.get("first_name") or tg_user.get("first_name") or ""
        ln = u_dict.get("last_name") or tg_user.get("last_name") or ""
        combined = f"{fn} {ln}".strip()
        full_name = combined or None

    return resolved_id, resolved_username, full_name


def is_admin_id(value: Optional[str], init_data: Optional[str] = None) -> bool:
    uid, _, _ = resolve_user_info(init_data=init_data, header_uid=value)
    return uid is not None and uid in ADMIN_IDS


def require_admin(value: Optional[str], init_data: Optional[str] = None) -> int:
    uid, _, _ = resolve_user_info(init_data=init_data, header_uid=value)
    if uid is None or uid not in ADMIN_IDS:
        raise HTTPException(403, "Доступ запрещён")
    return uid


dp = Dispatcher()
dp.include_router(admin_router)
bot_instance: Optional[Bot] = None


@dp.message(CommandStart())
async def cmd_start(message: Message):
    if message.from_user:
        full_name = f"{message.from_user.first_name or ''} {message.from_user.last_name or ''}".strip()
        upsert_user(
            user_id=message.from_user.id,
            username=message.from_user.username,
            full_name=full_name or message.from_user.first_name,
            lang=message.from_user.language_code or "uz",
        )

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
        "<b>Работа в Европе и СНГ от прямых работодателей</b> 🌍\n\n"
        "✅ Вакансии для граждан <b>Узбекистана, Казахстана, Кыргызстана и Таджикистана</b>\n"
        "✅ Прямые контакты и понятные условия\n"
        "✅ <b>Работодателям — размещение вакансий бесплатно</b>\n\n"
        "👉 Найти работу / Разместить вакансию — нажмите кнопку ниже:",
        parse_mode="HTML",
        reply_markup=kb,
    )


# Фойдаланувчи ботга оддий хабар ёзса, админларга етказиш
@dp.message(F.chat.type == "private", F.text, ~F.text.startswith("/"))
async def forward_private_user_message(message: Message):
    if not message.from_user:
        return
    uid = message.from_user.id
    if uid in ADMIN_IDS:
        return

    full_name = f"{message.from_user.first_name or ''} {message.from_user.last_name or ''}".strip() or "Пользователь"
    upsert_user(
        user_id=uid,
        username=message.from_user.username,
        full_name=full_name,
        lang=message.from_user.language_code or "uz",
    )
    add_chat_message(user_id=uid, text=message.text.strip(), sender="user", user_name=full_name)

    safe_name = html.escape(full_name)
    safe_username = f"@{html.escape(message.from_user.username)}" if message.from_user.username else "нет"
    safe_msg = html.escape(message.text.strip())

    admin_text = (
        "📩 <b>Сообщение от пользователя (в чат бота)</b>\n\n"
        f"👤 Имя: <b>{safe_name}</b>\n"
        f"🔗 Username: {safe_username}\n"
        f"🆔 Telegram ID: <code>{uid}</code>\n\n"
        f"💬 <b>Сообщение:</b>\n{safe_msg}"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✉️ Ответить пользователю через бота",
                    callback_data=f"reply_support:{uid}",
                )
            ]
        ]
    )

    for admin_id in ADMIN_IDS:
        try:
            await message.bot.send_message(
                chat_id=admin_id,
                text=admin_text,
                parse_mode="HTML",
                reply_markup=kb,
            )
        except Exception:
            pass

    await message.answer("✅ Ваше сообщение передано администратору. Ожидайте ответа здесь.")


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
    user_id: Optional[int] = None


class SupportMessageCreate(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    lang: str = Field(default="uz", max_length=10)
    user_id: Optional[int] = None
    username: Optional[str] = None
    full_name: Optional[str] = None
    init_data: Optional[str] = None
    user: Optional[dict[str, Any]] = None


class AdminReplyCreate(BaseModel):
    user_id: int | str
    message: Optional[str] = None
    text: Optional[str] = None


class BroadcastCreate(BaseModel):
    audience: str = "all"
    message: Optional[str] = None
    text: Optional[str] = None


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
async def config(
    x_admin_id: Optional[str] = Header(default=None),
    x_telegram_init_data: Optional[str] = Header(default=None),
):
    uid, uname, fname = resolve_user_info(
        init_data=x_telegram_init_data,
        header_uid=x_admin_id,
    )
    if uid:
        upsert_user(user_id=uid, username=uname, full_name=fname)

    return {
        "monetag_zone_id": MONETAG_ZONE_ID,
        "support_username": SUPPORT_USERNAME,
        "is_admin": is_admin_id(x_admin_id, x_telegram_init_data),
    }


@app.post("/api/support")
async def send_support_message(
    payload: SupportMessageCreate,
    x_admin_id: Optional[str] = Header(default=None),
    x_telegram_init_data: Optional[str] = Header(default=None),
):
    if not BOT_TOKEN or bot_instance is None:
        raise HTTPException(503, "Бот временно недоступен")

    if not ADMIN_IDS:
        raise HTTPException(503, "Администраторы не настроены")

    clean_text = payload.message.strip()
    if not clean_text:
        raise HTTPException(400, "Сообщение не может быть пустым")

    uid, uname, fname = resolve_user_info(
        user_id=payload.user_id,
        username=payload.username,
        full_name=payload.full_name,
        user_dict=payload.user,
        init_data=payload.init_data or x_telegram_init_data,
        header_uid=x_admin_id,
    )

    if uid:
        upsert_user(user_id=uid, username=uname, full_name=fname, lang=payload.lang)

    add_chat_message(user_id=uid, text=clean_text, sender="user", user_name=fname or "Пользователь")

    safe_name = html.escape(fname or "Пользователь")
    safe_username = f"@{html.escape(uname.lstrip('@'))}" if uname else "нет"
    safe_uid = str(uid) if uid is not None else "не указан"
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
    if uid is not None:
        reply_markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="✉️ Ответить пользователю через бота",
                        callback_data=f"reply_support:{uid}",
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
async def create_job(
    payload: JobCreate,
    x_admin_id: Optional[str] = Header(default=None),
    x_telegram_init_data: Optional[str] = Header(default=None),
):
    data = payload.model_dump()
    uid, uname, fname = resolve_user_info(
        user_id=payload.user_id,
        init_data=x_telegram_init_data,
        header_uid=x_admin_id,
    )
    if uid:
        upsert_user(user_id=uid, username=uname, full_name=fname, role="employer")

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
    x_telegram_init_data: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id, x_telegram_init_data)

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


# ==================== АДМИН API (MINI APP УЧУН) ====================
@app.get("/api/admin/stats")
async def admin_stats(
    x_admin_id: Optional[str] = Header(default=None),
    x_telegram_init_data: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id, x_telegram_init_data)
    users = get_all_users()
    pending = await get_jobs(status="pending", limit=500)
    approved = await get_jobs(status="approved", limit=500)
    unread = get_unread_messages_count()
    return {
        "users_count": len(users),
        "approved_jobs": len(approved),
        "pending_jobs": len(pending),
        "unread_messages": unread,
    }


@app.get("/api/admin/users")
async def admin_users(
    x_admin_id: Optional[str] = Header(default=None),
    x_telegram_init_data: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id, x_telegram_init_data)
    return {"users": get_all_users()}


@app.get("/api/admin/messages")
async def admin_messages(
    user_id: Optional[str] = Query(default=None),
    x_admin_id: Optional[str] = Header(default=None),
    x_telegram_init_data: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id, x_telegram_init_data)
    if user_id:
        mark_user_messages_read(user_id)
    return {"messages": get_chat_messages(user_id=user_id, limit=150)}


@app.post("/api/admin/reply")
async def admin_reply(
    payload: AdminReplyCreate,
    x_admin_id: Optional[str] = Header(default=None),
    x_telegram_init_data: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id, x_telegram_init_data)
    if not BOT_TOKEN or bot_instance is None:
        raise HTTPException(503, "Бот временно недоступен")

    raw_uid = str(payload.user_id).strip()
    if not raw_uid.isdigit():
        raise HTTPException(400, "Некорректный ID пользователя")

    reply_text = (payload.message or payload.text or "").strip()
    if not reply_text:
        raise HTTPException(400, "Текст ответа не может быть пустым")

    uid = int(raw_uid)
    safe_reply = html.escape(reply_text)
    try:
        await bot_instance.send_message(
            chat_id=uid,
            text=f"💬 <b>Админ жавоби:</b>\n\n{safe_reply}",
            parse_mode="HTML",
        )
    except Exception as exc:
        raise HTTPException(502, f"Не удалось отправить сообщение: {exc}")

    mark_user_messages_read(uid)
    add_chat_message(user_id=uid, text=reply_text, sender="admin")
    return {"status": "ok"}


@app.post("/api/admin/broadcast")
async def admin_broadcast(
    payload: BroadcastCreate,
    x_admin_id: Optional[str] = Header(default=None),
    x_telegram_init_data: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id, x_telegram_init_data)
    if not BOT_TOKEN or bot_instance is None:
        raise HTTPException(503, "Бот временно недоступен")

    b_text = (payload.message or payload.text or "").strip()
    if not b_text:
        raise HTTPException(400, "Текст рассылки не может быть пустым")

    users = get_all_users()
    if payload.audience == "seekers":
        users = [u for u in users if u.get("role", "seeker") == "seeker"]
    elif payload.audience == "employers":
        users = [u for u in users if u.get("role") == "employer"]

    safe_text = html.escape(b_text)
    sent = 0
    for u in users:
        uid = u.get("id")
        if not uid:
            continue
        try:
            await bot_instance.send_message(
                chat_id=int(uid),
                text=f"📢 <b>Янгилик / Эълон:</b>\n\n{safe_text}",
                parse_mode="HTML",
            )
            sent += 1
        except Exception:
            pass
        await asyncio.sleep(0.05)

    return {"status": "ok", "sent_count": sent}


@app.get("/api/admin/jobs")
async def admin_jobs(
    status: str = Query(default="all"),
    x_admin_id: Optional[str] = Header(default=None),
    x_telegram_init_data: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id, x_telegram_init_data)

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
    x_telegram_init_data: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id, x_telegram_init_data)

    ok = await approve_job(job_id)
    if not ok:
        raise HTTPException(404, "Вакансия не найдена или уже одобрена")

    return {"status": "ok"}


@app.post("/api/admin/jobs/{job_id}/reject")
async def admin_reject(
    job_id: int,
    x_admin_id: Optional[str] = Header(default=None),
    x_telegram_init_data: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id, x_telegram_init_data)

    ok = await reject_job(job_id)
    if not ok:
        raise HTTPException(404, "Вакансия не найдена")

    return {"status": "ok"}


@app.delete("/api/admin/jobs/{job_id}")
async def admin_delete(
    job_id: int,
    x_admin_id: Optional[str] = Header(default=None),
    x_telegram_init_data: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id, x_telegram_init_data)

    await delete_job(job_id)
    return {"status": "ok"}
