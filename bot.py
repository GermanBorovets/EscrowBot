"""Точка входа Telegram-бота «EscrowBot».

Инициализирует диспетчер aiogram, подключает обработчики, запускает long polling
и фоновую задачу проверки оплаты счетов в Crypto Pay (раздел 3.5 курсовой работы).
"""
import asyncio
import logging

from aiogram import Bot, Dispatcher, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from config import BOT_TOKEN, CRYPTO_PAY_TOKEN, INVOICE_POLL_INTERVAL, CRYPTO_PAY_NETWORK
from database import db
from handlers import setup_routers
from handlers.deal import check_and_mark_payment
from services import crypto


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("escrowbot")


async def invoice_poller(bot: Bot) -> None:
    """Периодически проверяет оплату по всем висящим счетам Crypto Pay."""
    while True:
        try:
            pending = await db.list_pending_deposits()
            for tx in pending:
                try:
                    await check_and_mark_payment(bot, tx["deal_id"])
                except Exception:
                    log.exception("invoice_poller: ошибка для сделки %s", tx["deal_id"])
        except Exception:
            log.exception("invoice_poller: общая ошибка цикла")
        await asyncio.sleep(INVOICE_POLL_INTERVAL)


async def main() -> None:
    if not BOT_TOKEN or BOT_TOKEN.startswith("123456789:PUT"):
        raise RuntimeError("Заполните BOT_TOKEN в .env (получите у @BotFather).")
    if not CRYPTO_PAY_TOKEN or CRYPTO_PAY_TOKEN.startswith("PUT"):
        raise RuntimeError(
            "Заполните CRYPTO_PAY_TOKEN в .env (получите у @CryptoTestnetBot для testnet)."
        )

    await db.init_db()

    bot = Bot(token=BOT_TOKEN,
               default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())

    root = Router()
    setup_routers(root)
    dp.include_router(root)

    # Проверка соединения с Crypto Pay при старте.
    try:
        info = await crypto.crypto_client.get_me()
        log.info("Crypto Pay (%s) подключён: app_id=%s, name=%s",
                  CRYPTO_PAY_NETWORK, info.get("app_id"), info.get("name"))
    except crypto.CryptoPayError as e:
        log.warning("Crypto Pay недоступен при старте: %s", e)

    me = await bot.get_me()
    log.info("Бот @%s запущен. Long polling…", me.username)

    poller_task = asyncio.create_task(invoice_poller(bot))
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        poller_task.cancel()
        try:
            await poller_task
        except asyncio.CancelledError:
            pass
        await crypto.crypto_client.close()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        log.info("Остановлено пользователем.")
