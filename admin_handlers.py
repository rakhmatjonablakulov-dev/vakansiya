from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

router = Router()


def build_moderation_keyboard(job: dict) -> InlineKeyboardMarkup:
    rows = []
    source_url = (job.get("url") or "").strip()
    if source_url.startswith("http"):
        rows.append([InlineKeyboardButton(text="🔗 Манбани очиш (ўқиш)", url=source_url)])

    job_id = job["id"]
    rows.append(
        [
            InlineKeyboardButton(text="✅ Иловага ўтказиш", callback_data=f"approve_job:{job_id}"),
            InlineKeyboardButton(text="❌ Ўчириш", callback_data=f"reject_job:{job_id}"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def format_job_card_text(job: dict) -> str:
    cis_badge = "🇺🇿🇰🇿🇹🇯🇰🇬 МДҲ мос" if job.get("cis_fit") else "🌐 Умумий"
    return (
        f"📌 <b>{job.get('title')}</b>\n"
        f"🏢 {job.get('company')} | 🌍 {job.get('country')}\n"
        f"📍 {job.get('location')} | 💰 {job.get('salary')}\n"
        f"🗂 Манба: <code>{job.get('source', 'jooble')}</code> | {cis_badge}\n"
        f"🆔 ID: <code>{job.get('id')}</code>"
    )


@router.message(Command("pending"))
async def cmd_show_pending(message: Message) -> None:
    from main import ADMIN_IDS, PENDING_JOBS

    if message.from_user.id not in ADMIN_IDS:
        return

    if not PENDING_JOBS:
        await message.answer("⏳ Кутилаётган янги вакансиялар йўқ.")
        return

    await message.answer(f"📋 Кутилаётганлар жами: <b>{len(PENDING_JOBS)} та</b>", parse_mode="HTML")
    for job in PENDING_JOBS[:10]:
        await message.answer(
            format_job_card_text(job),
            parse_mode="HTML",
            reply_markup=build_moderation_keyboard(job),
        )


@router.callback_query(F.data.startswith("approve_job:"))
async def cb_approve_job(callback: CallbackQuery) -> None:
    from main import ADMIN_IDS, PENDING_JOBS, APPROVED_JOBS
    from parsing import get_jobs, save_jobs

    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer("Рухсат йўқ", show_alert=True)
        return

    job_id = int(callback.data.split(":")[1])
    target = None
    for idx, item in enumerate(PENDING_JOBS):
        if item.get("id") == job_id:
            target = PENDING_JOBS.pop(idx)
            break

    if not target:
        await callback.answer("Бу вакансия аллақачон кўриб чиқилган.", show_alert=True)
        return

    target["status"] = "approved"
    await save_jobs([target])
    existing = await get_jobs(limit=200)
    APPROVED_JOBS.clear()
    APPROVED_JOBS.extend(dict(j, status="approved") for j in existing)

    await callback.message.edit_text(
        f"{callback.message.text}\n\n✅ <b>Иловага ўтказилди!</b>",
        parse_mode="HTML",
    )
    await callback.answer("Иловага қўшилди ✅")


@router.callback_query(F.data.startswith("reject_job:"))
async def cb_reject_job(callback: CallbackQuery) -> None:
    from main import ADMIN_IDS, PENDING_JOBS

    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer("Рухсат йўқ", show_alert=True)
        return

    job_id = int(callback.data.split(":")[1])
    before = len(PENDING_JOBS)
    PENDING_JOBS[:] = [j for j in PENDING_JOBS if j.get("id") != job_id]

    if len(PENDING_JOBS) == before:
        await callback.answer("Вакансия топилмади.", show_alert=True)
        return

    await callback.message.edit_text(
        f"{callback.message.text}\n\n❌ <b>Ўчирилди (рад этилди).</b>",
        parse_mode="HTML",
    )
    await callback.answer("Ўчирилди ❌")
