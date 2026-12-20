# tolovkit

**Click and Payme payments for Python.** Async, typed, no required dependencies, with ready adapters for FastAPI and aiogram.

[![CI](https://github.com/IamNotKeen/tolovkit/actions/workflows/ci.yml/badge.svg)](https://github.com/IamNotKeen/tolovkit/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/tolovkit?color=15171A)](https://pypi.org/project/tolovkit/)
![Python](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12%20%7C%203.13-15171A)
![License](https://img.shields.io/badge/license-MIT-15171A)
![Typed](https://img.shields.io/badge/typing-typed-15171A)

<img src="docs/flow.svg" alt="How tolovkit works" width="100%">

*To‘lov* means “payment” in Uzbek. Payme and Click are how people in Uzbekistan pay online with Uzcard and Humo cards. Both providers call **your** server and expect exact answers: signatures, error codes, idempotent retries, a 12-hour timeout. tolovkit implements all of that, and you write one small class that knows your orders.

## Install

```bash
pip install tolovkit                 # core, standard library only
pip install "tolovkit[fastapi]"      # + FastAPI router
pip install "tolovkit[aiogram]"      # + Telegram pay buttons
```

## Quick start

```python
from decimal import Decimal
from fastapi import FastAPI
from tolovkit import Click, Order, Orders, Payme, SQLiteStore
from tolovkit.integrations.fastapi import payment_router


class MyOrders(Orders):
    async def get(self, order_id: str) -> Order | None:
        row = await db.fetch_order(order_id)
        return Order(row.id, Decimal(row.total), paid=row.paid) if row else None

    async def on_paid(self, order_id: str, provider: str, transaction_id: str) -> None:
        await db.mark_paid(order_id)          # then notify the owner, ship the order


orders, store = MyOrders(), SQLiteStore("payments.sqlite3")
app = FastAPI()
app.include_router(payment_router(
    payme=Payme(orders, store, key=PAYME_KEY),
    click=Click(orders, store, service_id=CLICK_SERVICE_ID, secret_key=CLICK_SECRET),
))
```

Set the endpoints in the provider dashboards: Payme → `/payments/payme`, Click Prepare and Complete → `/payments/click`. Amounts are in UZS (som) everywhere; tolovkit converts to tiyin for Payme.

## Send a pay link

```python
Payme.checkout_url(PAYME_MERCHANT_ID, order_id="42", amount=150_000, return_url="https://shop.uz/thanks")
Click.pay_url(CLICK_SERVICE_ID, CLICK_MERCHANT_ID, order_id="42", amount=150_000)
```

In a Telegram bot:

```python
from tolovkit.integrations.aiogram import pay_keyboard

await message.answer("Order #42: 150 000 sum", reply_markup=pay_keyboard({
    "payme": Payme.checkout_url(...),
    "click": Click.pay_url(...),
}))
```

Full runnable examples: [`examples/fastapi_shop.py`](examples/fastapi_shop.py) and [`examples/aiogram_bot.py`](examples/aiogram_bot.py).

## What is covered

| | Payme Merchant API | Click SHOP API |
|---|---|---|
| Auth | Basic auth, constant-time compare, `-32504` | MD5 `sign_string`, constant-time compare, `-1` |
| Order checks | not found `-31050`, busy or paid `-31051`, amount `-31001` | not found `-5`, paid `-4`, amount `-2` |
| Retries | same answer for repeated Create, Perform, Cancel | same `merchant_prepare_id` for repeated Prepare |
| Timeout | cancels after 12 hours with reason `4`, `-31008` | |
| Cancel and refund | `-1` before perform, `-2` after, `-31007` if delivered | Click error `< 0` in Complete releases the order, `-9` |
| Reports | `GetStatement`, `CheckTransaction` | |
| Key rotation | `ChangePassword` through a callback | |
| Errors | localized `ru`, `uz`, `en` messages, no stack traces leak | full error table `0` … `-9` |

## Your database instead of SQLite

`SQLiteStore` is enough for most bots and shops. For PostgreSQL or anything else, implement the six async methods of `tolovkit.Store` (`get`, `get_by_id`, `add`, `update`, `active_for_order`, `between`) on top of your ORM.

## Notes for production

- **Make `on_paid` idempotent.** tolovkit calls it before saving the "performed" state, so if your code fails the provider retries and the order is not lost. The other side of that: in a rare crash between the two steps, `on_paid` can run twice.
- Return `False` from `Orders.can_refund()` once the goods are delivered, and Payme refunds will be refused with `-31007`.
- Serve the endpoints over HTTPS only. Keep the keys in environment variables.

## Development

```bash
pip install -e ".[dev]"
pytest -q && ruff check .
```

The test suite runs the same scenarios as the Payme sandbox: auth, wrong amount, unknown order, repeated calls, timeout, cancel before and after perform.

## License

MIT. Made by [kobzi](https://kobzi.dev/en/), Telegram bots and Mini Apps from Tashkent.
