"""A bot that sends an invoice with Payme and Click buttons.

    pip install "tolovkit[aiogram]"
    BOT_TOKEN=... PAYME_MERCHANT_ID=... CLICK_SERVICE_ID=... CLICK_MERCHANT_ID=... python examples/aiogram_bot.py

Run examples/fastapi_shop.py next to it: that server receives the payment callbacks.
"""
import asyncio
import os

from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import Message

from tolovkit import Click, Payme
from tolovkit.integrations.aiogram import pay_keyboard

dp = Dispatcher()


@dp.message(CommandStart())
async def invoice(message: Message) -> None:
    order_id, amount = f"tg-{message.from_user.id}-1", 150_000
    links = {
        "payme": Payme.checkout_url(os.environ["PAYME_MERCHANT_ID"], order_id, amount),
        "click": Click.pay_url(os.environ["CLICK_SERVICE_ID"], os.environ["CLICK_MERCHANT_ID"], order_id, amount),
    }
    await message.answer(f"Order {order_id}\nTotal: {amount:,} sum".replace(",", " "),
                         reply_markup=pay_keyboard(links, labels={"payme": "Pay with Payme", "click": "Pay with Click"}))


async def main() -> None:
    await dp.start_polling(Bot(os.environ["BOT_TOKEN"]))


if __name__ == "__main__":
    asyncio.run(main())
