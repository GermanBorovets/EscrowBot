import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")

CRYPTO_PAY_TOKEN = os.getenv("CRYPTO_PAY_TOKEN", "")
CRYPTO_PAY_NETWORK = os.getenv("CRYPTO_PAY_NETWORK", "testnet").lower()
CRYPTO_PAY_ASSET = os.getenv("CRYPTO_PAY_ASSET", "USDT").upper()

# Доля комиссии CryptoBot за приём платежа (3% по умолчанию).
# Счёт покупателю выставляется с учётом этой комиссии, чтобы после её
# вычитания у бота на балансе оказалась ровно сумма сделки.
try:
    CRYPTO_PAY_DEPOSIT_FEE = float(os.getenv("CRYPTO_PAY_DEPOSIT_FEE", "0.03"))
except ValueError:
    CRYPTO_PAY_DEPOSIT_FEE = 0.03
if not (0.0 <= CRYPTO_PAY_DEPOSIT_FEE < 1.0):
    raise ValueError("CRYPTO_PAY_DEPOSIT_FEE must be in [0, 1)")

CRYPTO_PAY_BASE_URLS = {
    "testnet": "https://testnet-pay.crypt.bot/api",
    "mainnet": "https://pay.crypt.bot/api",
}
if CRYPTO_PAY_NETWORK not in CRYPTO_PAY_BASE_URLS:
    raise ValueError(f"CRYPTO_PAY_NETWORK must be 'testnet' or 'mainnet', got {CRYPTO_PAY_NETWORK!r}")
CRYPTO_PAY_BASE_URL = CRYPTO_PAY_BASE_URLS[CRYPTO_PAY_NETWORK]

ARBITER_IDS = {
    int(x) for x in os.getenv("ARBITER_IDS", "").split(",") if x.strip().lstrip("-").isdigit()
}

DATABASE_PATH = os.getenv("DATABASE_PATH", "escrow.db")

INVOICE_POLL_INTERVAL = int(os.getenv("INVOICE_POLL_INTERVAL", "5"))
