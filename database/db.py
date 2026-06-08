"""Слой доступа к данным (SQLite, схема — раздел 2.4 курсовой работы)."""
from datetime import datetime
from typing import Optional, List, Dict, Any

import aiosqlite

from config import DATABASE_PATH


_SCHEMA = """
CREATE TABLE IF NOT EXISTS Users (
    user_id    INTEGER PRIMARY KEY,
    username   TEXT,
    full_name  TEXT,
    balance    REAL    NOT NULL DEFAULT 0,
    rating     INTEGER NOT NULL DEFAULT 0,
    created_at TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS Deals (
    deal_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    seller_id   INTEGER REFERENCES Users(user_id),
    buyer_id    INTEGER REFERENCES Users(user_id),
    amount      REAL    NOT NULL,
    description TEXT    NOT NULL,
    status      TEXT    NOT NULL,
    arbiter_id  INTEGER,
    created_at  TEXT    NOT NULL,
    updated_at  TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS Transactions (
    tx_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    deal_id     INTEGER NOT NULL REFERENCES Deals(deal_id),
    user_id     INTEGER NOT NULL REFERENCES Users(user_id),
    type        TEXT    NOT NULL,
    amount      REAL    NOT NULL,
    external_id TEXT,
    status      TEXT    NOT NULL,
    created_at  TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_deals_seller ON Deals(seller_id);
CREATE INDEX IF NOT EXISTS idx_deals_buyer ON Deals(buyer_id);
CREATE INDEX IF NOT EXISTS idx_tx_deal ON Transactions(deal_id);
"""


def _now() -> str:
    return datetime.utcnow().isoformat(timespec="seconds")


async def init_db() -> None:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute("PRAGMA foreign_keys = ON")
        await db.executescript(_SCHEMA)
        await db.commit()


# ---------- Users ----------

async def upsert_user(user_id: int, username: Optional[str], full_name: str) -> Dict[str, Any]:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM Users WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        if row is None:
            await db.execute(
                "INSERT INTO Users (user_id, username, full_name, balance, rating, created_at) "
                "VALUES (?, ?, ?, 0, 0, ?)",
                (user_id, username, full_name, _now()),
            )
            await db.commit()
            cur = await db.execute("SELECT * FROM Users WHERE user_id = ?", (user_id,))
            row = await cur.fetchone()
            return dict(row)
        if row["username"] != username or row["full_name"] != full_name:
            await db.execute(
                "UPDATE Users SET username = ?, full_name = ? WHERE user_id = ?",
                (username, full_name, user_id),
            )
            await db.commit()
            cur = await db.execute("SELECT * FROM Users WHERE user_id = ?", (user_id,))
            row = await cur.fetchone()
        return dict(row)


async def get_user(user_id: int) -> Optional[Dict[str, Any]]:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM Users WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def get_user_by_username(username: str) -> Optional[Dict[str, Any]]:
    uname = username.lstrip("@").lower()
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM Users WHERE LOWER(username) = ?", (uname,),
        )
        row = await cur.fetchone()
        return dict(row) if row else None


async def add_balance(user_id: int, amount: float) -> None:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "UPDATE Users SET balance = balance + ? WHERE user_id = ?",
            (amount, user_id),
        )
        await db.commit()


async def add_rating(user_id: int, delta: int) -> None:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "UPDATE Users SET rating = rating + ? WHERE user_id = ?",
            (delta, user_id),
        )
        await db.commit()


# ---------- Deals ----------

async def create_deal(
    seller_id: Optional[int],
    buyer_id: Optional[int],
    amount: float,
    description: str,
    status: str,
) -> int:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cur = await db.execute(
            "INSERT INTO Deals (seller_id, buyer_id, amount, description, status, "
            "arbiter_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, NULL, ?, ?)",
            (seller_id, buyer_id, amount, description, status, _now(), _now()),
        )
        await db.commit()
        return cur.lastrowid


async def get_deal(deal_id: int) -> Optional[Dict[str, Any]]:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM Deals WHERE deal_id = ?", (deal_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def list_user_deals(user_id: int) -> List[Dict[str, Any]]:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM Deals WHERE seller_id = ? OR buyer_id = ? "
            "ORDER BY deal_id DESC",
            (user_id, user_id),
        )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]


async def update_deal_status(deal_id: int, status: str) -> None:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "UPDATE Deals SET status = ?, updated_at = ? WHERE deal_id = ?",
            (status, _now(), deal_id),
        )
        await db.commit()


async def set_deal_party(deal_id: int, role: str, user_id: int) -> None:
    column = "seller_id" if role == "seller" else "buyer_id"
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            f"UPDATE Deals SET {column} = ?, updated_at = ? WHERE deal_id = ?",
            (user_id, _now(), deal_id),
        )
        await db.commit()


async def set_deal_arbiter(deal_id: int, arbiter_id: int) -> None:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "UPDATE Deals SET arbiter_id = ?, updated_at = ? WHERE deal_id = ?",
            (arbiter_id, _now(), deal_id),
        )
        await db.commit()


# ---------- Transactions ----------

async def add_transaction(
    deal_id: int,
    user_id: int,
    type_: str,
    amount: float,
    external_id: Optional[str],
    status: str,
) -> int:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cur = await db.execute(
            "INSERT INTO Transactions (deal_id, user_id, type, amount, external_id, "
            "status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (deal_id, user_id, type_, amount, external_id, status, _now()),
        )
        await db.commit()
        return cur.lastrowid


async def update_transaction_status(
    tx_id: int, status: str, external_id: Optional[str] = None,
) -> None:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        if external_id is None:
            await db.execute(
                "UPDATE Transactions SET status = ? WHERE tx_id = ?",
                (status, tx_id),
            )
        else:
            await db.execute(
                "UPDATE Transactions SET status = ?, external_id = ? WHERE tx_id = ?",
                (status, external_id, tx_id),
            )
        await db.commit()


async def get_pending_deposit(deal_id: int) -> Optional[Dict[str, Any]]:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM Transactions WHERE deal_id = ? AND type = 'deposit' "
            "AND status = 'pending' ORDER BY tx_id DESC LIMIT 1",
            (deal_id,),
        )
        row = await cur.fetchone()
        return dict(row) if row else None


async def list_pending_deposits() -> List[Dict[str, Any]]:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM Transactions WHERE type = 'deposit' AND status = 'pending'"
        )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]


async def list_deal_transactions(deal_id: int) -> List[Dict[str, Any]]:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM Transactions WHERE deal_id = ? ORDER BY tx_id",
            (deal_id,),
        )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]


# ---------- Acceptance tracking (хранится в Transactions как type='accept') ----------

async def record_accept(deal_id: int, user_id: int) -> None:
    """Фиксирует факт принятия сделки одной из сторон (если ещё не фиксировался)."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cur = await db.execute(
            "SELECT 1 FROM Transactions WHERE deal_id = ? AND user_id = ? "
            "AND type = 'accept' LIMIT 1",
            (deal_id, user_id),
        )
        if await cur.fetchone() is not None:
            return
        await db.execute(
            "INSERT INTO Transactions (deal_id, user_id, type, amount, external_id, "
            "status, created_at) VALUES (?, ?, 'accept', 0, NULL, 'done', ?)",
            (deal_id, user_id, _now()),
        )
        await db.commit()


async def list_accepted_user_ids(deal_id: int) -> set:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cur = await db.execute(
            "SELECT DISTINCT user_id FROM Transactions "
            "WHERE deal_id = ? AND type = 'accept'",
            (deal_id,),
        )
        rows = await cur.fetchall()
        return {r[0] for r in rows}


async def clear_accepts(deal_id: int) -> None:
    """Удаляет записи о принятии сделки (например, при отмене)."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "DELETE FROM Transactions WHERE deal_id = ? AND type = 'accept'",
            (deal_id,),
        )
        await db.commit()
