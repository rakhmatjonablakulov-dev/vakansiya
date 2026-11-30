import html
import os

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from parsing import (
    approve_job,
    delete_job,
    evaluate_cis_fit,
    get_jobs,
    parse_foreign_jobs,
    reject_job,
    save_jobs,
)

router = Router()

ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}


def is_admin(uid: int | None) -> bool:
    return uid is not None and uid in ADMIN_IDS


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

    kb.button(text="✅ Одобрить", callback_data=f"approve:{job_id}")
    kb.button(text="❌ Удалить", callback_data=f"reject:{job_id}")
    kb.adjust(2)

    if _is_valid_http_url(job.get("url", "")):
        kb.row()
        kb.button(text="🔗 Перейти к вакансии", url=job["url"].strip())

    return kb.as_markup()


def approved_job_keyboard(job: dict) -> InlineKeyboardMarkup:
    job_id = job["id"]
    kb = InlineKeyboardBuilder()

    if _is_valid_http_url(job.get("url", "")):
        kb.button(text="🔗 Перейти к вакансии", url=job["url"].strip())

    kb.button(text="🗑 Удалить", callback_data=f"delete:{job_id}")
    kb.adjust(1)

    return kb.as_markup()


def back_to_menu_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="◀️ В меню админа", callback_data="admin_menu_back")
    return kb.as_markup()


def format_job(job: dict) -> str:
    title = html.escape(str(job.get("title") or ""))
    company = html.escape(str(job.get("company") or ""))
    country = html.escape(str(job.get("country") or ""))
    location = html.escape(str(job.get("location") or ""))
    salary = html.escape(str(job.get("salary") or "Келишилади"))
    job_type = html.escape(str(job.get("job_type") or ""))
    contact = html.escape(str(job.get("contact") or "").strip())
    fit = job.get("cis_fit")
    cis_note = html.escape(str(job.get("cis_note") or ""))

    text = (
        f"<b>{title}</b>\n"
        f"🏢 {company}\n"
        f"🌍 {country}\n"
        f"📍 {location}\n"
        f"💰 {salary}\n"
        f"🕒 {job_type}\n"
    )

    if contact:
        text += f"📞 {contact}\n"

    if fit:
        text += f"🌐 CIS: {cis_note}\n"

    return text


def _extract_job_id(callback_data: str | None) -> int | None:
    if not callback_data or ":" not in callback_data:
        return None
    raw_id = callback_data.split(":", 1)[1].strip()
    if not raw_id.isdigit():
        return None
    return int(raw_id)


@router.message(Command("admin"))
async def admin_menu(message: Message):
    if not message.from_user or not is_admin(message.from_user.id):
        return

    await message.answer(
        "⚙️ <b>Админ-панель</b>\n\n"
        "Управление вакансиями и модерацией выполняется только кнопками.",
        parse_mode="HTML",
        reply_markup=admin_keyboard(),
    )


@router.callback_query(F.data == "admin_menu_back")
async def admin_menu_back(callback: CallbackQuery):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    if callback.message:
        await callback.message.answer(
            "⚙️ <b>Админ-панель</b>",
            parse_mode="HTML",
            reply_markup=admin_keyboard(),
        )
    await callback.answer()


@router.message(Command("pending"))
async def pending_command(message: Message):
    if not message.from_user or not is_admin(message.from_user.id):
        return

    jobs = await get_jobs(status="pending", limit=50)

    if not jobs:
        await message.answer(
            "⏳ Нет вакансий на модерации",
            reply_markup=back_to_menu_keyboard(),
        )
        return

    for job in jobs:
        await message.answer(
            format_job(job),
            parse_mode="HTML",
            reply_markup=moderation_keyboard(job),
        )


@router.message(Command("approved"))
async def approved_command(message: Message):
    if not message.from_user or not is_admin(message.from_user.id):
        return

    jobs = await get_jobs(status="approved", limit=50)

    if not jobs:
        await message.answer(
            "Нет одобренных вакансий",
            reply_markup=back_to_menu_keyboard(),
        )
        return

    for job in jobs:
        await message.answer(
            format_job(job),
            parse_mode="HTML",
            reply_markup=approved_job_keyboard(job),
        )


@router.callback_query(F.data == "admin_pending")
async def show_pending(callback: CallbackQuery):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    jobs = await get_jobs(status="pending", limit=50)

    if callback.message:
        if not jobs:
            await callback.message.answer(
                "⏳ Нет вакансий на модерации",
                reply_markup=back_to_menu_keyboard(),
            )
        else:
            for job in jobs:
                await callback.message.answer(
                    format_job(job),
                    parse_mode="HTML",
                    reply_markup=moderation_keyboard(job),
                )

    await callback.answer()


@router.callback_query(F.data == "admin_approved")
async def show_approved(callback: CallbackQuery):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    jobs = await get_jobs(status="approved", limit=50)

    if callback.message:
        if not jobs:
            await callback.message.answer(
                "Нет одобренных вакансий",
                reply_markup=back_to_menu_keyboard(),
            )
        else:
            for job in jobs:
                await callback.message.answer(
                    format_job(job),
                    parse_mode="HTML",
                    reply_markup=approved_job_keyboard(job),
                )

    await callback.answer()


@router.callback_query(F.data == "admin_parse")
async def parse_button(callback: CallbackQuery):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    await callback.answer("Парсер запускается...")

    if not callback.message:
        return

    try:
        parsed = await parse_foreign_jobs(limit=30)
        added = 0

        for raw in parsed:
            fit = evaluate_cis_fit(
                raw.get("title", ""),
                raw.get("company", ""),
                raw.get("location", ""),
                raw.get("description", ""),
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
            reply_markup=kb.as_markup(),
        )

    except Exception as exc:
        safe_err = html.escape(str(exc))
        await callback.message.answer(
            f"❌ Ошибка парсинга: <code>{safe_err}</code>",
            parse_mode="HTML",
            reply_markup=back_to_menu_keyboard(),
        )


@router.callback_query(F.data.startswith("approve:"))
async def approve_button(callback: CallbackQuery):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    job_id = _extract_job_id(callback.data)
    if job_id is None:
        await callback.answer("Некорректный ID вакансии", show_alert=True)
        return

    ok = await approve_job(job_id)

    if callback.message:
        if ok:
            await callback.message.edit_reply_markup(reply_markup=None)
            await callback.message.answer(
                "✅ Вакансия одобрена и опубликована в мини-приложении"
            )
        else:
            await callback.message.answer("Вакансия не найдена")

    await callback.answer()


@router.callback_query(F.data.startswith("reject:"))
async def reject_button(callback: CallbackQuery):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    job_id = _extract_job_id(callback.data)
    if job_id is None:
        await callback.answer("Некорректный ID вакансии", show_alert=True)
        return

    ok = await reject_job(job_id)

    if callback.message:
        if ok:
            await callback.message.edit_reply_markup(reply_markup=None)
            await callback.message.answer("❌ Вакансия удалена")
        else:
            await callback.message.answer("Вакансия не найдена")

    await callback.answer()


@router.callback_query(F.data.startswith("delete:"))
async def delete_button(callback: CallbackQuery):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    job_id = _extract_job_id(callback.data)
    if job_id is None:
        await callback.answer("Некорректный ID вакансии", show_alert=True)
        return

    await delete_job(job_id)

    if callback.message:
        await callback.message.edit_reply_markup(reply_markup=None)
        await callback.message.answer("🗑 Вакансия удалена")

    await callback.answer()
