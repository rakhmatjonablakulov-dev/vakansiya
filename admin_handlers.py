import html
import os
import aiohttp
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery
from admin_keyboards import admin_main_keyboard, moderation_keyboard

router = Router()

# Например: ADMIN_IDS="123456789,987654321"
ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}
API_BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")


def is_admin(user_id: int) -> bool:
    return bool(ADMIN_IDS) and user_id in ADMIN_IDS


def _admin_headers(user_id: int) -> dict:
    return {"X-Admin-Id": str(user_id)}


@router.message(Command("admin"))
async def open_admin_panel(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Бу буйруқ фақат админлар учун.")
        return

    await message.answer(
        "🛡️ <b>Админ бошқарув панели</b>\n\n"
        "Керакли амални танланг:",
        reply_markup=admin_main_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "admin_parse")
async def cb_admin_parse(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Рухсат йўқ", show_alert=True)
        return

    await callback.answer("Парсинг бошланди...")
    url = f"{API_BASE_URL}/api/parse?limit=30&target=admin"

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, headers=_admin_headers(callback.from_user.id)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    count = data.get("pending_added", data.get("count", 0))
                    total = data.get("pending_total", count)
                    await callback.message.answer(
                        f"✅ Парсинг якунланди.\n"
                        f"• Янги қўшилди: <b>{count}</b> та\n"
                        f"• Кутилаётганлар жами: <b>{total}</b> та",
                        parse_mode="HTML",
                    )
                else:
                    await callback.message.answer(f"⚠️ Парсинг хатолиги: HTTP {resp.status}")
    except Exception as e:
        await callback.message.answer(f"❌ Уланишда хатолик: {html.escape(str(e))}")


@router.callback_query(F.data == "admin_sources")
async def cb_admin_sources(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Рухсат йўқ", show_alert=True)
        return

    await callback.answer()
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f"{API_BASE_URL}/api/admin/jobs?status=all",
                headers=_admin_headers(callback.from_user.id),
            ) as resp:
                jobs = (await resp.json()).get("jobs", []) if resp.status == 200 else []

        jooble_cnt = sum(1 for j in jobs if (j.get("source") or "").lower() == "jooble")
        direct_cnt = sum(1 for j in jobs if (j.get("source") or "").lower() != "jooble")

        await callback.message.answer(
            "📂 <b>Манбалар статистикаси</b>\n\n"
            f"• 🌐 Jooble: <b>{jooble_cnt}</b> та\n"
            f"• 🏢 Тўғридан-тўғри / Бошқа: <b>{direct_cnt}</b> та\n"
            f"• 📊 Жами (кутилаётган + тасдиқланган): <b>{len(jobs)}</b> та",
            parse_mode="HTML",
        )
    except Exception as e:
        await callback.message.answer(f"❌ Хатолик: {html.escape(str(e))}")


@router.callback_query(F.data.in_({"admin_pending", "admin_approved"}))
async def cb_admin_list(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Рухсат йўқ", show_alert=True)
        return

    status = "pending" if callback.data == "admin_pending" else "approved"
    await callback.answer()

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f"{API_BASE_URL}/api/admin/jobs?status={status}",
                headers=_admin_headers(callback.from_user.id),
            ) as resp:
                jobs = (await resp.json()).get("jobs", [])[:10] if resp.status == 200 else []

        if not jobs:
            await callback.message.answer("📭 Вакансиялар топилмади.")
            return

        for job in jobs:
            title = html.escape(str(job.get("title", "")))
            company = html.escape(str(job.get("company", "")))
            country = html.escape(str(job.get("country", "")))
            location = html.escape(str(job.get("location", "")))
            salary = html.escape(str(job.get("salary", "Келишилади")))
            source = html.escape(str(job.get("source", "parser")))

            text = (
                f"📌 <b>{title}</b>\n"
                f"🏢 {company} | 🌍 {country}\n"
                f"📍 {location} | 💰 {salary}\n"
                f"📂 Манба: <code>{source}</code>"
            )
            kb = moderation_keyboard(job["id"]) if status == "pending" else None
            await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        await callback.message.answer(f"❌ Хатолик: {html.escape(str(e))}")


@router.callback_query(F.data.startswith("approve_job:"))
async def cb_approve_job(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Рухсат йўқ", show_alert=True)
        return

    job_id = callback.data.split(":", 1)[1]
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{API_BASE_URL}/api/admin/jobs/{job_id}/approve",
                headers=_admin_headers(callback.from_user.id),
            ) as resp:
                if resp.status == 200:
                    try:
                        await callback.message.edit_reply_markup(reply_markup=None)
                        await callback.message.answer("✅ Вакансия тасдиқланди ва иловага ўтказилди.")
                    except Exception:
                        pass
                    await callback.answer("Тасдиқланди")
                else:
                    await callback.answer(f"Хато: {resp.status}", show_alert=True)
    except Exception as e:
        await callback.answer(f"Хатолик: {str(e)[:120]}", show_alert=True)


@router.callback_query(F.data.startswith("reject_job:"))
async def cb_reject_job(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Рухсат йўқ", show_alert=True)
        return

    job_id = callback.data.split(":", 1)[1]
    try:
        async with aiohttp.ClientSession() as session:
            async with session.delete(
                f"{API_BASE_URL}/api/admin/jobs/{job_id}",
                headers=_admin_headers(callback.from_user.id),
            ) as resp:
                if resp.status == 200:
                    try:
                        await callback.message.delete()
                    except Exception:
                        pass
                    await callback.answer("Ўчирилди")
                else:
                    await callback.answer(f"Хато: {resp.status}", show_alert=True)
    except Exception as e:
        await callback.answer(f"Хатолик: {str(e)[:120]}", show_alert=True)
