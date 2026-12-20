"""A complete shop backend: orders in SQLite, Payme and Click callbacks, pay links.

    pip install "tolovkit[fastapi]" uvicorn
    PAYME_KEY=... PAYME_MERCHANT_ID=... CLICK_SECRET=... CLICK_SERVICE_ID=... CLICK_MERCHANT_ID=... \
        uvicorn examples.fastapi_shop:app
"""
import os
import sqlite3
from decimal import Decimal

from fastapi import FastAPI, HTTPException

from tolovkit import Click, Order, Orders, Payme, SQLiteStore
from tolovkit.integrations.fastapi import payment_router

db = sqlite3.connect("shop.sqlite3", check_same_thread=False)
db.execute("CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY, amount TEXT, status TEXT DEFAULT 'new')")


class ShopOrders(Orders):
    async def get(self, order_id: str) -> Order | None:
        row = db.execute("SELECT id, amount, status FROM orders WHERE id = ?", (order_id,)).fetchone()
        return Order(row[0], Decimal(row[1]), paid=row[2] == "paid") if row else None

    async def on_paid(self, order_id: str, provider: str, transaction_id: str) -> None:
        db.execute("UPDATE orders SET status = 'paid' WHERE id = ?", (order_id,))
        db.commit()
        # here: notify the shop owner in Telegram, start delivery, send a receipt

    async def on_cancelled(self, order_id: str, provider: str, transaction_id: str) -> None:
        db.execute("UPDATE orders SET status = 'new' WHERE id = ?", (order_id,))
        db.commit()


orders, store = ShopOrders(), SQLiteStore("payments.sqlite3")
payme = Payme(orders, store, key=os.environ["PAYME_KEY"])
click = Click(orders, store, service_id=os.environ["CLICK_SERVICE_ID"], secret_key=os.environ["CLICK_SECRET"])

app = FastAPI(title="tolovkit shop")
app.include_router(payment_router(payme=payme, click=click))


@app.post("/orders/{order_id}")
def create_order(order_id: str, amount: Decimal) -> dict:
    db.execute("INSERT OR REPLACE INTO orders (id, amount) VALUES (?, ?)", (order_id, str(amount)))
    db.commit()
    return pay_links(order_id)


@app.get("/orders/{order_id}/pay")
def pay_links(order_id: str) -> dict:
    row = db.execute("SELECT amount FROM orders WHERE id = ?", (order_id,)).fetchone()
    if not row:
        raise HTTPException(404)
    return {
        "payme": Payme.checkout_url(os.environ["PAYME_MERCHANT_ID"], order_id, row[0]),
        "click": Click.pay_url(os.environ["CLICK_SERVICE_ID"], os.environ["CLICK_MERCHANT_ID"], order_id, row[0]),
    }
