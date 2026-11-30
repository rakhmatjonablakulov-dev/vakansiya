import os
import asyncio
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import (
    Message,
    ReplyKeyboardMarkup,
    KeyboardButton,
    WebAppInfo,
)

from parsing import (
    init_db,
    close_db,
    get_jobs,
    parse_foreign_jobs,
    save_jobs,
    delete_job,
)

from admin_handlers import router as admin_router, ADMIN_IDS

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
WEBAPP_URL = os.getenv("WEBAPP_URL", "")
PORT = int(os.getenv("PORT", "10000"))

bot = None
dp = Dispatcher()
dp.include_router(admin_router)


def require_admin(x_admin_id):
    if not x_admin_id:
        raise HTTPException(401, "Admin ID required")

    try:
        user_id = int(x_admin_id)
    except ValueError:
        raise HTTPException(401, "Invalid admin ID")

    if user_id not in ADMIN_IDS:
        raise HTTPException(403, "Admin access denied")

    return user_id


class JobCreate(BaseModel):
    title: str
    company: str
    country: str = "Europe"
    location: str = ""
    salary: str = ""
    job_type: str = ""
    contact: str = ""
    url: str = ""
    source: str = "user"
    description: str = ""


def prepare_job(data, status="pending"):
    return {
        "title": data.get("title", ""),
        "company": data.get("company", ""),
        "country": data.get("country", "Europe"),
        "location": data.get("location", ""),
        "salary": data.get("salary", ""),
        "job_type": data.get("job_type", ""),
        "contact": data.get("contact", ""),
        "url": data.get("url", ""),
        "source": data.get("source", "user"),
        "description": data.get("description", ""),
        "status": status,
    }


@asynccontextmanager
async def lifespan(app):
    global bot

    await init_db()

    bot_task = None

    if BOT_TOKEN:
        bot = Bot(token=BOT_TOKEN)
        bot_task = asyncio.create_task(dp.start_polling(bot))

    try:
        yield
    finally:
        if bot_task:
            bot_task.cancel()

            try:
                await bot_task
            except asyncio.CancelledError:
                pass

        if bot:
            await bot.session.close()

        await close_db()


app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
async def home():
    if os.path.exists("index.html"):
        return FileResponse("index.html")

    return {"message": "Job application API"}


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/api/config")
async def config():
    return {
        "webapp_url": WEBAPP_URL,
        "name": "Jobs",
    }


@app.get("/api/jobs")
async def public_jobs(
    search: Optional[str] = None,
    country: Optional[str] = None,
    limit: int = Query(default=50, ge=1, le=100),
):
    return await get_jobs(
        search=search,
        country=country,
        limit=limit,
        status="approved",
    )


@app.post("/api/jobs")
async def submit_job(job: JobCreate):
    data = prepare_job(job.model_dump(), "pending")

    added = await save_jobs([data], status="pending")

    return {
        "status": "pending",
        "added": added,
        "message": "Вакансия отправлена на проверку",
    }


@app.post("/api/parse")
async def parse_jobs(
    limit: int = Query(default=30, ge=1, le=100),
    x_admin_id: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id)

    jobs = await parse_foreign_jobs(limit=limit)

    added = await save_jobs(jobs, status="pending")

    return {
        "status": "ok",
        "found": len(jobs),
        "added": added,
        "target": "pending",
    }


@app.get("/api/admin/jobs")
async def admin_jobs(
    status: str = "pending",
    limit: int = Query(default=50, ge=1, le=100),
    x_admin_id: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id)

    if status not in ("pending", "approved", "all"):
        raise HTTPException(400, "Invalid status")

    return await get_jobs(
        limit=limit,
        status=status,
    )


@app.post("/api/admin/jobs/{job_id}/approve")
async def admin_approve(
    job_id: int,
    x_admin_id: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id)

    from parsing import approve_job

    result = await approve_job(job_id)

    if not result:
        raise HTTPException(404, "Job not found or already processed")

    return {"status": "approved", "id": job_id}


@app.post("/api/admin/jobs/{job_id}/reject")
async def admin_reject(
    job_id: int,
    x_admin_id: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id)

    from parsing import reject_job

    result = await reject_job(job_id)

    if not result:
        raise HTTPException(404, "Job not found or already processed")

    return {"status": "rejected", "id": job_id}


@app.delete("/api/admin/jobs/{job_id}")
async def admin_delete(
    job_id: int,
    x_admin_id: Optional[str] = Header(default=None),
):
    require_admin(x_admin_id)

    await delete_job(job_id)

    return {"status": "deleted", "id": job_id}


if BOT_TOKEN:

    @dp.message(CommandStart())
    async def start_handler(message: Message):
        buttons = []

        if WEBAPP_URL:
            buttons.append(
                KeyboardButton(
                    text="💼 Вакансии",
                    web_app=WebAppInfo(url=WEBAPP_URL),
                )
            )

        buttons.append(
            KeyboardButton(text="/admin")
        )

        keyboard = ReplyKeyboardMarkup(
            keyboard=[buttons],
            resize_keyboard=True,
        )

        await message.answer(
            "Добро пожаловать в поиск вакансий.\n"
            "Вакансии проходят проверку перед публикацией.\n\n"
            "Проверяйте работодателя и не отправляйте деньги "
            "за обещание трудоустройства.",
            reply_markup=keyboard,
        )
