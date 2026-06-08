"""Бизнес-логика жизненного цикла сделки.

Реализация конечного автомата сделки (раздел 2.3.1 и Таблица 7) с контролем
допустимости переходов и прав доступа (раздел А.4.1 ТЗ).
"""
from html import escape
from typing import Dict, Set, Optional

from config import ARBITER_IDS
from database import db as _db


# Коды состояний (хранятся в Deals.status) и их человекочитаемые названия.
STATUS_CREATED = "created"
STATUS_WAITING_JOIN = "waiting_join"
STATUS_WAITING_PAYMENT = "waiting_payment"
STATUS_IN_PROGRESS = "in_progress"
STATUS_DELIVERED = "delivered"
STATUS_COMPLETED = "completed"
STATUS_DISPUTE = "dispute"
STATUS_REFUNDED = "refunded"
STATUS_CANCELLED = "cancelled"

STATUS_LABELS: Dict[str, str] = {
    STATUS_CREATED: "Создана",
    STATUS_WAITING_JOIN: "Ожидание присоединения",
    STATUS_WAITING_PAYMENT: "Ожидание оплаты",
    STATUS_IN_PROGRESS: "В работе",
    STATUS_DELIVERED: "Исполнено продавцом",
    STATUS_COMPLETED: "Завершена",
    STATUS_DISPUTE: "Арбитраж",
    STATUS_REFUNDED: "Возврат",
    STATUS_CANCELLED: "Отменена",
}

ACTIVE_STATUSES: Set[str] = {
    STATUS_CREATED, STATUS_WAITING_JOIN, STATUS_WAITING_PAYMENT,
    STATUS_IN_PROGRESS, STATUS_DELIVERED, STATUS_DISPUTE,
}
FINAL_STATUSES: Set[str] = {STATUS_COMPLETED, STATUS_REFUNDED, STATUS_CANCELLED}

# Допустимые переходы автомата (см. Таблицу 7 курсовой работы).
ALLOWED_TRANSITIONS: Dict[str, Set[str]] = {
    STATUS_CREATED: {STATUS_WAITING_JOIN, STATUS_CANCELLED},
    STATUS_WAITING_JOIN: {STATUS_WAITING_PAYMENT, STATUS_CANCELLED},
    STATUS_WAITING_PAYMENT: {STATUS_IN_PROGRESS, STATUS_CANCELLED},
    STATUS_IN_PROGRESS: {STATUS_DELIVERED, STATUS_DISPUTE},
    STATUS_DELIVERED: {STATUS_COMPLETED, STATUS_DISPUTE},
    STATUS_DISPUTE: {STATUS_COMPLETED, STATUS_REFUNDED},
    STATUS_COMPLETED: set(),
    STATUS_REFUNDED: set(),
    STATUS_CANCELLED: set(),
}


class DealError(Exception):
    """Ошибка нарушения бизнес-правил сделки."""


def status_label(code: str) -> str:
    return STATUS_LABELS.get(code, code)


def is_arbiter(user_id: int) -> bool:
    return user_id in ARBITER_IDS


def is_participant(deal: dict, user_id: int) -> bool:
    return user_id == deal.get("seller_id") or user_id == deal.get("buyer_id")


def assert_can_transition(current: str, target: str) -> None:
    if target not in ALLOWED_TRANSITIONS.get(current, set()):
        raise DealError(
            f"Недопустимый переход: «{status_label(current)}» → «{status_label(target)}»"
        )


def role_of(deal: dict, user_id: int) -> Optional[str]:
    if deal.get("seller_id") == user_id:
        return "seller"
    if deal.get("buyer_id") == user_id:
        return "buyer"
    if is_arbiter(user_id):
        return "arbiter"
    return None


async def format_user(user_id: Optional[int]) -> str:
    """Имя пользователя со ссылкой на профиль и ID в скобках.

    Используется при отображении продавца / покупателя / арбитра в карточке сделки.
    """
    if user_id is None:
        return "—"
    user = await _db.get_user(user_id)
    if user is None:
        return f"<code>{user_id}</code>"
    name = user.get("full_name") or user.get("username") or "Пользователь"
    name = escape(str(name))
    return f'<a href="tg://user?id={user_id}">{name}</a> (<code>{user_id}</code>)'


async def format_deal(deal: dict, asset: str) -> str:
    seller_str = await format_user(deal.get("seller_id"))
    buyer_str = await format_user(deal.get("buyer_id"))
    desc = escape(str(deal.get("description") or ""))
    lines = [
        f"<b>Сделка №{deal['deal_id']}</b>",
        f"Статус: <b>{status_label(deal['status'])}</b>",
        f"Сумма: <b>{deal['amount']} {asset}</b>",
        f"Описание: {desc}",
        f"Продавец: {seller_str}",
        f"Покупатель: {buyer_str}",
    ]
    if deal.get("arbiter_id"):
        arbiter_str = await format_user(deal["arbiter_id"])
        lines.append(f"Арбитр: {arbiter_str}")
    return "\n".join(lines)
