"""Click SHOP API: Prepare (action=0) and Complete (action=1) callbacks.

Spec: https://docs.click.uz/en/?p=15
"""
from __future__ import annotations

import hashlib
import hmac
import logging
from collections.abc import Callable, Mapping
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from .orders import Orders
from .payme import to_tiyin
from .store import CANCELLED, CREATED, PERFORMED, Store, Transaction, now_ms

log = logging.getLogger("tolovkit.click")

PROVIDER = "click"
PAY_URL = "https://my.click.uz/services/pay"

SUCCESS = 0
SIGN_FAILED = -1
BAD_AMOUNT = -2
ACTION_NOT_FOUND = -3
ALREADY_PAID = -4
ORDER_NOT_FOUND = -5
TRANSACTION_NOT_FOUND = -6
UPDATE_FAILED = -7
BAD_REQUEST = -8
CANCELLED_CODE = -9

NOTES = {
    SUCCESS: "Success",
    SIGN_FAILED: "SIGN CHECK FAILED!",
    BAD_AMOUNT: "Incorrect parameter amount",
    ACTION_NOT_FOUND: "Action not found",
    ALREADY_PAID: "Already paid",
    ORDER_NOT_FOUND: "Order does not exist",
    TRANSACTION_NOT_FOUND: "Transaction does not exist",
    UPDATE_FAILED: "Failed to update order",
    BAD_REQUEST: "Error in request from click",
    CANCELLED_CODE: "Transaction cancelled",
}

_PREPARE = ("click_trans_id", "service_id", "merchant_trans_id", "amount", "action", "sign_time", "sign_string")
_COMPLETE = _PREPARE + ("merchant_prepare_id",)


def sign(form: Mapping[str, str], secret_key: str, *, complete: bool) -> str:
    """The MD5 ``sign_string`` Click sends. Values are used exactly as received."""
    parts = [form["click_trans_id"], form["service_id"], secret_key, form["merchant_trans_id"]]
    if complete:
        parts.append(form["merchant_prepare_id"])
    parts += [form["amount"], form["action"], form["sign_time"]]
    return hashlib.md5("".join(str(p) for p in parts).encode()).hexdigest()


class Click:
    """Answers Click's Prepare and Complete requests.

    >>> click = Click(MyOrders(), SQLiteStore(), service_id="12345", secret_key=os.environ["CLICK_SECRET"])
    >>> response = await click.handle(dict(await request.form()))
    """

    def __init__(self, orders: Orders, store: Store, *, service_id: str | int, secret_key: str,
                 clock: Callable[[], int] = now_ms) -> None:
        self.orders, self.store = orders, store
        self.service_id = str(service_id)
        self.secret_key = secret_key
        self.clock = clock

    async def handle(self, form: Mapping[str, str]) -> dict:
        form = {k: str(v) for k, v in form.items()}
        action = form.get("action")
        try:
            if action == "0":
                return await self._prepare(form)
            if action == "1":
                return await self._complete(form)
            return self._reply(form, ACTION_NOT_FOUND)
        except Exception:  # noqa: BLE001
            log.exception("click: internal error")
            return self._reply(form, UPDATE_FAILED)

    # ---------- replies ----------
    @staticmethod
    def _reply(form: Mapping[str, str], code: int, **extra) -> dict:
        out = {"click_trans_id": form.get("click_trans_id"), "merchant_trans_id": form.get("merchant_trans_id"),
               "error": code, "error_note": NOTES[code]}
        out.update(extra)
        return out

    def _check(self, form: Mapping[str, str], fields: tuple[str, ...], complete: bool) -> int | None:
        if any(not form.get(f) for f in fields) or form["service_id"] != self.service_id:
            return BAD_REQUEST
        if not hmac.compare_digest(sign(form, self.secret_key, complete=complete), form["sign_string"].lower()):
            return SIGN_FAILED
        try:
            Decimal(form["amount"])
        except InvalidOperation:
            return BAD_REQUEST
        return None

    # ---------- Prepare ----------
    async def _prepare(self, form: Mapping[str, str]) -> dict:
        bad = self._check(form, _PREPARE, complete=False)
        if bad is not None:
            return self._reply(form, bad)
        order = await self.orders.get(form["merchant_trans_id"])
        if order is None:
            return self._reply(form, ORDER_NOT_FOUND)
        if order.paid:
            return self._reply(form, ALREADY_PAID)
        if Decimal(form["amount"]) != Decimal(order.amount):
            return self._reply(form, BAD_AMOUNT)
        t = await self.store.get(PROVIDER, form["click_trans_id"])
        if t is not None:
            if t.state == PERFORMED:
                return self._reply(form, ALREADY_PAID)
            if t.state < 0:
                return self._reply(form, CANCELLED_CODE)
        else:
            t = await self.store.add(Transaction(provider=PROVIDER, ext_id=form["click_trans_id"], order_id=order.id,
                                                 amount=to_tiyin(form["amount"]), state=CREATED,
                                                 create_time=self.clock(), provider_time=self.clock()))
        return self._reply(form, SUCCESS, merchant_prepare_id=t.id)

    # ---------- Complete ----------
    async def _complete(self, form: Mapping[str, str]) -> dict:
        bad = self._check(form, _COMPLETE, complete=True)
        if bad is not None:
            return self._reply(form, bad)
        try:
            t = await self.store.get_by_id(PROVIDER, int(form["merchant_prepare_id"]))
        except ValueError:
            t = None
        if t is None or t.ext_id != form["click_trans_id"] or t.order_id != form["merchant_trans_id"]:
            return self._reply(form, TRANSACTION_NOT_FOUND)
        if t.state == PERFORMED:
            return self._reply(form, ALREADY_PAID, merchant_confirm_id=t.id)
        if t.state < 0:
            return self._reply(form, CANCELLED_CODE)
        if to_tiyin(form["amount"]) != t.amount:
            return self._reply(form, BAD_AMOUNT)
        try:
            click_error = int(form.get("error") or 0)
        except ValueError:
            click_error = 0
        if click_error < 0:  # Click could not charge the card: release the order
            t = t.with_(state=CANCELLED, cancel_time=self.clock())
            await self.store.update(t)
            await self.orders.on_cancelled(t.order_id, PROVIDER, t.ext_id)
            return self._reply(form, CANCELLED_CODE)
        await self.orders.on_paid(t.order_id, PROVIDER, t.ext_id)
        t = t.with_(state=PERFORMED, perform_time=self.clock())
        await self.store.update(t)
        return self._reply(form, SUCCESS, merchant_confirm_id=t.id)

    # ---------- links ----------
    @staticmethod
    def pay_url(service_id: str | int, merchant_id: str | int, order_id: str, amount: Decimal | int | str, *,
                return_url: str | None = None) -> str:
        """A link that opens the Click payment page for this order. ``amount`` is in UZS."""
        q = {"service_id": service_id, "merchant_id": merchant_id, "amount": str(Decimal(str(amount))),
             "transaction_param": order_id}
        if return_url:
            q["return_url"] = return_url
        return f"{PAY_URL}?{urlencode(q)}"


__all__ = ["Click", "sign", "NOTES"]
