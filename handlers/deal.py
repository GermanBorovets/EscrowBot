"""Обработчики, отвечающие за жизненный цикл сделки."""
import logging
from typing import Optional, Set

from aiogram import Router, F, Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery

from config import CRYPTO_PAY_ASSET, ARBITER_IDS, CRYPTO_PAY_DEPOSIT_FEE
from database import db
from keyboards.common import main_menu_kb, role_select_kb, cancel_dialog_kb
from keyboards.deal import deal_actions_kb, deals_list_kb
from services import crypto
from services.deal_service import (
    DealError, STATUS_CREATED, STATUS_WAITING_JOIN, STATUS_WAITING_PAYMENT,
    STATUS_IN_PROGRESS, STATUS_DELIVERED, STATUS_COMPLETED, STATUS_DISPUTE,
    STATUS_REFUNDED, STATUS_CANCELLED,
    assert_can_transition, format_deal, format_user, is_arbiter, is_participant,
    status_label,
)
from states import CreateDealStates
from handlers.common import smart_send


log = logging.getLogger(__name__)
router = Router(name="deal")


# ============================== /new — диалог создания =============================

@router.message(Command("new"))
async def cmd_new(message: Message, state: FSMContext, bot: Bot) -> None:
    try: await message.delete()
    except Exception: pass
    await _start_new_dialog(bot, message.chat.id, state)


@router.callback_query(F.data == "menu:new")
async def cb_new(call: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    await _start_new_dialog(bot, call.message.chat.id, state)
    await call.answer()


async def _start_new_dialog(bot: Bot, chat_id: int, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(CreateDealStates.waiting_role)
    await smart_send(bot, chat_id, "Создание сделки. Выберите вашу роль:",
                      reply_markup=role_select_kb())


@router.callback_query(CreateDealStates.waiting_role, F.data.startswith("role:"))
async def on_role(call: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    role = call.data.split(":", 1)[1]
    if role not in ("seller", "buyer"):
        await call.answer("Неверная роль."); return
    await state.update_data(creator_role=role)
    await state.set_state(CreateDealStates.waiting_amount)
    fee_pct = round(CRYPTO_PAY_DEPOSIT_FEE * 100, 4)
    await smart_send(
        bot, call.message.chat.id,
        f"Сумма сделки в <b>{CRYPTO_PAY_ASSET}</b> — её получит продавец после "
        f"исполнения (например, <code>10.5</code>).\n\n"
        f"💸 CryptoBot удерживает комиссию {fee_pct}% при пополнении. "
        f"Бот автоматически добавит её к счёту покупателю, поэтому "
        f"продавец получит ровно указанную сумму.",
        reply_markup=cancel_dialog_kb(),
    )
    await call.answer()


@router.message(CreateDealStates.waiting_amount, F.text)
async def on_amount(message: Message, state: FSMContext, bot: Bot) -> None:
    raw = (message.text or "").replace(",", ".").strip()
    try: await message.delete()
    except Exception: pass
    try:
        amount = float(raw)
    except ValueError:
        await smart_send(bot, message.chat.id, "Введите корректное число (например, 10.5).",
                          reply_markup=cancel_dialog_kb())
        return
    if amount <= 0:
        await smart_send(bot, message.chat.id, "Сумма должна быть больше нуля.",
                          reply_markup=cancel_dialog_kb())
        return
    await state.update_data(amount=amount)
    await state.set_state(CreateDealStates.waiting_description)
    await smart_send(
        bot, message.chat.id,
        "Опишите условия сделки (что передаётся / какая услуга):",
        reply_markup=cancel_dialog_kb(),
    )


@router.message(CreateDealStates.waiting_description, F.text)
async def on_description(message: Message, state: FSMContext, bot: Bot) -> None:
    desc = (message.text or "").strip()
    try: await message.delete()
    except Exception: pass
    if not desc:
        await smart_send(bot, message.chat.id, "Описание не должно быть пустым.",
                          reply_markup=cancel_dialog_kb())
        return
    if len(desc) > 1000:
        await smart_send(bot, message.chat.id, "Описание слишком длинное (макс. 1000 символов).",
                          reply_markup=cancel_dialog_kb())
        return
    await state.update_data(description=desc)
    await state.set_state(CreateDealStates.waiting_counterparty)
    await smart_send(
        bot, message.chat.id,
        "Укажите второго участника — Telegram ID (число) или @username.\n"
        "Если пользователь не запускал бота, попросите его сделать /start, либо отправьте "
        "ему ссылку-приглашение, которая придёт следующим сообщением.",
        reply_markup=cancel_dialog_kb(),
    )


@router.message(CreateDealStates.waiting_counterparty, F.text)
async def on_counterparty(message: Message, state: FSMContext, bot: Bot) -> None:
    raw = (message.text or "").strip()
    try: await message.delete()
    except Exception: pass
    if not raw:
        await smart_send(bot, message.chat.id, "Введите Telegram ID или @username.",
                          reply_markup=cancel_dialog_kb())
        return

    counterparty: Optional[dict] = None
    counterparty_id_hint: Optional[int] = None
    if raw.lstrip("-").isdigit():
        counterparty_id_hint = int(raw)
        counterparty = await db.get_user(counterparty_id_hint)
    else:
        counterparty = await db.get_user_by_username(raw)

    if counterparty is None and counterparty_id_hint is None:
        await smart_send(
            bot, message.chat.id,
            "Пользователь не найден. Попросите его выполнить /start у бота, "
            "затем повторите ввод (можно указать @username или числовой ID).",
            reply_markup=cancel_dialog_kb(),
        )
        return

    if counterparty is not None and counterparty["user_id"] == message.from_user.id:
        await smart_send(bot, message.chat.id, "Нельзя создать сделку с самим собой.",
                          reply_markup=cancel_dialog_kb())
        return

    data = await state.get_data()
    creator_role = data["creator_role"]
    amount = data["amount"]
    description = data["description"]

    creator_id = message.from_user.id
    other_id = counterparty["user_id"] if counterparty else counterparty_id_hint

    if creator_role == "buyer":
        buyer_id, seller_id = creator_id, other_id
    else:
        seller_id, buyer_id = creator_id, other_id

    deal_id = await db.create_deal(
        seller_id=seller_id, buyer_id=buyer_id,
        amount=amount, description=description, status=STATUS_CREATED,
    )
    await db.update_deal_status(deal_id, STATUS_WAITING_JOIN)
    await state.clear()

    me = await bot.get_me()
    deep_link = f"https://t.me/{me.username}?start=join_{deal_id}"

    await smart_send(
        bot, message.chat.id,
        f"✅ Сделка №{deal_id} создана.\n"
        f"Перешлите ссылку второму участнику, обе стороны должны нажать «Принять участие»:\n"
        f"<code>{deep_link}</code>",
        reply_markup=main_menu_kb(),
    )
    # Сразу показываем создателю карточку сделки с кнопкой «Принять участие».
    await show_deal_card(bot, message.chat.id, deal_id, viewer_id=creator_id)

    # Уведомление контрагенту (если он есть в БД).
    if counterparty is not None:
        try:
            text = (f"📨 Вам предложено участие в сделке №{deal_id}.\n\n"
                    + await format_deal(await db.get_deal(deal_id), CRYPTO_PAY_ASSET))
            accepted_ids = await db.list_accepted_user_ids(deal_id)
            await smart_send(
                bot, counterparty["user_id"], text,
                reply_markup=deal_actions_kb(
                    await db.get_deal(deal_id), counterparty["user_id"],
                    is_arbiter(counterparty["user_id"]), accepted_ids=accepted_ids,
                ),
            )
        except (TelegramBadRequest, TelegramForbiddenError) as e:
            log.warning("Не удалось уведомить контрагента %s: %s",
                        counterparty["user_id"], e)


# ============================== /deals и просмотр сделки =============================

@router.message(Command("deals"))
async def cmd_deals(message: Message, bot: Bot) -> None:
    try: await message.delete()
    except Exception: pass
    await _send_deals_list(bot, message.chat.id, message.from_user.id)


@router.callback_query(F.data == "menu:deals")
async def cb_deals(call: CallbackQuery, bot: Bot) -> None:
    await _send_deals_list(bot, call.message.chat.id, call.from_user.id)
    await call.answer()


async def _send_deals_list(bot: Bot, chat_id: int, user_id: int) -> None:
    deals = await db.list_user_deals(user_id)
    if not deals:
        await smart_send(bot, chat_id, "У вас пока нет сделок.", reply_markup=main_menu_kb())
        return
    lines = ["<b>Ваши сделки:</b>"]
    for d in deals[:20]:
        lines.append(
            f"№{d['deal_id']} · {d['amount']} {CRYPTO_PAY_ASSET} · "
            f"{status_label(d['status'])}"
        )
    await smart_send(bot, chat_id, "\n".join(lines), reply_markup=deals_list_kb(deals))


@router.callback_query(F.data.startswith("deal:show:"))
async def cb_show(call: CallbackQuery, bot: Bot) -> None:
    deal_id = int(call.data.rsplit(":", 1)[1])
    await show_deal_card(bot, call.message.chat.id, deal_id, viewer_id=call.from_user.id)
    await call.answer()


async def show_deal_card(bot: Bot, chat_id: int, deal_id: int,
                          viewer_id: Optional[int] = None) -> None:
    deal = await db.get_deal(deal_id)
    if deal is None:
        await smart_send(bot, chat_id, "Сделка не найдена.", reply_markup=main_menu_kb())
        return
    if viewer_id is None:
        viewer_id = chat_id

    if not is_participant(deal, viewer_id) and not is_arbiter(viewer_id):
        # Исключение: посторонний пользователь не имеет доступа.
        if not (deal["status"] == STATUS_WAITING_JOIN and
                (deal.get("seller_id") == viewer_id or deal.get("buyer_id") == viewer_id)):
            await smart_send(bot, chat_id, "У вас нет доступа к этой сделке.",
                              reply_markup=main_menu_kb())
            return

    invoice_url = None
    # Ссылка на оплату — только покупателю.
    if deal["status"] == STATUS_WAITING_PAYMENT and viewer_id == deal.get("buyer_id"):
        pending = await db.get_pending_deposit(deal_id)
        if pending and pending.get("external_id"):
            invoice_url = await _restore_invoice_url(pending["external_id"])

    accepted_ids: Set[int] = set()
    if deal["status"] == STATUS_WAITING_JOIN:
        accepted_ids = await db.list_accepted_user_ids(deal_id)

    text = await format_deal(deal, CRYPTO_PAY_ASSET)
    if deal["status"] == STATUS_WAITING_JOIN:
        # Маленькая подсказка, кто уже принял.
        accept_lines = []
        for uid, role in (
            (deal.get("seller_id"), "Продавец"),
            (deal.get("buyer_id"), "Покупатель"),
        ):
            if uid is None: continue
            mark = "✅" if uid in accepted_ids else "⏳"
            accept_lines.append(f"{mark} {role}")
        if accept_lines:
            text += "\n\n<b>Принятие сделки:</b>\n" + "\n".join(accept_lines)

    await smart_send(
        bot, chat_id, text,
        reply_markup=deal_actions_kb(
            deal, viewer_id, is_arbiter(viewer_id),
            invoice_url=invoice_url, accepted_ids=accepted_ids,
        ),
    )


async def _restore_invoice_url(invoice_id: str) -> Optional[str]:
    try:
        items = await crypto.crypto_client.get_invoices(invoice_ids=[invoice_id])
    except crypto.CryptoPayError:
        return None
    for it in items:
        if str(it.get("invoice_id")) == str(invoice_id):
            return (it.get("bot_invoice_url") or it.get("mini_app_invoice_url")
                    or it.get("web_app_invoice_url"))
    return None


# ============================== Переходы автомата =============================

@router.callback_query(F.data.startswith("deal:join:"))
async def cb_join(call: CallbackQuery, bot: Bot) -> None:
    deal_id = int(call.data.rsplit(":", 1)[1])
    deal = await db.get_deal(deal_id)
    if deal is None:
        await call.answer("Сделка не найдена.", show_alert=True); return
    viewer = call.from_user.id

    if viewer not in (deal.get("seller_id"), deal.get("buyer_id")):
        await call.answer("Эта сделка не для вас.", show_alert=True); return
    if deal["status"] != STATUS_WAITING_JOIN:
        await call.answer("Этап принятия уже завершён.", show_alert=True); return

    # Фиксируем принятие текущим пользователем.
    accepted = await db.list_accepted_user_ids(deal_id)
    if viewer in accepted:
        await call.answer("Вы уже подтвердили участие. Ожидаем вторую сторону.",
                           show_alert=True)
        return
    await db.record_accept(deal_id, viewer)
    accepted = await db.list_accepted_user_ids(deal_id)

    parties = {deal.get("seller_id"), deal.get("buyer_id")} - {None}
    both_accepted = parties.issubset(accepted)

    if not both_accepted:
        await call.answer("Принятие зафиксировано. Ожидаем вторую сторону.")
        await show_deal_card(bot, call.message.chat.id, deal_id, viewer_id=viewer)
        # Подсказка второй стороне.
        other_id = next(iter(parties - {viewer}), None)
        if other_id is not None:
            who = await format_user(viewer)
            try:
                await smart_send(
                    bot, other_id,
                    f"👀 {who} подтвердил(а) участие в сделке №{deal_id}. "
                    f"Ожидаем вашего подтверждения.",
                    reply_markup=deal_actions_kb(
                        deal, other_id, is_arbiter(other_id), accepted_ids=accepted,
                    ),
                )
            except (TelegramBadRequest, TelegramForbiddenError):
                pass
        return

    # Обе стороны приняли → выставляем счёт.
    try:
        assert_can_transition(deal["status"], STATUS_WAITING_PAYMENT)
    except DealError as e:
        await call.answer(str(e), show_alert=True); return

    # Учитываем комиссию CryptoBot за приём платежа: выставляем счёт на gross,
    # чтобы после удержания комиссии у бота осталась ровно сумма сделки (net).
    invoice_amount = crypto.deposit_gross_amount(deal["amount"])
    fee_amount = round(invoice_amount - deal["amount"], 6)

    try:
        invoice = await crypto.crypto_client.create_invoice(
            amount=invoice_amount,
            description=(f"EscrowBot · сделка №{deal_id}: {deal['description'][:200]}"
                          f" (включая комиссию CryptoBot)"),
            payload=f"deal_{deal_id}",
        )
    except crypto.CryptoPayError as e:
        await call.answer("Ошибка создания счёта.", show_alert=True)
        await smart_send(bot, call.message.chat.id,
                          f"❗ {e}\nСтатус сделки не изменён.",
                          reply_markup=main_menu_kb())
        return

    invoice_id = str(invoice["invoice_id"])
    invoice_url = (invoice.get("bot_invoice_url") or invoice.get("mini_app_invoice_url")
                   or invoice.get("web_app_invoice_url"))
    # В Transactions сохраняем сумму счёта (то, что фактически оплачивает покупатель).
    await db.add_transaction(
        deal_id=deal_id, user_id=int(deal["buyer_id"]), type_="deposit",
        amount=invoice_amount, external_id=invoice_id, status="pending",
    )
    await db.update_deal_status(deal_id, STATUS_WAITING_PAYMENT)
    await call.answer("Обе стороны подтвердили участие. Сделка запущена.")

    deal = await db.get_deal(deal_id)
    fee_pct = round(CRYPTO_PAY_DEPOSIT_FEE * 100, 4)
    buyer_prefix = (
        f"💳 Сделка №{deal_id} запущена. Оплатите счёт через CryptoBot.\n"
        f"Сумма к оплате: <b>{invoice_amount} {CRYPTO_PAY_ASSET}</b> "
        f"(сделка {deal['amount']} + комиссия CryptoBot {fee_pct}% = {fee_amount})."
    )
    seller_prefix = f"💳 Сделка №{deal_id} запущена. Ожидаем оплату покупателем."
    # Раздельные уведомления: ссылка на оплату — только покупателю.
    await _send_deal_card(bot, deal, deal["buyer_id"], invoice_url=invoice_url,
                           prefix=buyer_prefix)
    await _send_deal_card(bot, deal, deal["seller_id"], invoice_url=None,
                           prefix=seller_prefix)


async def _send_deal_card(bot: Bot, deal: dict, chat_id: Optional[int],
                            invoice_url: Optional[str], prefix: str = "") -> None:
    if chat_id is None: return
    accepted_ids = await db.list_accepted_user_ids(deal["deal_id"]) \
        if deal["status"] == STATUS_WAITING_JOIN else set()
    text = (prefix + "\n\n" if prefix else "") + await format_deal(deal, CRYPTO_PAY_ASSET)
    try:
        await smart_send(
            bot, chat_id, text,
            reply_markup=deal_actions_kb(
                deal, chat_id, is_arbiter(chat_id),
                invoice_url=invoice_url, accepted_ids=accepted_ids,
            ),
        )
    except (TelegramBadRequest, TelegramForbiddenError):
        pass


@router.callback_query(F.data.startswith("deal:decline:"))
async def cb_decline(call: CallbackQuery, bot: Bot) -> None:
    deal_id = int(call.data.rsplit(":", 1)[1])
    deal = await db.get_deal(deal_id)
    if deal is None:
        await call.answer("Сделка не найдена.", show_alert=True); return
    if call.from_user.id not in (deal.get("seller_id"), deal.get("buyer_id")):
        await call.answer("Эта сделка не для вас.", show_alert=True); return
    try:
        assert_can_transition(deal["status"], STATUS_CANCELLED)
    except DealError as e:
        await call.answer(str(e), show_alert=True); return
    await db.update_deal_status(deal_id, STATUS_CANCELLED)
    await db.clear_accepts(deal_id)
    await call.answer("Сделка отклонена.")
    deal = await db.get_deal(deal_id)
    who = await format_user(call.from_user.id)
    await _notify_parties_cards(bot, deal,
        text=f"❌ Сделка №{deal_id} отклонена ({who}).")


@router.callback_query(F.data.startswith("deal:cancel:"))
async def cb_cancel(call: CallbackQuery, bot: Bot) -> None:
    deal_id = int(call.data.rsplit(":", 1)[1])
    deal = await db.get_deal(deal_id)
    if deal is None:
        await call.answer("Сделка не найдена.", show_alert=True); return
    if not is_participant(deal, call.from_user.id):
        await call.answer("У вас нет прав на это действие.", show_alert=True); return
    try:
        assert_can_transition(deal["status"], STATUS_CANCELLED)
    except DealError as e:
        await call.answer(str(e), show_alert=True); return
    await db.update_deal_status(deal_id, STATUS_CANCELLED)
    await db.clear_accepts(deal_id)
    await call.answer("Сделка отменена.")
    deal = await db.get_deal(deal_id)
    who = await format_user(call.from_user.id)
    await _notify_parties_cards(bot, deal,
        text=f"🚫 Сделка №{deal_id} отменена ({who}).")


@router.callback_query(F.data.startswith("deal:check_pay:"))
async def cb_check_pay(call: CallbackQuery, bot: Bot) -> None:
    deal_id = int(call.data.rsplit(":", 1)[1])
    deal = await db.get_deal(deal_id)
    if deal is None:
        await call.answer("Сделка не найдена.", show_alert=True); return
    if call.from_user.id != deal.get("buyer_id"):
        await call.answer("Проверять оплату может только покупатель.", show_alert=True); return
    paid = await check_and_mark_payment(bot, deal_id)
    if paid:
        await call.answer("Оплата подтверждена!", show_alert=True)
    else:
        await call.answer("Оплата ещё не поступила.", show_alert=True)


async def check_and_mark_payment(bot: Bot, deal_id: int) -> bool:
    """Проверка статуса счёта в Crypto Pay и перевод сделки в «В работе»."""
    deal = await db.get_deal(deal_id)
    if not deal or deal["status"] != STATUS_WAITING_PAYMENT:
        return False
    pending = await db.get_pending_deposit(deal_id)
    if not pending or not pending.get("external_id"):
        return False
    try:
        items = await crypto.crypto_client.get_invoices(invoice_ids=[pending["external_id"]])
    except crypto.CryptoPayError as e:
        log.warning("getInvoices failed for deal %s: %s", deal_id, e)
        return False
    for it in items:
        if str(it.get("invoice_id")) == str(pending["external_id"]) and it.get("status") == "paid":
            await db.update_transaction_status(pending["tx_id"], "paid")
            await db.update_deal_status(deal_id, STATUS_IN_PROGRESS)
            deal = await db.get_deal(deal_id)
            await _notify_parties_cards(bot, deal,
                text=f"💰 Оплата сделки №{deal_id} получена. Статус: «В работе».\n"
                     f"Продавец — передайте товар/услугу и отметьте исполнение.")
            return True
    return False


@router.callback_query(F.data.startswith("deal:deliver:"))
async def cb_deliver(call: CallbackQuery, bot: Bot) -> None:
    deal_id = int(call.data.rsplit(":", 1)[1])
    deal = await db.get_deal(deal_id)
    if deal is None:
        await call.answer("Сделка не найдена.", show_alert=True); return
    if call.from_user.id != deal.get("seller_id"):
        await call.answer("Только продавец может отметить исполнение.", show_alert=True); return
    try:
        assert_can_transition(deal["status"], STATUS_DELIVERED)
    except DealError as e:
        await call.answer(str(e), show_alert=True); return
    await db.update_deal_status(deal_id, STATUS_DELIVERED)
    await call.answer("Исполнение отмечено.")
    deal = await db.get_deal(deal_id)
    await _notify_parties_cards(bot, deal,
        text=f"📦 Продавец отметил исполнение по сделке №{deal_id}.\n"
             f"Покупатель — подтвердите получение.")


@router.callback_query(F.data.startswith("deal:confirm:"))
async def cb_confirm(call: CallbackQuery, bot: Bot) -> None:
    deal_id = int(call.data.rsplit(":", 1)[1])
    deal = await db.get_deal(deal_id)
    if deal is None:
        await call.answer("Сделка не найдена.", show_alert=True); return
    if call.from_user.id != deal.get("buyer_id"):
        await call.answer("Только покупатель может подтвердить получение.", show_alert=True); return
    try:
        assert_can_transition(deal["status"], STATUS_COMPLETED)
    except DealError as e:
        await call.answer(str(e), show_alert=True); return
    ok = await _payout_seller(bot, deal_id)
    if ok:
        await call.answer("Сделка завершена.")
    else:
        await call.answer("Не удалось выполнить перевод. Статус сделки не изменён.",
                           show_alert=True)


async def _payout_seller(bot: Bot, deal_id: int) -> bool:
    deal = await db.get_deal(deal_id)
    if not deal: return False
    try:
        await crypto.crypto_client.transfer(
            user_id=int(deal["seller_id"]), amount=deal["amount"],
            comment=f"EscrowBot deal #{deal_id} payout",
        )
    except crypto.CryptoPayError as e:
        log.error("Payout failed for deal %s: %s", deal_id, e)
        await _notify_parties_cards(bot, deal,
            text=f"❗ Ошибка перевода: {e}\nСтатус сделки не изменён.")
        return False
    await db.add_transaction(
        deal_id=deal_id, user_id=int(deal["seller_id"]), type_="payout",
        amount=deal["amount"], external_id=None, status="done",
    )
    await db.add_balance(int(deal["seller_id"]), deal["amount"])
    await db.add_rating(int(deal["seller_id"]), 1)
    await db.add_rating(int(deal["buyer_id"]), 1)
    await db.update_deal_status(deal_id, STATUS_COMPLETED)
    deal = await db.get_deal(deal_id)
    await _notify_parties_cards(bot, deal,
        text=f"✅ Сделка №{deal_id} завершена. Средства переведены продавцу.")
    return True


@router.callback_query(F.data.startswith("deal:dispute:"))
async def cb_dispute(call: CallbackQuery, bot: Bot) -> None:
    deal_id = int(call.data.rsplit(":", 1)[1])
    deal = await db.get_deal(deal_id)
    if deal is None:
        await call.answer("Сделка не найдена.", show_alert=True); return
    if not is_participant(deal, call.from_user.id):
        await call.answer("У вас нет прав на это действие.", show_alert=True); return
    try:
        assert_can_transition(deal["status"], STATUS_DISPUTE)
    except DealError as e:
        await call.answer(str(e), show_alert=True); return
    await db.update_deal_status(deal_id, STATUS_DISPUTE)
    await call.answer("Спор открыт. Ожидайте решения арбитра.")
    deal = await db.get_deal(deal_id)
    await _notify_parties_cards(bot, deal,
        text=f"⚖️ По сделке №{deal_id} открыт спор. Арбитр уведомлён.")
    for arb_id in ARBITER_IDS:
        try:
            text = (f"⚖️ <b>Новый спор</b> по сделке №{deal_id}.\n\n"
                    + await format_deal(deal, CRYPTO_PAY_ASSET))
            await smart_send(
                bot, arb_id, text,
                reply_markup=deal_actions_kb(deal, arb_id, is_arbiter=True),
            )
        except (TelegramBadRequest, TelegramForbiddenError) as e:
            log.warning("Не удалось уведомить арбитра %s: %s", arb_id, e)


# ============================== Утилиты =============================

async def _notify_parties_cards(bot: Bot, deal: dict, text: str) -> None:
    """Шлёт уведомление + карточку каждой стороне (ссылка на оплату — только покупателю)."""
    for uid in {deal.get("seller_id"), deal.get("buyer_id")}:
        if uid is None: continue
        invoice_url = None
        if deal["status"] == STATUS_WAITING_PAYMENT and uid == deal.get("buyer_id"):
            pending = await db.get_pending_deposit(deal["deal_id"])
            if pending and pending.get("external_id"):
                invoice_url = await _restore_invoice_url(pending["external_id"])
        await _send_deal_card(bot, deal, uid, invoice_url=invoice_url, prefix=text)


__all__ = ["router", "check_and_mark_payment", "show_deal_card"]
