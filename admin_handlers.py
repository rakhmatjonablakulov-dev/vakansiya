

import os

from aiogram import Router, F
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from aiogram.filters import Command

from parsing import (
    get_jobs,
    parse_foreign_jobs,
    save_jobs,
    approve_job,
    reject_job,
)

router = Router()

ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}


def is_admin(user_id):
    return user_id in ADMIN_IDS


def admin_menu():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔎 Парсер",
                    callback_data="admin_parse"
                )
            ],
            [
                InlineKeyboardButton(
                    text="⏳ Модерация",
                    callback_data="admin_pending"
                )
            ],
            [
                InlineKeyboardButton(
                    text="✅ Одобренные",
                    callback_data="admin_approved"
                )
            ],
        ]
    )


def job_keyboard(job_id):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Одобрить",
                    callback_data=f"approve:{job_id}"
                ),
                InlineKeyboardButton(
                    text="❌ Отклонить",
                    callback_data=f"reject:{job_id}"
                ),
            ]
        ]
    )


def format_job(job):
    return (
        f"🆔 {job.get('id', '-')}\n"
        f"💼 {job.get('title', '-')}\n"
        f"🏢 {job.get('company', '-')}\n"
        f"🌍 {job.get('country', '-')}\n"
        f"📍 {job.get('location', '-')}\n"
        f"💰 {job.get('salary', '-')}\n"
        f"🕒 {job.get('job_type', '-')}\n"
        f"🔗 {job.get('url', '-')}\n\n"
        f"📝 {job.get('description', '')[:2500]}"
    )


@router.message(Command("admin"))
async def admin_command(message: Message):
    if not is_admin(message.from_user.id):
        return

    await message.answer(
        "⚙️ Админ панель",
        reply_markup=admin_menu()
    )


@router.message(Command("pending"))
async def pending_command(message: Message):
    if not is_admin(message.from_user.id):
        return

    jobs = await get_jobs(
        limit=20,
        status="pending",
    )

    if not jobs:
        await message.answer("⏳ Нет вакансий на модерации")
        return

    for job in jobs:
        await message.answer(
            format_job(job),
            reply_markup=job_keyboard(job["id"])
        )


@router.message(Command("approved"))
async def approved_command(message: Message):
    if not is_admin(message.from_user.id):
        return

    jobs = await get_jobs(
        limit=20,
        status="approved",
    )

    if not jobs:
        await message.answer("Нет одобренных вакансий")
        return

    for job in jobs:
        await message.answer(format_job(job))


@router.callback_query(F.data == "admin_pending")
async def show_pending(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    jobs = await get_jobs(limit=20, status="pending")

    if not jobs:
        await callback.message.answer("Нет вакансий на модерации")
        await callback.answer()
        return

    for job in jobs:
        await callback.message.answer(
            format_job(job),
            reply_markup=job_keyboard(job["id"])
        )

    await callback.answer()


@router.callback_query(F.data == "admin_approved")
async def show_approved(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    jobs = await get_jobs(limit=20, status="approved")

    if not jobs:
        await callback.message.answer("Нет одобренных вакансий")
        await callback.answer()
        return

    for job in jobs:
        await callback.message.answer(format_job(job))

    await callback.answer()


@router.callback_query(F.data == "admin_parse")
async def parse_button(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    await callback.answer("Парсер запущен")

    await callback.message.answer("🔎 Ищу вакансии...")

    try:
        jobs = await parse_foreign_jobs(limit=30)
        added = await save_jobs(jobs, status="pending")

        await callback.message.answer(
            f"🔎 Найдено: {len(jobs)}\n"
            f"➕ Добавлено: {added}\n"
            f"⏳ На модерации: {added}",
            reply_markup=admin_menu()
        )

    except Exception as e:
        await callback.message.answer(
            f"Ошибка парсера: {str(e)[:1000]}"
        )


@router.callback_query(F.data.startswith("approve:"))
async def approve_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    job_id = int(callback.data.split(":")[1])

    result = await approve_job(job_id)

    if result:
        await callback.message.edit_reply_markup(
            reply_markup=None
        )
        await callback.message.answer(
            f"✅ Вакансия #{job_id} одобрена"
        )
        await callback.answer("Одобрено")
    else:
        await callback.answer(
            "Вакансия уже обработана",
            show_alert=True
        )


@router.callback_query(F.data.startswith("reject:"))
async def reject_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    job_id = int(callback.data.split(":")[1])

    result = await reject_job(job_id)

    if result:
        await callback.message.edit_reply_markup(
            reply_markup=None
        )
        await callback.message.answer(
            f"❌ Вакансия #{job_id} удалена"
        )
        await callback.answer("Удалено")
    else:
        await callback.answer(
            "Вакансия уже обработана",
            show_alert=True
        )
