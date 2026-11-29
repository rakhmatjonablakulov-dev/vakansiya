import os  
import aiohttp
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery
from admin_keyboards import admin_main_keyboard, moderation_keyboard

router = Router()

# Масалан: ADMIN_IDS="123456789,987654321"
ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}
API_BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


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
    headers = {"X-Admin-Id": str(callback.from_user.id)}
    url = f"{API_BASE_URL}/api/parse?limit=30&sources=jooble,default&region=europe&target=admin"

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, headers=headers) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    count = data.get("parsed_count", data.get("count", "Янги"))
                    await callback.message.answer(
                        f"✅ Парсинг якунланди (Админга юборилди: <b>{count}</b> та).",
                        parse_mode="HTML",
                    )
                else:
                    await callback.message.answer(f"⚠️ Парсинг хатолиги: HTTP {resp.status}")
    except Exception as e:
        await callback.message.answer(f"❌ Уланишда хатолик: {e}")


@router.callback_query(F.data == "admin_sources")
async def cb_admin_sources(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Рухсат йўқ", show_alert=True)
        return

    await callback.answer()
    headers = {"X-Admin-Id": str(callback.from_user.id)}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(f"{API_BASE_URL}/api/admin/jobs?status=all", headers=headers) as resp:
                jobs = (await resp.json()).get("jobs", []) if resp.status == 200 else []

        jooble_cnt = sum(1 for j in jobs if (j.get("source") or "").lower() == "jooble")
        direct_cnt = sum(1 for j in jobs if (j.get("source") or "").lower() != "jooble")

        await callback.message.answer(
            "📂 <b>Манбалар статистикаси</b>\n\n"
            f"• 🌐 Jooble: <b>{jooble_cnt}</b> та\n"
            f"• 🏢 Тўғридан-тўғри / Бошқа: <b>{direct_cnt}</b> та\n"
            f"• 📊 Жами: <b>{len(jobs)}</b> та",
            parse_mode="HTML",
        )
    except Exception as e:
        await callback.message.answer(f"❌ Хатолик: {e}")


@router.callback_query(F.data.in_({"admin_pending", "admin_approved"}))
async def cb_admin_list(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Рухсат йўқ", show_alert=True)
        return

    status = "pending" if callback.data == "admin_pending" else "approved"
    await callback.answer()
    headers = {"X-Admin-Id": str(callback.from_user.id)}

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(f"{API_BASE_URL}/api/admin/jobs?status={status}", headers=headers) as resp:
                jobs = (await resp.json()).get("jobs", [])[:10] if resp.status == 200 else []

        if not jobs:
            await callback.message.answer("📭 Вакансиялар топилмади.")
            return

        for job in jobs:
            text = (
                f"📌 <b>{job.get('title', '')}</b>\n"
                f"🏢 {job.get('company', '')} | 🌍 {job.get('country', '')}\n"
                f"📍 {job.get('location', '')} | 💰 {job.get('salary', 'Келишилади')}\n"
                f"📂 Манба: <code>{job.get('source', 'parser')}</code>"
            )
            kb = moderation_keyboard(job["id"]) if status == "pending" else None
            await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        await callback.message.answer(f"❌ Хатолик: {e}")


@router.callback_query(F.data.startswith("approve_job:"))
async def cb_approve_job(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Рухсат йўқ", show_alert=True)
        return

    job_id = callback.data.split(":")[1]
    headers = {"X-Admin-Id": str(callback.from_user.id)}
    async with aiohttp.ClientSession() as session:
        async with session.post(f"{API_BASE_URL}/api/admin/jobs/{job_id}/approve", headers=headers, json={}) as resp:
            if resp.status == 200:
                await callback.message.edit_text(callback.message.text + "\n\n✅ <b>Иловага ўтказилди</b>", parse_mode="HTML")
                await callback.answer("Тасдиқланди")
            else:
                await callback.answer(f"Хато: {resp.status}", show_alert=True)


@router.callback_query(F.data.startswith("reject_job:"))
async def cb_reject_job(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Рухсат йўқ", show_alert=True)
        return

    job_id = callback.data.split(":")[1]
    headers = {"X-Admin-Id": str(callback.from_user.id)}
    async with aiohttp.ClientSession() as session:
        async with session.delete(f"{API_BASE_URL}/api/admin/jobs/{job_id}", headers=headers) as resp:
            if resp.status == 200:
                await callback.message.delete()
                await callback.answer("Ўчирилди")
            else:
                await callback.answer(f"Хато: {resp.status}", show_alert=True)
