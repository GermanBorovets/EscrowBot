"""Интеграция с CryptoBot (Crypto Pay API).

Поддерживаемые методы (раздел 3.5 курсовой работы):
- createInvoice — выставление счёта покупателю;
- getInvoices   — проверка состояния счёта;
- transfer      — перевод средств продавцу или возврат покупателю.

Переключение testnet/mainnet выполняется заменой базового URL и токена в config.
"""
from typing import Optional, Dict, Any, List
import logging
import uuid

import aiohttp

from config import (
    CRYPTO_PAY_TOKEN, CRYPTO_PAY_BASE_URL, CRYPTO_PAY_ASSET,
    CRYPTO_PAY_DEPOSIT_FEE,
)


log = logging.getLogger(__name__)


def deposit_gross_amount(net_amount: float,
                          fee_rate: float = CRYPTO_PAY_DEPOSIT_FEE) -> float:
    """Сумма счёта (gross), с которой после комиссии CryptoBot останется net_amount.

    CryptoBot удерживает комиссию (по умолчанию 3%) с каждого оплаченного счёта,
    поэтому покупателю выставляется увеличенная сумма, чтобы продавец получил
    ровно сумму сделки.
    """
    if fee_rate <= 0:
        return round(float(net_amount), 6)
    if fee_rate >= 1.0:
        raise ValueError("Fee rate must be in [0, 1)")
    return round(float(net_amount) / (1.0 - fee_rate), 6)


class CryptoPayError(Exception):
    def __init__(self, message: str, name: Optional[str] = None):
        super().__init__(message)
        self.name = name  # код ошибки CryptoBot (например, CANNOT_ATTACH_COMMENT)


class CryptoPayClient:
    def __init__(self, token: str = CRYPTO_PAY_TOKEN, base_url: str = CRYPTO_PAY_BASE_URL):
        self._token = token
        self._base_url = base_url.rstrip("/")
        self._session: Optional[aiohttp.ClientSession] = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                headers={"Crypto-Pay-API-Token": self._token},
                timeout=aiohttp.ClientTimeout(total=15),
            )
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def _call(self, method: str, params: Optional[Dict[str, Any]] = None) -> Any:
        url = f"{self._base_url}/{method}"
        session = await self._get_session()
        try:
            async with session.post(url, json=params or {}) as resp:
                data = await resp.json(content_type=None)
        except aiohttp.ClientError as e:
            log.error("Crypto Pay network error: %s", e)
            raise CryptoPayError(f"Сетевая ошибка платёжного шлюза: {e}") from e
        if not isinstance(data, dict) or not data.get("ok"):
            err = data.get("error") if isinstance(data, dict) else data
            log.error("Crypto Pay API error: %s", err)
            # Структурированная ошибка позволяет вызывающему коду реагировать
            # на конкретные ситуации (например, CANNOT_ATTACH_COMMENT).
            err_name = err.get("name") if isinstance(err, dict) else None
            raise CryptoPayError(f"Ошибка платёжного шлюза: {err}", err_name)
        return data.get("result")

    async def get_me(self) -> Dict[str, Any]:
        return await self._call("getMe")

    async def create_invoice(
        self,
        amount: float,
        description: str,
        asset: str = CRYPTO_PAY_ASSET,
        payload: Optional[str] = None,
        expires_in: int = 3600,
    ) -> Dict[str, Any]:
        params = {
            "asset": asset,
            "amount": str(amount),
            "description": description,
            "expires_in": expires_in,
            "allow_anonymous": False,
            "allow_comments": False,
        }
        if payload is not None:
            params["payload"] = payload
        return await self._call("createInvoice", params)

    async def get_invoices(
        self,
        invoice_ids: Optional[List[str]] = None,
        status: Optional[str] = None,
        asset: str = CRYPTO_PAY_ASSET,
    ) -> List[Dict[str, Any]]:
        params: Dict[str, Any] = {"asset": asset, "count": 1000}
        if invoice_ids:
            params["invoice_ids"] = ",".join(str(i) for i in invoice_ids)
        if status:
            params["status"] = status
        result = await self._call("getInvoices", params)
        return result.get("items", []) if isinstance(result, dict) else []

    async def transfer(
        self,
        user_id: int,
        amount: float,
        asset: str = CRYPTO_PAY_ASSET,
        spend_id: Optional[str] = None,
        comment: Optional[str] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "user_id": user_id,
            "asset": asset,
            "amount": str(amount),
            "spend_id": spend_id or uuid.uuid4().hex,
        }
        if comment:
            params["comment"] = comment[:1024]
        try:
            return await self._call("transfer", params)
        except CryptoPayError as e:
            # Приложения CryptoBot моложе 30 дней не могут прикреплять
            # комментарии к переводам — повторяем без комментария.
            if e.name == "CANNOT_ATTACH_COMMENT" and "comment" in params:
                log.warning("CryptoBot: комментарии запрещены для нового приложения, "
                            "повторяем transfer без комментария.")
                params.pop("comment", None)
                return await self._call("transfer", params)
            raise


crypto_client = CryptoPayClient()
