import os

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup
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


def admin_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()

    kb.button(text="🔎 Парсинг вакансий", callback_data="admin_parse")
    kb.button(text="⏳ На модерации", callback_data="admin_pending")
    kb.button(text="✅ Одобренные", callback_data="admin_approved")
    kb.adjust(1)

    return kb.as_markup()


def _is_valid_http_url(url: str) -> bool:
    u = (url or "").strip()
    return u.startswith("https://") or u.startswith("http://")


def moderation_keyboard(job: dict) -> InlineKeyboardMarkup:
    job_id = job["id"]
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

    if _is_valid_http_url(job.get("url", "")):
        kb.row()
        kb.button(
            text="🔗 Перейти к вакансии",
            url=job["url"].strip()
        )

    return kb.as_markup()


def approved_job_keyboard(job: dict) -> InlineKeyboardMarkup:
    job_id = job["id"]
    kb = InlineKeyboardBuilder()

    if _is_valid_http_url(job.get("url", "")):
        kb.button(
            text="🔗 Перейти к вакансии",
            url=job["url"].strip()
        )

    kb.button(
        text="🗑 Удалить",
        callback_data=f"delete:{job_id}"
    )
    kb.adjust(1)

    return kb.as_markup()


def back_to_menu_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="◀️ В меню админа", callback_data="admin_menu_back")
    return kb.as_markup()


def format_job(job: dict) -> str:
    fit = job.get("cis_fit")
    contact = (job.get("contact") or "").strip()

    text = (
        f"<b>{job.get('title', '')}</b>\n"
        f"🏢 {job.get('company', '')}\n"
        f"🌍 {job.get('country', '')}\n"
        f"📍 {job.get('location', '')}\n"
        f"💰 {job.get('salary', 'Келишилади')}\n"
        f"🕒 {job.get('job_type', '')}\n"
    )

    if contact:
        text += f"📞 {contact}\n"

    if fit:
        text += f"🌐 CIS: {job.get('cis_note', '')}\n"

    return text


@router.message(Command("admin"))
async def admin_menu(message: Message):
    if not is_admin(message.from_user.id):
        return

    await message.answer(
        "⚙️ <b>Админ-панель</b>\n\n"
        "Управление вакансиями и модерацией выполняется только кнопками.",
        parse_mode="HTML",
        reply_markup=admin_keyboard()
    )


@router.callback_query(F.data == "admin_menu_back")
async def admin_menu_back(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    await callback.message.answer(
        "⚙️ <b>Админ-панель</b>",
        parse_mode="HTML",
        reply_markup=admin_keyboard()
    )
    await callback.answer()


@router.message(Command("pending"))
async def pending_command(message: Message):
    if not is_admin(message.from_user.id):
        return

    jobs = await get_jobs(status="pending", limit=50)

    if not jobs:
        await message.answer("⏳ Нет вакансий на модерации", reply_markup=back_to_menu_keyboard())
        return

    for job in jobs:
        await message.answer(
            format_job(job),
            parse_mode="HTML",
            reply_markup=moderation_keyboard(job)
        )


@router.message(Command("approved"))
async def approved_command(message: Message):
    if not is_admin(message.from_user.id):
        return

    jobs = await get_jobs(status="approved", limit=50)

    if not jobs:
        await message.answer("Нет одобренных вакансий", reply_markup=back_to_menu_keyboard())
        return

    for job in jobs:
        await message.answer(
            format_job(job),
            parse_mode="HTML",
            reply_markup=approved_job_keyboard(job)
        )


@router.callback_query(F.data == "admin_pending")
async def show_pending(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    jobs = await get_jobs(status="pending", limit=50)

    if not jobs:
        await callback.message.answer("⏳ Нет вакансий на модерации", reply_markup=back_to_menu_keyboard())
        await callback.answer()
        return

    for job in jobs:
        await callback.message.answer(
            format_job(job),
            parse_mode="HTML",
            reply_markup=moderation_keyboard(job)
        )

    await callback.answer()


@router.callback_query(F.data == "admin_approved")
async def show_approved(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    jobs = await get_jobs(status="approved", limit=50)

    if not jobs:
        await callback.message.answer("Нет одобренных вакансий", reply_markup=back_to_menu_keyboard())
    else:
        for job in jobs:
            await callback.message.answer(
                format_job(job),
                parse_mode="HTML",
                reply_markup=approved_job_keyboard(job)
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

        kb = InlineKeyboardBuilder()
        kb.button(text="⏳ На модерации", callback_data="admin_pending")
        kb.button(text="◀️ В меню админа", callback_data="admin_menu_back")
        kb.adjust(1)

        await callback.message.answer(
            f"🔎 Парсер завершён.\n"
            f"Получено вакансий: {len(parsed)}\n"
            f"Отправлено на модерацию: {added}",
            reply_markup=kb.as_markup()
        )

    except Exception as exc:
        await callback.message.answer(
            f"Ошибка парсинга: {exc}",
            reply_markup=back_to_menu_keyboard()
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
        await callback.message.answer("✅ Вакансия одобрена и опубликована в мини-приложении")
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
