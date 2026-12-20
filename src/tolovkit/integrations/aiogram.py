"""Pay buttons for an aiogram 3 bot.

    await message.answer("Order #42: 150 000 sum", reply_markup=pay_keyboard(links))
"""
from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def pay_keyboard(links: dict[str, str], *, labels: dict[str, str] | None = None) -> InlineKeyboardMarkup:
    """One button per provider. ``links`` maps ``"payme"`` / ``"click"`` to a checkout URL."""
    names = {"payme": "Payme", "click": "Click", **(labels or {})}
    rows = [[InlineKeyboardButton(text=names.get(k, k), url=url)] for k, url in links.items() if url]
    return InlineKeyboardMarkup(inline_keyboard=rows)
