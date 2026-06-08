"""Действия арбитра - разрешение спора."""
import logging

from aiogram import Router, F, Bot
from aiogram.types import CallbackQuery

from config import CRYPTO_PAY_ASSET
from database import db
from keyboards.deal import deal_actions_kb
from services import crypto
from services.deal_service import (
    DealError, STATUS_COMPLETED, STATUS_REFUNDED,
    assert_can_transition, format_deal, is_arbiter,
)
from handlers.common import smart_send


log = logging.getLogger(__name__)
router = Router(name="arbiter")


@router.callback_query(F.data.startswith("deal:arb_seller:"))
async def cb_resolve_seller(call: CallbackQuery, bot: Bot) -> None:
    await _resolve_dispute(call, bot, in_favor_of="seller")


@router.callback_query(F.data.startswith("deal:arb_buyer:"))
async def cb_resolve_buyer(call: CallbackQuery, bot: Bot) -> None:
    await _resolve_dispute(call, bot, in_favor_of="buyer")


async def _resolve_dispute(call: CallbackQuery, bot: Bot, in_favor_of: str) -> None:
    if not is_arbiter(call.from_user.id):
        await call.answer("Эта операция доступна только арбитру.", show_alert=True)
        return
    deal_id = int(call.data.rsplit(":", 1)[1])
    deal = await db.get_deal(deal_id)
    if deal is None:
        await call.answer("Сделка не найдена.", show_alert=True); return

    target_status = STATUS_COMPLETED if in_favor_of == "seller" else STATUS_REFUNDED
    try:
        assert_can_transition(deal["status"], target_status)
    except DealError as e:
        await call.answer(str(e), show_alert=True); return

    await db.set_deal_arbiter(deal_id, call.from_user.id)
    recipient_id = int(deal["seller_id"] if in_favor_of == "seller" else deal["buyer_id"])
    tx_type = "payout" if in_favor_of == "seller" else "refund"

    try:
        await crypto.crypto_client.transfer(
            user_id=recipient_id, amount=deal["amount"],
            comment=f"EscrowBot deal #{deal_id} arbiter ruling ({in_favor_of})",
        )
    except crypto.CryptoPayError as e:
        log.error("Arbiter transfer failed for deal %s: %s", deal_id, e)
        await call.answer("Ошибка перевода. Статус не изменён.", show_alert=True)
        await smart_send(bot, call.message.chat.id, f"❗ {e}")
        return

    await db.add_transaction(
        deal_id=deal_id, user_id=recipient_id, type_=tx_type,
        amount=deal["amount"], external_id=None, status="done",
    )
    if in_favor_of == "seller":
        await db.add_balance(recipient_id, deal["amount"])
    await db.update_deal_status(deal_id, target_status)

    await call.answer("Решение принято.")
    deal = await db.get_deal(deal_id)
    verdict = "в пользу продавца" if in_favor_of == "seller" else "в пользу покупателя"
    text = (
        f"⚖️ Арбитр вынес решение по сделке №{deal_id}: <b>{verdict}</b>.\n\n"
        + await format_deal(deal, CRYPTO_PAY_ASSET)
    )
    for uid in {deal.get("seller_id"), deal.get("buyer_id"), deal.get("arbiter_id")}:
        if uid is None: continue
        try:
            await smart_send(
                bot, uid, text,
                reply_markup=deal_actions_kb(deal, uid, is_arbiter(uid)),
            )
        except Exception:
            pass
