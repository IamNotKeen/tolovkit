"""Where tolovkit keeps provider transactions.

Payme and Click both retry requests and expect the same answer every time, so the
library must remember every transaction. Two stores ship with the package:

* :class:`SQLiteStore` for real projects (stdlib ``sqlite3``, no extra dependencies);
* :class:`MemoryStore` for tests.

Need PostgreSQL? Implement the six methods of :class:`Store` on top of your ORM.
"""
from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import asdict, dataclass, replace

# Transaction states, the same numbers Payme uses.
CREATED = 1
PERFORMED = 2
CANCELLED = -1
CANCELLED_AFTER_PERFORM = -2


def now_ms() -> int:
    return int(time.time() * 1000)


@dataclass(frozen=True)
class Transaction:
    provider: str  # "payme" or "click"
    ext_id: str  # Payme transaction id or Click click_trans_id
    order_id: str
    amount: int  # tiyin
    state: int = CREATED
    create_time: int = 0  # ms, our clock
    perform_time: int = 0
    cancel_time: int = 0
    reason: int | None = None
    provider_time: int = 0  # ms, the provider's clock (Payme "time")
    id: int = 0  # our id, sent back to the provider

    def with_(self, **changes) -> Transaction:
        return replace(self, **changes)


class Store:
    async def get(self, provider: str, ext_id: str) -> Transaction | None:
        raise NotImplementedError

    async def get_by_id(self, provider: str, id: int) -> Transaction | None:
        raise NotImplementedError

    async def add(self, txn: Transaction) -> Transaction:
        """Save a new transaction and return it with ``id`` set."""
        raise NotImplementedError

    async def update(self, txn: Transaction) -> None:
        raise NotImplementedError

    async def active_for_order(self, provider: str, order_id: str) -> Transaction | None:
        """The created (state 1) transaction for this order, if any."""
        raise NotImplementedError

    async def between(self, provider: str, start_ms: int, end_ms: int) -> list[Transaction]:
        """Transactions created in ``[start_ms, end_ms]`` by the provider's clock."""
        raise NotImplementedError


class MemoryStore(Store):
    def __init__(self) -> None:
        self._rows: dict[int, Transaction] = {}
        self._next = 1

    async def get(self, provider, ext_id):
        return next((t for t in self._rows.values() if t.provider == provider and t.ext_id == ext_id), None)

    async def get_by_id(self, provider, id):
        t = self._rows.get(int(id))
        return t if t and t.provider == provider else None

    async def add(self, txn):
        txn = txn.with_(id=self._next)
        self._rows[self._next] = txn
        self._next += 1
        return txn

    async def update(self, txn):
        self._rows[txn.id] = txn

    async def active_for_order(self, provider, order_id):
        return next((t for t in self._rows.values()
                     if t.provider == provider and t.order_id == order_id and t.state == CREATED), None)

    async def between(self, provider, start_ms, end_ms):
        return sorted((t for t in self._rows.values()
                       if t.provider == provider and start_ms <= t.provider_time <= end_ms), key=lambda t: t.provider_time)


_FIELDS = [f for f in Transaction.__dataclass_fields__ if f != "id"]


class SQLiteStore(Store):
    """A small, safe default. Writes are serialized, reads run in a thread."""

    def __init__(self, path: str = "tolovkit.sqlite3") -> None:
        self.path = path
        self._lock = threading.Lock()
        with closing(self._db()) as con, con:
            con.execute(
                "CREATE TABLE IF NOT EXISTS tolovkit_transactions ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT NOT NULL, ext_id TEXT NOT NULL, "
                "order_id TEXT NOT NULL, amount INTEGER NOT NULL, state INTEGER NOT NULL, "
                "create_time INTEGER NOT NULL, perform_time INTEGER NOT NULL DEFAULT 0, "
                "cancel_time INTEGER NOT NULL DEFAULT 0, reason INTEGER, provider_time INTEGER NOT NULL DEFAULT 0, "
                "UNIQUE (provider, ext_id))")
            con.execute("CREATE INDEX IF NOT EXISTS tolovkit_order ON tolovkit_transactions (provider, order_id, state)")

    def _db(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
        return con

    @staticmethod
    def _row(r: sqlite3.Row | None) -> Transaction | None:
        return Transaction(**dict(r)) if r else None

    def _one(self, sql: str, args: tuple) -> Transaction | None:
        with closing(self._db()) as con:
            return self._row(con.execute(sql, args).fetchone())

    async def get(self, provider, ext_id):
        return await asyncio.to_thread(
            self._one, "SELECT * FROM tolovkit_transactions WHERE provider = ? AND ext_id = ?", (provider, ext_id))

    async def get_by_id(self, provider, id):
        return await asyncio.to_thread(
            self._one, "SELECT * FROM tolovkit_transactions WHERE provider = ? AND id = ?", (provider, int(id)))

    def _add(self, txn: Transaction) -> Transaction:
        d = asdict(txn)
        with self._lock, closing(self._db()) as con, con:
            cur = con.execute(
                f"INSERT INTO tolovkit_transactions ({', '.join(_FIELDS)}) VALUES ({', '.join('?' * len(_FIELDS))})",
                tuple(d[f] for f in _FIELDS))
            return txn.with_(id=cur.lastrowid)

    async def add(self, txn):
        return await asyncio.to_thread(self._add, txn)

    def _update(self, txn: Transaction) -> None:
        d = asdict(txn)
        with self._lock, closing(self._db()) as con, con:
            con.execute(f"UPDATE tolovkit_transactions SET {', '.join(f + ' = ?' for f in _FIELDS)} WHERE id = ?",
                        (*(d[f] for f in _FIELDS), txn.id))

    async def update(self, txn):
        await asyncio.to_thread(self._update, txn)

    async def active_for_order(self, provider, order_id):
        return await asyncio.to_thread(
            self._one, "SELECT * FROM tolovkit_transactions WHERE provider = ? AND order_id = ? AND state = ? "
                       "ORDER BY id DESC LIMIT 1", (provider, order_id, CREATED))

    def _between(self, provider: str, a: int, b: int) -> list[Transaction]:
        with closing(self._db()) as con:
            rows = con.execute("SELECT * FROM tolovkit_transactions WHERE provider = ? AND provider_time BETWEEN ? AND ? "
                               "ORDER BY provider_time", (provider, a, b)).fetchall()
        return [Transaction(**dict(r)) for r in rows]

    async def between(self, provider, start_ms, end_ms):
        return await asyncio.to_thread(self._between, provider, int(start_ms), int(end_ms))
