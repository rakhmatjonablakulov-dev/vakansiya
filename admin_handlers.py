import asyncio
import html
import os

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)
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
from storage import (
    add_chat_message,
    get_all_users,
    get_chat_messages,
    get_unread_messages_count,
    mark_user_messages_read,
)

router = Router()

WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip()

ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}


class SupportReplyState(StatesGroup):
    waiting_for_user_id = State()
    waiting_for_reply = State()


class BroadcastState(StatesGroup):
    waiting_for_text = State()


def is_admin(uid: int | None) -> bool:
    return uid is not None and uid in ADMIN_IDS


def admin_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="📊 Статистика", callback_data="admin_stats")
    kb.button(text="👥 Фойдаланувчилар", callback_data="admin_users")
    kb.button(text="📢 Рассилка юбориш", callback_data="admin_broadcast")
    kb.button(text="✉️ Чат / Хабар юбориш", callback_data="admin_chat_menu")
    kb.button(text="🔎 Парсинг вакансий", callback_data="admin_parse")
    kb.button(text="⏳ На модерации", callback_data="admin_pending")
    kb.button(text="✅ Одобренные", callback_data="admin_approved")
    kb.button(text="⬅️ Асосий меню", callback_data="admin_main_menu")
    kb.adjust(2, 2, 1, 2, 1)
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


def _extract_id(callback_data: str | None) -> int | None:
    if not callback_data or ":" not in callback_data:
        return None
    raw_id = callback_data.split(":", 1)[1].strip()
    if not raw_id.isdigit():
        return None
    return int(raw_id)


# ==================== АСОСИЙ АДМИН МЕНЮ ====================
@router.message(Command("admin"))
async def admin_menu(message: Message, state: FSMContext):
    if not message.from_user or not is_admin(message.from_user.id):
        return
    await state.clear()

    await message.answer(
        "🛠 <b>Бошқарув панели (Админ)</b>\n\n"
        "Қуйидаги тугмалардан керакли бўлимни танланг:",
        parse_mode="HTML",
        reply_markup=admin_keyboard(),
    )


@router.callback_query(F.data == "admin_menu_back")
async def admin_menu_back(callback: CallbackQuery, state: FSMContext):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return
    await state.clear()

    if callback.message:
        await callback.message.answer(
            "🛠 <b>Бошқарув панели (Админ)</b>\n\n"
            "Қуйидаги тугмалардан керакли бўлимни танланг:",
            parse_mode="HTML",
            reply_markup=admin_keyboard(),
        )
    await callback.answer()


@router.callback_query(F.data == "admin_main_menu")
async def admin_main_menu(callback: CallbackQuery, state: FSMContext):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return
    await state.clear()

    rows = []
    if WEBAPP_URL:
        rows.append([
            InlineKeyboardButton(
                text="🚀 Мини-иловани ишга тушириш",
                web_app=WebAppInfo(url=WEBAPP_URL),
            )
        ])
    kb = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None

    if callback.message:
        await callback.message.answer(
            "🌍 <b>Асосий меню</b>\n\n"
            "Мини-иловага ўтиш учун қуйидаги тугмани босинг (админ панелга қайтиш: /admin):",
            parse_mode="HTML",
            reply_markup=kb,
        )
    await callback.answer()


# ==================== 1. СТАТИСТИКА ====================
@router.callback_query(F.data == "admin_stats")
async def show_stats(callback: CallbackQuery):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    users = get_all_users()
    pending = await get_jobs(status="pending", limit=500)
    approved = await get_jobs(status="approved", limit=500)
    unread = get_unread_messages_count()

    text = (
        "📊 <b>Лойиҳа статистикаси</b>\n\n"
        f"👥 Жами фойдаланувчилар: <b>{len(users)}</b>\n"
        f"✅ Тасдиқланган вакансиялар: <b>{len(approved)}</b>\n"
        f"⏳ Модерациядаги эълонлар: <b>{len(pending)}</b>\n"
        f"📩 Янги (ўқилмаган) хабарлар: <b>{unread}</b>"
    )
    if callback.message:
        await callback.message.answer(
            text,
            parse_mode="HTML",
            reply_markup=back_to_menu_keyboard(),
        )
    await callback.answer()


# ==================== 2. ФОЙДАЛАНУВЧИЛАР ====================
@router.callback_query(F.data == "admin_users")
async def show_users(callback: CallbackQuery):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    users = get_all_users()
    if not callback.message:
        await callback.answer()
        return

    if not users:
        await callback.message.answer(
            "👥 Ҳозирча рўйхатдан ўтган фойдаланувчилар йўқ.",
            reply_markup=back_to_menu_keyboard(),
        )
        await callback.answer()
        return

    lines = [f"👥 <b>Фойдаланувчилар (жами: {len(users)})</b>:\n"]
    kb = InlineKeyboardBuilder()

    for idx, u in enumerate(users[:20], start=1):
        uid = u.get("id")
        name = html.escape(str(u.get("first_name") or "User"))
        uname = f"@{html.escape(u['username'])}" if u.get("username") else "username йўқ"
        lines.append(f"{idx}. <b>{name}</b> ({uname}) — <code>{uid}</code>")
        kb.button(text=f"✉️ {u.get('first_name') or uid}", callback_data=f"reply_support:{uid}")

    kb.button(text="◀️ В меню админа", callback_data="admin_menu_back")
    kb.adjust(1)

    await callback.message.answer(
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=kb.as_markup(),
    )
    await callback.answer()


# ==================== 3. ЧАТ / ХАБАР ЮБОРИШ ВА ЖАВОБ ====================
@router.callback_query(F.data == "admin_chat_menu")
async def admin_chat_menu(callback: CallbackQuery, state: FSMContext):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    recent_msgs = get_chat_messages(limit=15)
    kb = InlineKeyboardBuilder()

    seen_uids = set()
    lines = ["✉️ <b>Чат / Хабар юбориш</b>\n"]
    if recent_msgs:
        lines.append("Сўнгги хабарлар:")
        for m in recent_msgs[-8:]:
            uid = m.get("user_id")
            who = "Админ" if m.get("from_admin") else html.escape(str(m.get("user_name") or "User"))
            txt = html.escape(str(m.get("text") or "")[:70])
            lines.append(f"• <b>{who}</b> (<code>{uid}</code>): {txt}")
            if uid and uid not in seen_uids:
                seen_uids.add(uid)
                kb.button(
                    text=f"💬 Жавоб бериш ({m.get('user_name') or uid})",
                    callback_data=f"reply_support:{uid}",
                )

    kb.button(text="🆔 ID орқали хабар ёзиш", callback_data="admin_chat_by_id")
    kb.button(text="◀️ В меню админа", callback_data="admin_menu_back")
    kb.adjust(1)

    if callback.message:
        await callback.message.answer(
            "\n".join(lines),
            parse_mode="HTML",
            reply_markup=kb.as_markup(),
        )
    await callback.answer()


@router.callback_query(F.data == "admin_chat_by_id")
async def ask_target_user_id(callback: CallbackQuery, state: FSMContext):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    await state.set_state(SupportReplyState.waiting_for_user_id)
    if callback.message:
        await callback.message.answer(
            "🆔 Хабар юбормоқчи бўлган фойдаланувчининг <b>Telegram ID</b> рақамини киритинг:\n"
            "(Бекор қилиш: /cancel)",
            parse_mode="HTML",
        )
    await callback.answer()


@router.message(SupportReplyState.waiting_for_user_id)
async def receive_target_user_id(message: Message, state: FSMContext):
    if not message.from_user or not is_admin(message.from_user.id):
        return
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("❌ Фақат рақамли Telegram ID киритинг ёки /cancel босинг.")
        return

    target_user_id = int(raw)
    await state.set_state(SupportReplyState.waiting_for_reply)
    await state.update_data(target_user_id=target_user_id)
    await message.answer(
        f"✍️ Энди <code>{target_user_id}</code> фойдаланувчига юбориладиган хабар матнини ёзинг:",
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("reply_support:"))
async def start_support_reply(callback: CallbackQuery, state: FSMContext):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    target_user_id = _extract_id(callback.data)
    if target_user_id is None:
        await callback.answer("Некорректный ID пользователя", show_alert=True)
        return

    mark_user_messages_read(target_user_id)
    history = get_chat_messages(user_id=target_user_id, limit=6)
    hist_text = ""
    if history:
        hist_lines = ["📜 <b>Охирги ёзишмалар:</b>"]
        for h in history:
            prefix = "🛡 Админ" if h.get("from_admin") else "👤 Фойдаланувчи"
            hist_lines.append(f"{prefix}: {html.escape(str(h.get('text') or ''))}")
        hist_text = "\n".join(hist_lines) + "\n\n"

    await state.set_state(SupportReplyState.waiting_for_reply)
    await state.update_data(target_user_id=target_user_id)

    if callback.message:
        await callback.message.answer(
            f"{hist_text}"
            f"✍️ <code>{target_user_id}</code> фойдаланувчига жавоб матнини киритинг.\n"
            "Бекор қилиш учун /cancel ёзинг.",
            parse_mode="HTML",
        )
    await callback.answer()


@router.message(Command("cancel"))
async def cancel_support_reply(message: Message, state: FSMContext):
    current_state = await state.get_state()
    if current_state is None:
        return
    await state.clear()
    await message.answer("❌ Амал бекор қилинди.", reply_markup=admin_keyboard())


@router.message(SupportReplyState.waiting_for_reply)
async def send_support_reply(message: Message, state: FSMContext):
    if not message.from_user or not is_admin(message.from_user.id):
        return

    if not message.text or not message.text.strip():
        await message.answer("Илтимос, матнли хабар юборинг.")
        return

    data = await state.get_data()
    target_user_id = data.get("target_user_id")
    await state.clear()

    if not target_user_id:
        await message.answer("Қабул қилувчи ID топилмади.")
        return

    raw_reply = message.text.strip()
    safe_reply = html.escape(raw_reply)
    try:
        await message.bot.send_message(
            chat_id=int(target_user_id),
            text=f"💬 <b>Админ жавоби:</b>\n\n{safe_reply}",
            parse_mode="HTML",
        )
        add_chat_message(user_id=int(target_user_id), text=raw_reply, sender="admin")
        await message.answer(
            f"✅ Жавоб <code>{target_user_id}</code> фойдаланувчига юборилди.",
            parse_mode="HTML",
            reply_markup=back_to_menu_keyboard(),
        )
    except Exception as exc:
        safe_err = html.escape(str(exc))
        await message.answer(
            f"❌ Фойдаланувчига хабар юбориб бўлмади: <code>{safe_err}</code>",
            parse_mode="HTML",
            reply_markup=back_to_menu_keyboard(),
        )


# ==================== 4. РАССИЛКА ЮБОРИШ ====================
@router.callback_query(F.data == "admin_broadcast")
async def start_broadcast(callback: CallbackQuery, state: FSMContext):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    users = get_all_users()
    await state.set_state(BroadcastState.waiting_for_text)
    if callback.message:
        await callback.message.answer(
            f"📢 <b>Рассилка юбориш</b>\n\n"
            f"Базадаги фойдаланувчилар сони: <b>{len(users)}</b>\n"
            "Барча фойдаланувчиларга юбориладиган хабар матнини киритинг (бекор қилиш: /cancel):",
            parse_mode="HTML",
        )
    await callback.answer()


@router.message(BroadcastState.waiting_for_text)
async def process_broadcast(message: Message, state: FSMContext):
    if not message.from_user or not is_admin(message.from_user.id):
        return

    if not message.text or not message.text.strip():
        await message.answer("Илтимос, рассилка учун матн киритинг.")
        return

    await state.clear()
    users = get_all_users()
    if not users:
        await message.answer("Базада фойдаланувчилар йўқ.", reply_markup=back_to_menu_keyboard())
        return

    safe_text = html.escape(message.text.strip())
    sent = 0
    failed = 0

    status_msg = await message.answer(f"⏳ Рассилка юборилмоқда (0 / {len(users)})...")

    for u in users:
        uid = u.get("id")
        if not uid:
            continue
        try:
            await message.bot.send_message(
                chat_id=int(uid),
                text=f"📢 <b>Янгилик / Эълон:</b>\n\n{safe_text}",
                parse_mode="HTML",
            )
            sent += 1
        except Exception:
            failed += 1
        await asyncio.sleep(0.05)

    await status_msg.edit_text(
        f"✅ <b>Рассилка якунланди!</b>\n\n"
        f"📨 Юборилди: <b>{sent}</b>\n"
        f"⚠️ Етиб бормади: <b>{failed}</b>",
        parse_mode="HTML",
        reply_markup=back_to_menu_keyboard(),
    )


# ==================== 5. ВАКАНСИЯЛАР МОДЕРАЦИЯСИ ====================
@router.message(Command("pending"))
async def pending_command(message: Message):
    if not message.from_user or not is_admin(message.from_user.id):
        return

    jobs = await get_jobs(status="pending", limit=50)
    if not jobs:
        await message.answer("⏳ Нет вакансий на модерации", reply_markup=back_to_menu_keyboard())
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
        await message.answer("Нет одобренных вакансий", reply_markup=back_to_menu_keyboard())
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

    job_id = _extract_id(callback.data)
    if job_id is None:
        await callback.answer("Некорректный ID вакансии", show_alert=True)
        return

    ok = await approve_job(job_id)
    if callback.message:
        if ok:
            await callback.message.edit_reply_markup(reply_markup=None)
            await callback.message.answer("✅ Вакансия одобрена и опубликована в мини-приложении")
        else:
            await callback.message.answer("Вакансия не найдена")
    await callback.answer()


@router.callback_query(F.data.startswith("reject:"))
async def reject_button(callback: CallbackQuery):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    job_id = _extract_id(callback.data)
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

    job_id = _extract_id(callback.data)
    if job_id is None:
        await callback.answer("Некорректный ID вакансии", show_alert=True)
        return

    await delete_job(job_id)
    if callback.message:
        await callback.message.edit_reply_markup(reply_markup=None)
        await callback.message.answer("🗑 Вакансия удалена")
    await callback.answer()
