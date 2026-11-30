import os

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder

from parsing import (
    get_jobs,
    parse_foreign_jobs,
    save_jobs,
    approve_job,
    reject_job,
    delete_job,
    evaluate_cis_fit,
)

router = Router()

ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}


def is_admin(uid: int) -> bool:
    return uid in ADMIN_IDS


def admin_keyboard():
    kb = InlineKeyboardBuilder()

    kb.button(text="🔎 Парсинг вакансий", callback_data="admin_parse")
    kb.button(text="⏳ На модерации", callback_data="admin_pending")
    kb.button(text="✅ Одобренные", callback_data="admin_approved")
    kb.adjust(1)

    return kb.as_markup()


def moderation_keyboard(job_id: int):
    kb = InlineKeyboardBuilder()

    kb.button(
        text="✅ Одобрить",
        callback_data=f"approve:{job_id}"
    )

    kb.button(
        text="❌ Удалить",
        callback_data=f"reject:{job_id}"
    )

    kb.adjust(2)

    return kb.as_markup()


def format_job(job: dict) -> str:
    fit = job.get("cis_fit")

    text = (
        f"<b>{job.get('title', '')}</b>\n"
        f"🏢 {job.get('company', '')}\n"
        f"🌍 {job.get('country', '')}\n"
        f"📍 {job.get('location', '')}\n"
        f"💰 {job.get('salary', 'Келишилади')}\n"
        f"🕒 {job.get('job_type', '')}\n"
    )

    if fit:
        text += f"🌐 CIS: {job.get('cis_note', '')}\n"

    if job.get("url"):
        text += f"\n🔗 {job['url']}"

    return text


@router.message(Command("admin"))
async def admin_menu(message: Message):
    if not is_admin(message.from_user.id):
        return

    await message.answer(
        "⚙️ <b>Админ-панель</b>",
        parse_mode="HTML",
        reply_markup=admin_keyboard()
    )


@router.message(Command("pending"))
async def pending_command(message: Message):
    if not is_admin(message.from_user.id):
        return

    jobs = await get_jobs(status="pending", limit=50)

    if not jobs:
        await message.answer("⏳ Нет вакансий на модерации")
        return

    for job in jobs:
        await message.answer(
            format_job(job),
            parse_mode="HTML",
            reply_markup=moderation_keyboard(job["id"])
        )


@router.message(Command("approved"))
async def approved_command(message: Message):
    if not is_admin(message.from_user.id):
        return

    jobs = await get_jobs(status="approved", limit=50)

    if not jobs:
        await message.answer("Нет одобренных вакансий")
        return

    for job in jobs:
        await message.answer(
            format_job(job),
            parse_mode="HTML"
        )


@router.callback_query(F.data == "admin_pending")
async def show_pending(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    jobs = await get_jobs(status="pending", limit=50)

    if not jobs:
        await callback.message.answer("⏳ Нет вакансий на модерации")
        await callback.answer()
        return

    for job in jobs:
        await callback.message.answer(
            format_job(job),
            parse_mode="HTML",
            reply_markup=moderation_keyboard(job["id"])
        )

    await callback.answer()


@router.callback_query(F.data == "admin_approved")
async def show_approved(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    jobs = await get_jobs(status="approved", limit=50)

    if not jobs:
        await callback.message.answer("Нет одобренных вакансий")
    else:
        for job in jobs:
            kb = InlineKeyboardBuilder()
            kb.button(
                text="🗑 Удалить",
                callback_data=f"delete:{job['id']}"
            )

            await callback.message.answer(
                format_job(job),
                parse_mode="HTML",
                reply_markup=kb.as_markup()
            )

    await callback.answer()


@router.callback_query(F.data == "admin_parse")
async def parse_button(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    await callback.answer("Парсер запускается...")

    try:
        parsed = await parse_foreign_jobs(limit=30)

        added = 0

        for raw in parsed:
            fit = evaluate_cis_fit(
                raw.get("title", ""),
                raw.get("company", ""),
                raw.get("location", ""),
                raw.get("description", "")
            )

            raw["cis_fit"] = fit["cis_fit"]
            raw["cis_note"] = fit["cis_note"]

            await save_jobs([raw], status="pending")
            added += 1

        await callback.message.answer(
            f"🔎 Парсер завершён.\n"
            f"Получено вакансий: {len(parsed)}\n"
            f"Обработано: {added}\n\n"
            f"Нажми ⏳ На модерации."
        )

    except Exception as exc:
        await callback.message.answer(
            f"Ошибка парсинга: {exc}"
        )


@router.callback_query(F.data.startswith("approve:"))
async def approve_button(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    job_id = int(callback.data.split(":")[1])

    ok = await approve_job(job_id)

    if ok:
        await callback.message.edit_reply_markup(reply_markup=None)
        await callback.message.answer("✅ Вакансия одобрена")
    else:
        await callback.message.answer("Вакансия не найдена")

    await callback.answer()


@router.callback_query(F.data.startswith("reject:"))
async def reject_button(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    job_id = int(callback.data.split(":")[1])

    ok = await reject_job(job_id)

    if ok:
        await callback.message.edit_reply_markup(reply_markup=None)
        await callback.message.answer("❌ Вакансия удалена")
    else:
        await callback.message.answer("Вакансия не найдена")

    await callback.answer()


@router.callback_query(F.data.startswith("delete:"))
async def delete_button(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    job_id = int(callback.data.split(":")[1])

    await delete_job(job_id)

    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer("🗑 Вакансия удалена")

    await callback.answer()
