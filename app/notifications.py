import asyncio
import logging
import os

from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from . import creative
from .database import connection, now, read
from .keyboards import decisions, keyboard


async def deliver(bot, r):
    kind, uid, oid = r["kind"], r["uid"], r["oid"]
    rows = []
    if kind in ("creative", "proposal"):
        orders = read(
            "SELECT * FROM orders WHERE id=? AND seller_id=? AND status='pending'",
            oid,
            uid,
        )
        if not orders:
            return
        o = orders[0]
        if kind == "creative":
            await creative.send(bot, uid, o["creative"], o["material"])
            return
        rows = decisions(oid)
    elif kind == "request":
        rows = [[("Отклики", f"offers:{oid}:0")]]
    elif oid:
        rows = [[("К заказу", f"order:{oid}")]]
    markup = keyboard(rows)
    if (
        os.getenv("MINI_APP_URL")
        and kind != "proposal"
        and oid
        and kind != "request"
        and read("SELECT 1 FROM orders WHERE id=? AND stage IS NOT NULL", oid)
    ):
        markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="К заказу",
                        web_app=WebAppInfo(
                            url=os.environ["MINI_APP_URL"].rstrip("/") + f"/?order={oid}"
                        ),
                    )
                ]
            ]
        )
    await bot.send_message(uid, r["body"], reply_markup=markup, disable_web_page_preview=True)


async def tick(bot):
    jobs = read(
        """SELECT * FROM outbox WHERE due<=? AND tries<12 AND id IN
        (SELECT min(id) FROM outbox WHERE tries<12 GROUP BY uid) ORDER BY id LIMIT 20""",
        now(),
    )

    async def send_one(r):
        try:
            await deliver(bot, r)
        except Exception as exc:
            permanent = isinstance(exc, (TelegramBadRequest, TelegramForbiddenError))
            delay = (
                exc.retry_after
                if isinstance(exc, TelegramRetryAfter)
                else min(1800, 2 ** (r["tries"] + 1))
            )
            logging.warning("Уведомление %s (%s)", r["id"], type(exc).__name__)
            with connection(True) as db:
                db.execute(
                    "UPDATE outbox SET due=?,tries=? WHERE id=?",
                    (now() + delay, 12 if permanent else r["tries"] + 1, r["id"]),
                )
        else:
            with connection(True) as db:
                db.execute("DELETE FROM outbox WHERE id=?", (r["id"],))

    await asyncio.gather(*(send_one(r) for r in jobs))
