from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton


def admin_main_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🔄 Парс (Админга)", callback_data="admin_parse"),
                InlineKeyboardButton(text="⏳ Кутилаётганлар", callback_data="admin_pending"),
            ],
            [
                InlineKeyboardButton(text="📂 Манбалар / Вакансиялар", callback_data="admin_sources"),
                InlineKeyboardButton(text="✅ Тасдиқланганлар", callback_data="admin_approved"),
            ],
        ]
    )


def moderation_keyboard(job_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Иловага ўтказиш", callback_data=f"approve_job:{job_id}"),
                InlineKeyboardButton(text="❌ Ўчириш", callback_data=f"reject_job:{job_id}"),
            ]
        ]
    )
