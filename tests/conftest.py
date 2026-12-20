import base64
from decimal import Decimal

import pytest

from tolovkit import MemoryStore, Order, Orders


class ShopOrders(Orders):
    """In-memory shop used by the tests."""

    def __init__(self):
        self.orders = {"42": Order("42", Decimal("150000")), "43": Order("43", Decimal("1000.50"))}
        self.paid: list[tuple[str, str]] = []
        self.cancelled: list[tuple[str, str]] = []
        self.delivered: set[str] = set()

    async def get(self, order_id):
        o = self.orders.get(order_id)
        if o and any(p[0] == order_id for p in self.paid):
            return Order(o.id, o.amount, paid=True)
        return o

    async def on_paid(self, order_id, provider, transaction_id):
        self.paid.append((order_id, provider))

    async def on_cancelled(self, order_id, provider, transaction_id):
        self.cancelled.append((order_id, provider))
        self.paid = [p for p in self.paid if p[0] != order_id]

    async def can_refund(self, order_id):
        return order_id not in self.delivered


class Clock:
    def __init__(self, t=1_800_000_000_000):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def shop():
    return ShopOrders()


@pytest.fixture
def store():
    return MemoryStore()


@pytest.fixture
def clock():
    return Clock()


def basic(login, key):
    return "Basic " + base64.b64encode(f"{login}:{key}".encode()).decode()
