"""Общие команды: /start, /help, /profile и главное меню.

Здесь же расположен общий UX-хелпер `smart_send` для presentation-слоя:
он удаляет предыдущее сообщение бота в чате перед отправкой нового, обеспечивая
режим «одного окна» в диалоге.
"""
from typing import Any, Dict, Optional

from aiogram import Router, F, Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import CommandStart, Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery

from config import CRYPTO_PAY_ASSET, CRYPTO_PAY_DEPOSIT_FEE
from database import db
from keyboards.common import main_menu_kb, main_menu_reply_kb, MAIN_MENU_BUTTON_TEXT
from services.deal_service import is_arbiter


router = Router(name="common")


# ---------- Общий UX-хелпер слоя представления ----------

# ID последнего сообщения бота в каждом чате (для UX «одного окна»).
_last_bot_message: Dict[int, int] = {}


async def smart_send(
    bot: Bot,
    chat_id: int,
    text: str,
    reply_markup: Optional[Any] = None,
    **kwargs,
) -> Optional[Message]:
    """Удаляет предыдущее сообщение бота в чате и отправляет новое.

    Если удаление невозможно (сообщение слишком старое, удалено пользователем
    и т. п.) — молча игнорируем и продолжаем.
    """
    prev_id = _last_bot_message.get(chat_id)
    if prev_id is not None:
        try:
            await bot.delete_message(chat_id, prev_id)
        except (TelegramBadRequest, TelegramForbiddenError):
            pass
    try:
        sent = await bot.send_message(chat_id, text, reply_markup=reply_markup, **kwargs)
    except TelegramForbiddenError:
        return None
    _last_bot_message[chat_id] = sent.message_id
    return sent


def forget_last_message(chat_id: int) -> None:
    _last_bot_message.pop(chat_id, None)


_FEE_PCT = round(CRYPTO_PAY_DEPOSIT_FEE * 100, 4)

HELP_TEXT = (
    "<b>EscrowBot</b> — гарант сделок в Telegram.\n\n"
    "Команды:\n"
    "/start — главное меню\n"
    "/new — создать новую сделку\n"
    "/deals — мои сделки\n"
    "/profile — личный кабинет\n"
    "/help — справка\n\n"
    "Как это работает:\n"
    "1. Создайте сделку, укажите роль, сумму, описание и второго участника.\n"
    "2. Обе стороны нажимают «Принять участие».\n"
    "3. Покупатель оплачивает счёт через CryptoBot — средства задепонированы.\n"
    "4. Продавец отмечает исполнение, покупатель — получение.\n"
    "5. Средства автоматически переводятся продавцу.\n"
    "В случае спора — арбитр выносит решение.\n\n"
    f"💸 <b>Комиссия:</b> CryptoBot удерживает {_FEE_PCT}% при пополнении счёта. "
    f"Бот автоматически увеличивает сумму счёта так, чтобы продавец получил "
    f"ровно сумму сделки. Итоговую сумму к оплате (сделка + комиссия) "
    f"покупатель увидит в карточке оплаты."
)


async def show_main_menu(bot: Bot, chat_id: int, user_id: int, greeting: str = None) -> None:
    text = greeting or "Главное меню:"
    # Сначала отправляем reply-клавиатуру (отдельным невидимым сообщением, если её ещё нет).
    # Чтобы не плодить сообщения, прикрепляем reply-клавиатуру к самому первому сообщению,
    # а inline-меню — к нему же.
    await smart_send(bot, chat_id, text, reply_markup=main_menu_kb())


@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    user = message.from_user
    await db.upsert_user(user.id, user.username, user.full_name)

    # Удаляем сообщение пользователя для чистоты ленты.
    try:
        await message.delete()
    except Exception:
        pass

    # При первом сообщении в сессии прикрепляем reply-клавиатуру «Главное меню».
    await bot.send_message(
        message.chat.id,
        f"👋 Здравствуйте, {user.full_name}!\nИспользуйте кнопку «{MAIN_MENU_BUTTON_TEXT}» внизу для быстрого доступа к меню.",
        reply_markup=main_menu_reply_kb(),
    )

    # Deep link для присоединения к сделке: /start join_<deal_id>
    if command.args and command.args.startswith("join_"):
        try:
            deal_id = int(command.args.split("_", 1)[1])
        except ValueError:
            deal_id = None
        if deal_id is not None:
            from handlers.deal import show_deal_card  # локальный импорт против цикла
            await show_deal_card(bot, message.chat.id, deal_id, viewer_id=user.id)
            return

    await show_main_menu(
        bot, message.chat.id, user.id,
        greeting=(f"Бот гарантированного исполнения сделок (escrow).\n"
                  f"Расчёты ведутся в <b>{CRYPTO_PAY_ASSET}</b> через CryptoBot.\n"
                  f"💸 При пополнении CryptoBot удерживает комиссию {_FEE_PCT}% — "
                  f"она автоматически добавляется к сумме счёта покупателю, "
                  f"продавец получает ровно сумму сделки."),
    )


@router.message(Command("help"))
async def cmd_help(message: Message, bot: Bot) -> None:
    try: await message.delete()
    except Exception: pass
    await smart_send(bot, message.chat.id, HELP_TEXT, reply_markup=main_menu_kb())


@router.message(Command("profile"))
async def cmd_profile(message: Message, bot: Bot) -> None:
    try: await message.delete()
    except Exception: pass
    await _send_profile(bot, message.chat.id, message.from_user.id)


async def _send_profile(bot: Bot, chat_id: int, user_id: int) -> None:
    user = await db.get_user(user_id)
    if user is None:
        await smart_send(bot, chat_id, "Сначала нажмите /start.")
        return
    deals = await db.list_user_deals(user_id)
    active = sum(1 for d in deals if d["status"] not in ("completed", "refunded", "cancelled"))
    finished = len(deals) - active
    role = "Арбитр" if is_arbiter(user_id) else "Пользователь"
    text = (
        f"👤 <b>Личный кабинет</b>\n"
        f"Имя: <a href=\"tg://user?id={user_id}\">{user['full_name']}</a>\n"
        f"Username: @{user['username'] or '—'}\n"
        f"Telegram ID: <code>{user['user_id']}</code>\n"
        f"Роль: {role}\n"
        f"Баланс (внутренний): <b>{user['balance']} {CRYPTO_PAY_ASSET}</b>\n"
        f"Рейтинг: <b>{user['rating']}</b>\n"
        f"Сделок активных: {active}, завершённых: {finished}"
    )
    await smart_send(bot, chat_id, text, reply_markup=main_menu_kb())


# ---------- Обработка нажатий на reply-кнопку «Главное меню» ----------

@router.message(F.text == MAIN_MENU_BUTTON_TEXT)
async def reply_main_menu(message: Message, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    try: await message.delete()
    except Exception: pass
    await show_main_menu(bot, message.chat.id, message.from_user.id)


# ---------- Callback-ы главного меню ----------

@router.callback_query(F.data == "menu:main")
async def cb_main(call: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    await show_main_menu(bot, call.message.chat.id, call.from_user.id)
    await call.answer()


@router.callback_query(F.data == "menu:help")
async def cb_help(call: CallbackQuery, bot: Bot) -> None:
    await smart_send(bot, call.message.chat.id, HELP_TEXT, reply_markup=main_menu_kb())
    await call.answer()


@router.callback_query(F.data == "menu:profile")
async def cb_profile(call: CallbackQuery, bot: Bot) -> None:
    await _send_profile(bot, call.message.chat.id, call.from_user.id)
    await call.answer()


@router.callback_query(F.data == "cancel_dialog")
async def cb_cancel_dialog(call: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    await show_main_menu(bot, call.message.chat.id, call.from_user.id,
                          greeting="Диалог отменён. Главное меню:")
    await call.answer()
