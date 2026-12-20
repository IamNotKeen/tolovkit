"""The one class you write: how tolovkit talks to your orders."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Order:
    """An order as the payment providers need to see it.

    ``amount`` is in UZS (som), not tiyin. tolovkit converts it for Payme.
    """

    id: str
    amount: Decimal
    paid: bool = False


class Orders:
    """Connect tolovkit to your database by overriding these methods.

    Only :meth:`get` and :meth:`on_paid` are required. Everything is ``async``,
    so you can call your ORM, an HTTP API or a Telegram bot from here.
    """

    async def get(self, order_id: str) -> Order | None:
        """Return the order, or ``None`` if it does not exist."""
        raise NotImplementedError

    async def on_paid(self, order_id: str, provider: str, transaction_id: str) -> None:
        """Money is charged. Mark the order as paid and deliver."""
        raise NotImplementedError

    async def on_cancelled(self, order_id: str, provider: str, transaction_id: str) -> None:
        """A payment was cancelled or refunded. Release the order. Optional."""

    async def can_refund(self, order_id: str) -> bool:
        """May a paid order still be cancelled? Return ``False`` once goods are delivered."""
        return True
