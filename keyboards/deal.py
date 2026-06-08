from typing import Optional, Set

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from services.deal_service import (
    STATUS_WAITING_JOIN, STATUS_WAITING_PAYMENT, STATUS_IN_PROGRESS,
    STATUS_DELIVERED, STATUS_DISPUTE, STATUS_CREATED,
)


def deal_actions_kb(
    deal: dict,
    viewer_id: int,
    is_arbiter: bool,
    invoice_url: Optional[str] = None,
    accepted_ids: Optional[Set[int]] = None,
) -> InlineKeyboardMarkup:
    """Кнопки действий по сделке для конкретного пользователя.

    Сделка переходит в «Ожидание оплаты» только после того, как обе стороны
    нажмут «Принять участие» — поэтому кнопка показывается каждой стороне,
    пока её отметка о принятии не зафиксирована.
    """
    status = deal["status"]
    deal_id = deal["deal_id"]
    seller_id = deal.get("seller_id")
    buyer_id = deal.get("buyer_id")
    accepted_ids = accepted_ids or set()
    rows = []

    if status == STATUS_WAITING_JOIN:
        if viewer_id in (seller_id, buyer_id) and viewer_id not in accepted_ids:
            rows.append([
                InlineKeyboardButton(text="✅ Принять участие",
                                     callback_data=f"deal:join:{deal_id}"),
                InlineKeyboardButton(text="❌ Отклонить",
                                     callback_data=f"deal:decline:{deal_id}"),
            ])

    if status in (STATUS_CREATED, STATUS_WAITING_JOIN, STATUS_WAITING_PAYMENT):
        if viewer_id in (seller_id, buyer_id):
            rows.append([
                InlineKeyboardButton(text="🚫 Отменить сделку",
                                     callback_data=f"deal:cancel:{deal_id}"),
            ])

    if status == STATUS_WAITING_PAYMENT and viewer_id == buyer_id:
        if invoice_url:
            rows.append([InlineKeyboardButton(text="💳 Оплатить", url=invoice_url)])
        rows.append([
            InlineKeyboardButton(text="🔄 Проверить оплату",
                                 callback_data=f"deal:check_pay:{deal_id}"),
        ])

    if status == STATUS_IN_PROGRESS and viewer_id == seller_id:
        rows.append([
            InlineKeyboardButton(text="📦 Отметить исполнение",
                                 callback_data=f"deal:deliver:{deal_id}"),
        ])

    if status == STATUS_DELIVERED and viewer_id == buyer_id:
        rows.append([
            InlineKeyboardButton(text="✅ Подтвердить получение",
                                 callback_data=f"deal:confirm:{deal_id}"),
        ])

    if status in (STATUS_IN_PROGRESS, STATUS_DELIVERED) and viewer_id in (seller_id, buyer_id):
        rows.append([
            InlineKeyboardButton(text="⚖️ Открыть спор",
                                 callback_data=f"deal:dispute:{deal_id}"),
        ])

    if status == STATUS_DISPUTE and is_arbiter:
        rows.append([
            InlineKeyboardButton(text="✅ В пользу продавца",
                                 callback_data=f"deal:arb_seller:{deal_id}"),
            InlineKeyboardButton(text="↩️ В пользу покупателя",
                                 callback_data=f"deal:arb_buyer:{deal_id}"),
        ])

    rows.append([InlineKeyboardButton(text="◀️ В меню", callback_data="menu:main")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def deals_list_kb(deals: list) -> InlineKeyboardMarkup:
    rows = []
    for d in deals[:20]:
        title = f"№{d['deal_id']} · {d['amount']} · {d['status']}"
        rows.append([InlineKeyboardButton(text=title,
                                          callback_data=f"deal:show:{d['deal_id']}")])
    rows.append([InlineKeyboardButton(text="◀️ В меню", callback_data="menu:main")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
