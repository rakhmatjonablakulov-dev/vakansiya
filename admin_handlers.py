import csv
import io
from aiogram import F, Router
from aiogram.filters import BaseFilter, Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from admin_keyboards import (
    admin_main_reply_kb,
    admin_menu_kb,
    user_manage_kb,
    users_sort_kb,
)

router = Router()

ADMIN_IDS = {123456789}  # O'zingizning Telegram ID raqamingizni yozing


class IsAdmin(BaseFilter):
    async def __call__(self, event: Message | CallbackQuery) -> bool:
        user = event.from_user
        return bool(user and user.id in ADMIN_IDS)


class BroadcastState(StatesGroup):
    waiting_for_post = State()


# Vaqtinchalik xotira o'rniga bazangiz (asyncpg / SQLAlchemy) funksiyalarini ulang:
MAINTENANCE_MODE = False
CHANNEL_ID: str | None = None
USERS_DB: dict[int, dict] = {
    1001: {"id": 1001, "username": "ali_dev", "balance": 500, "banned": False, "joined": "2026-11-20"},
    1002: {"id": 1002, "username": "vali_pro", "balance": 1200, "banned": False, "joined": "2026-11-25"},
    1003: {"id": 1003, "username": "spam_acc", "balance": -50, "banned": True, "joined": "2026-11-10"},
}


async def render_sorted_users(sort_key: str) -> str:
    users = list(USERS_DB.values())

    if sort_key == "balance_desc":
        users.sort(key=lambda u: u["balance"], reverse=True)
    elif sort_key == "balance_asc":
        users.sort(key=lambda u: u["balance"])
    elif sort_key == "id_asc":
        users.sort(key=lambda u: u["id"])
    elif sort_key == "active":
        users = [u for u in users if not u["banned"]]
    elif sort_key == "banned":
        users = [u for u in users if u["banned"]]
    else:  # id_desc
        users.sort(key=lambda u: u["id"], reverse=True)

    if not users:
        return "Bu saralash bo‘yicha foydalanuvchilar topilmadi."

    lines = [f"<b>Foydalanuvchilar ({len(users)} ta):</b>\n"]
    for u in users[:15]:
        status = "🚫 Blok" if u["banned"] else "✅ Faol"
        lines.append(f"• <code>{u['id']}</code> | @{u['username']} | 💰 <b>{u['balance']}</b> | {status}")
    return "\n".join(lines)


# --- /admin va /stats ---
@router.message(Command("admin"), IsAdmin())
async def cmd_admin(message: Message):
    await message.answer(
        "🛡 <b>Admin panel</b>\nKerakli bo‘limni tanlang:",
        reply_markup=admin_menu_kb(),
        parse_mode="HTML",
    )
    await message.answer("Tezkor tugmalar yoqildi:", reply_markup=admin_main_reply_kb())


@router.message(Command("stats"), IsAdmin())
async def cmd_stats(message: Message):
    total = len(USERS_DB)
    banned = sum(1 for u in USERS_DB.values() if u["banned"])
    active = total - banned
    await message.answer(
        f"📊 <b>Umumiy statistika</b>\n\n"
        f"👥 Jami foydalanuvchilar: <b>{total}</b>\n"
        f"🟢 Faol: <b>{active}</b>\n"
        f"🔴 Bloklangan: <b>{banned}</b>",
        parse_mode="HTML",
    )


# --- /broadcast ---
@router.message(Command("broadcast"), IsAdmin())
async def cmd_broadcast(message: Message, state: FSMContext):
    await state.set_state(BroadcastState.waiting_for_post)
    await message.answer("📢 Barcha foydalanuvchilarga yuboriladigan xabarni (matn, rasm, video yoki post) yuboring:")


@router.message(BroadcastState.waiting_for_post, IsAdmin())
async def process_broadcast(message: Message, state: FSMContext):
    await state.clear()
    sent, failed = 0, 0
    for uid, u in USERS_DB.items():
        if u["banned"]:
            continue
        try:
            await message.copy_to(chat_id=uid)
            sent += 1
        except Exception:
            failed += 1
    await message.answer(f"✅ Rassilka yakunlandi.\nYuborildi: <b>{sent}</b> | Xato: <b>{failed}</b>", parse_mode="HTML")


# --- /user, /ban, /unban, /add_balance ---
@router.message(Command("user"), IsAdmin())
async def cmd_user_info(message: Message, command: CommandObject):
    if not command.args or not command.args.strip().isdigit():
        await message.answer("Foydalanish: <code>/user 123456789</code>", parse_mode="HTML")
        return
    uid = int(command.args.strip())
    u = USERS_DB.get(uid)
    if not u:
        await message.answer("❌ Foydalanuvchi topilmadi.")
        return
    status = "Bloklangan" if u["banned"] else "Faol"
    await message.answer(
        f"👤 <b>Foydalanuvchi ma'lumotlari</b>\n"
        f"ID: <code>{u['id']}</code>\n"
        f"Username: @{u['username']}\n"
        f"Balans: <b>{u['balance']}</b>\n"
        f"Status: <b>{status}</b>\n"
        f"Sana: {u['joined']}",
        reply_markup=user_manage_kb(uid, u["banned"]),
        parse_mode="HTML",
    )


@router.message(Command("ban"), IsAdmin())
async def cmd_ban(message: Message, command: CommandObject):
    if not command.args or not command.args.strip().isdigit():
        await message.answer("Foydalanish: <code>/ban 123456789</code>", parse_mode="HTML")
        return
    uid = int(command.args.strip())
    if uid not in USERS_DB:
        await message.answer("❌ Foydalanuvchi topilmadi.")
        return
    USERS_DB[uid]["banned"] = True
    await message.answer(f"🚫 <code>{uid}</code> bloklandi.", parse_mode="HTML")


@router.message(Command("unban"), IsAdmin())
async def cmd_unban(message: Message, command: CommandObject):
    if not command.args or not command.args.strip().isdigit():
        await message.answer("Foydalanish: <code>/unban 123456789</code>", parse_mode="HTML")
        return
    uid = int(command.args.strip())
    if uid not in USERS_DB:
        await message.answer("❌ Foydalanuvchi topilmadi.")
        return
    USERS_DB[uid]["banned"] = False
    await message.answer(f"🔓 <code>{uid}</code> blokdan chiqarildi.", parse_mode="HTML")


@router.message(Command("add_balance"), IsAdmin())
async def cmd_add_balance(message: Message, command: CommandObject):
    parts = (command.args or "").split()
    if len(parts) != 2 or not parts[0].isdigit():
        await message.answer("Foydalanish: <code>/add_balance 123456789 500</code> yoki <code>-200</code>", parse_mode="HTML")
        return
    uid = int(parts[0])
    try:
        amount = int(parts[1])
    except ValueError:
        await message.answer("❌ Miqdor butun son bo‘lishi kerak.")
        return
    if uid not in USERS_DB:
        await message.answer("❌ Foydalanuvchi topilmadi.")
        return
    USERS_DB[uid]["balance"] += amount
    await message.answer(
        f"💰 <code>{uid}</code> balansi <b>{amount:+d}</b> ga o‘zgardi. Yangi balans: <b>{USERS_DB[uid]['balance']}</b>",
        parse_mode="HTML",
    )


# --- /set_channel, /del_channel, /maintenance, /export_users ---
@router.message(Command("set_channel"), IsAdmin())
async def cmd_set_channel(message: Message, command: CommandObject):
    global CHANNEL_ID
    if not command.args:
        await message.answer("Foydalanish: <code>/set_channel @kanal_nomi</code> yoki <code>-1001234567890</code>", parse_mode="HTML")
        return
    CHANNEL_ID = command.args.strip()
    await message.answer(f"✅ Majburiy obuna kanali o‘rnatildi: <code>{CHANNEL_ID}</code>", parse_mode="HTML")


@router.message(Command("del_channel"), IsAdmin())
async def cmd_del_channel(message: Message):
    global CHANNEL_ID
    CHANNEL_ID = None
    await message.answer("🗑 Majburiy obuna kanali o‘chirildi.")


@router.message(Command("maintenance"), IsAdmin())
async def cmd_maintenance(message: Message, command: CommandObject):
    global MAINTENANCE_MODE
    mode = (command.args or "").strip().lower()
    if mode not in {"on", "off"}:
        await message.answer("Foydalanish: <code>/maintenance on</code> yoki <code>/maintenance off</code>", parse_mode="HTML")
        return
    MAINTENANCE_MODE = mode == "on"
    state_text = "YOQILDI 🛠" if MAINTENANCE_MODE else "O‘CHIRILDI ✅"
    await message.answer(f"Texnik ishlar rejimi: <b>{state_text}</b>", parse_mode="HTML")


@router.message(Command("export_users"), IsAdmin())
async def cmd_export_users(message: Message):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=["id", "username", "balance", "banned", "joined"])
    writer.writeheader()
    writer.writerows(USERS_DB.values())
    file_bytes = buf.getvalue().encode("utf-8")
    doc = BufferedInputFile(file_bytes, filename="users_export.csv")
    await message.answer_document(doc, caption="📥 Foydalanuvchilar ro‘yxati (CSV)")


# --- Callback tugmalar (Admin menyu + Sortirovka) ---
@router.callback_query(F.data == "adm:users_menu", IsAdmin())
async def cb_users_menu(callback: CallbackQuery):
    text = await render_sorted_users("id_desc")
    await callback.message.edit_text(text, reply_markup=users_sort_kb("id_desc"), parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data.startswith("sort:users:"), IsAdmin())
async def cb_sort_users(callback: CallbackQuery):
    sort_key = callback.data.split(":", 2)[2]
    text = await render_sorted_users(sort_key)
    await callback.message.edit_text(text, reply_markup=users_sort_kb(sort_key), parse_mode="HTML")
    await callback.answer("Saralandi")


@router.callback_query(F.data.startswith("adm:bal:"), IsAdmin())
async def cb_quick_balance(callback: CallbackQuery):
    _, _, uid_str, delta_str = callback.data.split(":")
    uid, delta = int(uid_str), int(delta_str)
    if uid in USERS_DB:
        USERS_DB[uid]["balance"] += delta
        u = USERS_DB[uid]
        await callback.message.edit_text(
            f"👤 <b>Foydalanuvchi ma'lumotlari</b>\n"
            f"ID: <code>{u['id']}</code>\n"
            f"Username: @{u['username']}\n"
            f"Balans: <b>{u['balance']}</b>\n"
            f"Status: <b>{'Bloklangan' if u['banned'] else 'Faol'}</b>\n"
            f"Sana: {u['joined']}",
            reply_markup=user_manage_kb(uid, u["banned"]),
            parse_mode="HTML",
        )
    await callback.answer("Balans yangilandi")


@router.callback_query(F.data == "adm:back", IsAdmin())
async def cb_admin_back(callback: CallbackQuery):
    await callback.message.edit_text(
        "🛡 <b>Admin panel</b>\nKerakli bo‘limni tanlang:",
        reply_markup=admin_menu_kb(),
        parse_mode="HTML",
    )
    await callback.answer()
