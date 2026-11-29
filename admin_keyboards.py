from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)


def admin_main_reply_kb() -> ReplyKeyboardMarkup:
    """Admin uchun tezkor pastki tugmalar."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="/admin"), KeyboardButton(text="/stats")],
            [KeyboardButton(text="/broadcast"), KeyboardButton(text="/export_users")],
            [KeyboardButton(text="/maintenance on"), KeyboardButton(text="/maintenance off")],
        ],
        resize_keyboard=True,
    )


def admin_menu_kb() -> InlineKeyboardMarkup:
    """Asosiy /admin inline menyusi."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📊 Statistika", callback_data="adm:stats"),
                InlineKeyboardButton(text="📢 Rassilka", callback_data="adm:broadcast"),
            ],
            [
                InlineKeyboardButton(text="👥 Foydalanuvchilar", callback_data="adm:users_menu"),
                InlineKeyboardButton(text="📥 Eksport", callback_data="adm:export"),
            ],
            [
                InlineKeyboardButton(text="📢 Kanalni sozlash", callback_data="adm:set_channel_hint"),
                InlineKeyboardButton(text="🗑 Kanalni o‘chirish", callback_data="adm:del_channel"),
            ],
            [
                InlineKeyboardButton(text="🛠 Texnik rejim: ON", callback_data="adm:maint:on"),
                InlineKeyboardButton(text="✅ Texnik rejim: OFF", callback_data="adm:maint:off"),
            ],
        ]
    )


def user_manage_kb(target_user_id: int, is_banned: bool) -> InlineKeyboardMarkup:
    """Muayyan foydalanuvchini boshqarish tugmalari."""
    ban_btn = (
        InlineKeyboardButton(text="🔓 Blokdan chiqarish", callback_data=f"adm:unban:{target_user_id}")
        if is_banned
        else InlineKeyboardButton(text="🚫 Bloklash", callback_data=f"adm:ban:{target_user_id}")
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [ban_btn],
            [
                InlineKeyboardButton(text="➕ +100 balans", callback_data=f"adm:bal:{target_user_id}:100"),
                InlineKeyboardButton(text="➖ -100 balans", callback_data=f"adm:bal:{target_user_id}:-100"),
            ],
            [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="adm:back")],
        ]
    )


def users_sort_kb(current_sort: str = "id_desc") -> InlineKeyboardMarkup:
    """Foydalanuvchilar ro‘yxati uchun maxsus sortirovka tugmalari."""
    def mark(key: str, label: str) -> str:
        return f"✅ {label}" if current_sort == key else label

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=mark("balance_desc", "💰 Balans (ko‘pdan kamga)"), callback_data="sort:users:balance_desc"),
                InlineKeyboardButton(text=mark("balance_asc", "💸 Balans (kamdan ko‘pga)"), callback_data="sort:users:balance_asc"),
            ],
            [
                InlineKeyboardButton(text=mark("id_desc", "🆕 Yangilari"), callback_data="sort:users:id_desc"),
                InlineKeyboardButton(text=mark("id_asc", "🕰 Eskilari"), callback_data="sort:users:id_asc"),
            ],
            [
                InlineKeyboardButton(text=mark("active", "🟢 Faollar"), callback_data="sort:users:active"),
                InlineKeyboardButton(text=mark("banned", "🔴 Bloklanganlar"), callback_data="sort:users:banned"),
            ],
            [InlineKeyboardButton(text="⬅️ Admin menyu", callback_data="adm:back")],
        ]
    )
