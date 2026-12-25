from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from .config import require

BUY, SELL, ORDERS, PROFILE = (
    "🛒 Купить рекламу",
    "💰 Продать рекламу",
    "📦 Мои заказы",
    "👤 Личный кабинет",
)
MENU = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text=t) for t in row] for row in ((BUY, SELL), (ORDERS, PROFILE))],
    resize_keyboard=True,
)
BACK = [("‹ В кабинет", "profile")]


def keyboard(rows):
    return (
        InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=t, callback_data=c) for t, c in row] for row in rows
            ]
        )
        if rows
        else None
    )


def number(value):
    require(
        value.removeprefix("-").isascii()
        and value.removeprefix("-").isdigit()
        and len(value) <= 18,
        "Некорректная кнопка.",
    )
    return int(value)


def page(value):
    offset = number(value)
    require(0 <= offset <= 10000000)
    return offset


def nav(prefix, offset, rows, size=5):
    buttons = []
    if offset:
        buttons.append(("‹ Назад", f"{prefix}:{max(0, offset - size)}"))
    if len(rows) > size:
        buttons.append(("Далее ›", f"{prefix}:{offset + size}"))
    return [buttons] if buttons else []


async def show(m, text, rows=()):
    kw = dict(reply_markup=keyboard(rows), disable_web_page_preview=True)
    if m.from_user.is_bot and m.text:
        try:
            return await m.edit_text(text, **kw)
        except TelegramBadRequest as exc:
            if "message is not modified" in exc.message.lower():
                return
            if not any(s in exc.message.lower() for s in ("can't be edited", "to edit not found")):
                raise
    return await m.answer(text, **kw)


def decisions(oid):
    return [[("Принять", f"accept:{oid}"), ("Отклонить", f"reject:{oid}")]]
