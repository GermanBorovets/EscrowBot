from aiogram.types import (
    InlineKeyboardButton, InlineKeyboardMarkup,
    KeyboardButton, ReplyKeyboardMarkup,
)


MAIN_MENU_BUTTON_TEXT = "🏠 Главное меню"


def main_menu_kb() -> InlineKeyboardMarkup:
    """Инлайн-меню (показывается в сообщении)."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🆕 Новая сделка", callback_data="menu:new")],
        [InlineKeyboardButton(text="📋 Мои сделки", callback_data="menu:deals")],
        [InlineKeyboardButton(text="👤 Личный кабинет", callback_data="menu:profile")],
        [InlineKeyboardButton(text="ℹ️ Справка", callback_data="menu:help")],
    ])


def main_menu_reply_kb() -> ReplyKeyboardMarkup:
    """Постоянная кнопка «Главное меню» внизу чата."""
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=MAIN_MENU_BUTTON_TEXT)]],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Меню или ответ боту…",
    )


def role_select_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🛒 Я покупатель", callback_data="role:buyer"),
            InlineKeyboardButton(text="📦 Я продавец", callback_data="role:seller"),
        ],
        [InlineKeyboardButton(text="✖️ Отмена", callback_data="cancel_dialog")],
    ])


def cancel_dialog_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✖️ Отмена", callback_data="cancel_dialog")],
    ])
