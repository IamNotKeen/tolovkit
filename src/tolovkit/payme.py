"""Payme Merchant API (JSON-RPC): Payme calls your server, tolovkit answers.

Spec: https://developer.help.paycom.uz/metody-merchant-api/
"""
from __future__ import annotations

import base64
import binascii
import hmac
import json
import logging
from collections.abc import Callable, Mapping
from decimal import Decimal
from typing import Any

from .orders import Order, Orders
from .store import CANCELLED, CANCELLED_AFTER_PERFORM, CREATED, PERFORMED, Store, Transaction, now_ms

log = logging.getLogger("tolovkit.payme")

PROVIDER = "payme"
TIMEOUT_MS = 43_200_000  # 12 hours, after that Payme cancels a created transaction
REASON_TIMEOUT = 4

CHECKOUT_URL = "https://checkout.paycom.uz/"
TEST_CHECKOUT_URL = "https://test.paycom.uz/"

_MSG = {
    -32700: ("Ошибка разбора JSON", "JSON tahlil xatosi", "Parse error"),
    -32600: ("Неверный запрос", "Notoʻgʻri soʻrov", "Invalid request"),
    -32601: ("Метод не найден", "Metod topilmadi", "Method not found"),
    -32504: ("Недостаточно привилегий", "Ruxsat yetarli emas", "Insufficient privileges"),
    -32400: ("Внутренняя ошибка", "Ichki xatolik", "Internal error"),
    -31001: ("Неверная сумма", "Notoʻgʻri summa", "Invalid amount"),
    -31003: ("Транзакция не найдена", "Tranzaksiya topilmadi", "Transaction not found"),
    -31007: ("Заказ выполнен, отмена невозможна", "Buyurtma bajarilgan, bekor qilib boʻlmaydi",
             "Order is fulfilled and cannot be cancelled"),
    -31008: ("Невозможно выполнить операцию", "Amalni bajarib boʻlmaydi", "Unable to perform operation"),
    -31050: ("Заказ не найден", "Buyurtma topilmadi", "Order not found"),
    -31051: ("Заказ уже оплачивается или оплачен", "Buyurtma toʻlanmoqda yoki toʻlangan",
             "Order is already being paid or paid"),
}


class PaymeError(Exception):
    def __init__(self, code: int, data: Any = None) -> None:
        super().__init__(code)
        self.code, self.data = code, data

    def as_dict(self) -> dict:
        ru, uz, en = _MSG.get(self.code, _MSG[-32400])
        err: dict[str, Any] = {"code": self.code, "message": {"ru": ru, "uz": uz, "en": en}}
        if self.data is not None:
            err["data"] = self.data
        return err


def to_tiyin(amount: Decimal | int | str) -> int:
    return int((Decimal(str(amount)) * 100).to_integral_value())


class Payme:
    """Handles every Merchant API method.

    >>> payme = Payme(MyOrders(), SQLiteStore(), key=os.environ["PAYME_KEY"])
    >>> response = await payme.handle(raw_body, request.headers.get("Authorization"))
    """

    def __init__(self, orders: Orders, store: Store, *, key: str, login: str = "Paycom",
                 account_field: str = "order_id", timeout_ms: int = TIMEOUT_MS,
                 clock: Callable[[], int] = now_ms,
                 on_password_change: Callable[[str], Any] | None = None) -> None:
        self.orders, self.store = orders, store
        self.key, self.login = key, login
        self.field = account_field
        self.timeout_ms = timeout_ms
        self.clock = clock
        self.on_password_change = on_password_change

    # ---------- entry point ----------
    async def handle(self, body: bytes | str | Mapping, authorization: str | None) -> dict:
        """Answer one request. Always reply with HTTP 200 and this JSON."""
        rid = None
        try:
            req = body if isinstance(body, Mapping) else json.loads(body or b"")
            if not isinstance(req, Mapping):
                raise PaymeError(-32600)
            rid = req.get("id")
            if not self._authorized(authorization):
                raise PaymeError(-32504)
            method, params = req.get("method"), req.get("params")
            if not isinstance(method, str) or not isinstance(params, Mapping):
                raise PaymeError(-32600)
            fn = getattr(self, "_m_" + method, None)
            if fn is None:
                raise PaymeError(-32601, method)
            result = await fn(params)
            return {"jsonrpc": "2.0", "id": rid, "result": result}
        except PaymeError as e:
            return {"jsonrpc": "2.0", "id": rid, "error": e.as_dict()}
        except (ValueError, UnicodeDecodeError):
            return {"jsonrpc": "2.0", "id": rid, "error": PaymeError(-32700).as_dict()}
        except (KeyError, TypeError):
            return {"jsonrpc": "2.0", "id": rid, "error": PaymeError(-32600).as_dict()}
        except Exception:  # noqa: BLE001 - never leak a stack trace to the provider
            log.exception("payme: internal error")
            return {"jsonrpc": "2.0", "id": rid, "error": PaymeError(-32400).as_dict()}

    def _authorized(self, header: str | None) -> bool:
        if not header or not header.startswith("Basic "):
            return False
        try:
            got = base64.b64decode(header[6:].strip(), validate=True)
        except (binascii.Error, ValueError):
            return False
        want = f"{self.login}:{self.key}".encode()
        return hmac.compare_digest(got, want)

    # ---------- helpers ----------
    async def _order(self, account: Any, amount: Any) -> Order:
        if not isinstance(account, Mapping) or not str(account.get(self.field) or ""):
            raise PaymeError(-31050, self.field)
        order = await self.orders.get(str(account[self.field]))
        if order is None:
            raise PaymeError(-31050, self.field)
        if order.paid:
            raise PaymeError(-31051, self.field)
        if not isinstance(amount, int) or isinstance(amount, bool) or amount != to_tiyin(order.amount):
            raise PaymeError(-31001)
        return order

    def _expired(self, t: Transaction) -> bool:
        return self.clock() - t.create_time > self.timeout_ms

    async def _find(self, params: Mapping) -> Transaction:
        t = await self.store.get(PROVIDER, str(params["id"]))
        if t is None:
            raise PaymeError(-31003)
        return t

    async def _cancel(self, t: Transaction, state: int, reason: int | None) -> Transaction:
        t = t.with_(state=state, cancel_time=self.clock(), reason=reason)
        await self.store.update(t)
        await self.orders.on_cancelled(t.order_id, PROVIDER, t.ext_id)
        return t

    # ---------- methods ----------
    async def _m_CheckPerformTransaction(self, p: Mapping) -> dict:
        order = await self._order(p.get("account"), p.get("amount"))
        if await self.store.active_for_order(PROVIDER, order.id):
            raise PaymeError(-31051, self.field)
        return {"allow": True}

    async def _m_CreateTransaction(self, p: Mapping) -> dict:
        ext_id = str(p["id"])
        t = await self.store.get(PROVIDER, ext_id)
        if t is not None:
            if t.state != CREATED:
                raise PaymeError(-31008)
            if self._expired(t):
                await self._cancel(t, CANCELLED, REASON_TIMEOUT)
                raise PaymeError(-31008)
            return {"create_time": t.create_time, "transaction": str(t.id), "state": t.state}
        order = await self._order(p.get("account"), p.get("amount"))
        other = await self.store.active_for_order(PROVIDER, order.id)
        if other is not None:
            raise PaymeError(-31051, self.field)
        their_time = int(p["time"])
        if self.clock() - their_time > self.timeout_ms:
            raise PaymeError(-31008)
        t = await self.store.add(Transaction(provider=PROVIDER, ext_id=ext_id, order_id=order.id,
                                             amount=int(p["amount"]), state=CREATED, create_time=self.clock(),
                                             provider_time=their_time))
        return {"create_time": t.create_time, "transaction": str(t.id), "state": t.state}

    async def _m_PerformTransaction(self, p: Mapping) -> dict:
        t = await self._find(p)
        if t.state == CREATED:
            if self._expired(t):
                await self._cancel(t, CANCELLED, REASON_TIMEOUT)
                raise PaymeError(-31008)
            # deliver first: if on_paid fails, Payme retries and the transaction is still "created"
            await self.orders.on_paid(t.order_id, PROVIDER, t.ext_id)
            t = t.with_(state=PERFORMED, perform_time=self.clock())
            await self.store.update(t)
        elif t.state != PERFORMED:
            raise PaymeError(-31008)
        return {"transaction": str(t.id), "perform_time": t.perform_time, "state": t.state}

    async def _m_CancelTransaction(self, p: Mapping) -> dict:
        t = await self._find(p)
        reason = p.get("reason")
        if t.state == CREATED:
            t = await self._cancel(t, CANCELLED, reason)
        elif t.state == PERFORMED:
            if not await self.orders.can_refund(t.order_id):
                raise PaymeError(-31007)
            t = await self._cancel(t, CANCELLED_AFTER_PERFORM, reason)
        return {"transaction": str(t.id), "cancel_time": t.cancel_time, "state": t.state}

    async def _m_CheckTransaction(self, p: Mapping) -> dict:
        t = await self._find(p)
        return {"create_time": t.create_time, "perform_time": t.perform_time, "cancel_time": t.cancel_time,
                "transaction": str(t.id), "state": t.state, "reason": t.reason}

    async def _m_GetStatement(self, p: Mapping) -> dict:
        rows = await self.store.between(PROVIDER, int(p["from"]), int(p["to"]))
        return {"transactions": [{
            "id": t.ext_id, "time": t.provider_time, "amount": t.amount, "account": {self.field: t.order_id},
            "create_time": t.create_time, "perform_time": t.perform_time, "cancel_time": t.cancel_time,
            "transaction": str(t.id), "state": t.state, "reason": t.reason, "receivers": None,
        } for t in rows]}

    async def _m_ChangePassword(self, p: Mapping) -> dict:
        if self.on_password_change is None:
            raise PaymeError(-32601, "ChangePassword")
        password = str(p["password"])
        res = self.on_password_change(password)
        if hasattr(res, "__await__"):
            await res
        self.key = password
        return {"success": True}

    # ---------- links ----------
    @staticmethod
    def checkout_url(merchant_id: str, order_id: str, amount: Decimal | int | str, *,
                     account_field: str = "order_id", return_url: str | None = None,
                     lang: str = "ru", test: bool = False) -> str:
        """A link that opens the Payme checkout page for this order. ``amount`` is in UZS."""
        parts = [f"m={merchant_id}", f"ac.{account_field}={order_id}", f"a={to_tiyin(amount)}", f"l={lang}"]
        if return_url:
            parts.append(f"c={return_url}")
        token = base64.b64encode(";".join(parts).encode()).decode()
        return (TEST_CHECKOUT_URL if test else CHECKOUT_URL) + token


__all__ = ["Payme", "PaymeError", "to_tiyin", "CREATED", "PERFORMED", "CANCELLED", "CANCELLED_AFTER_PERFORM"]
