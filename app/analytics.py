import asyncio
import logging
import os
import re
from html.parser import HTMLParser

import aiohttp
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

from .channels import verify
from .config import Error
from .database import connection, now, read

TTL = 86400


class Views(HTMLParser):
    def __init__(self, username):
        super().__init__()
        self.username = username
        self.post = None
        self.capture = False
        self.ids = set()
        self.values = {}
        self.text = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        if "tgme_widget_message" in classes:
            match = re.fullmatch(
                re.escape(self.username) + r"/(\d{1,15})",
                a.get("data-post") or "",
                re.I,
            )
            self.post = int(match[1]) if match else None
            self.capture = False
            if self.post:
                self.ids.add(self.post)
        if "tgme_widget_message_views" in classes and self.post:
            self.capture = True
            self.text = ""

    def handle_data(self, data):
        if self.capture:
            self.text += data

    def handle_endtag(self, tag):
        if self.capture and tag == "span":
            m = re.fullmatch(r"([0-9]{1,12}(?:\.[0-9]{1,3})?)([KMB]?)", self.text.strip().upper())
            if m:
                self.values[self.post] = round(
                    float(m[1]) * {"": 1, "K": 1000, "M": 1000000, "B": 1000000000}[m[2]]
                )
            self.capture = False


async def page(session, user, before=None):
    # Test DC usernames cannot be correlated with the public production feed.
    if os.getenv("PAYMENT_MODE") == "telegram-test":
        return None
    if not re.fullmatch(r"[a-zA-Z0-9_]{1,32}", user):
        return None
    url = "https://t.me/s/" + user
    if before:
        url += f"?before={before}"
    try:
        async with session.get(url, allow_redirects=False) as response:
            if response.status != 200:
                return None
            p = Views(user)
            size = 0
            body = bytearray()
            async for chunk in response.content.iter_chunked(65536):
                size += len(chunk)
                if size > 2_000_000:
                    return None
                body.extend(chunk)
            # Streaming is bounded above. Decode once, including split UTF-8 characters.
            p.feed(body.decode())
            p.close()
            return p if p.ids else None
    except (aiohttp.ClientError, TimeoutError, UnicodeError, ValueError):
        return None


async def refresh(bot, session, cid, owner):
    try:
        chat = await verify(bot, cid, owner)
        count = await bot.get_chat_member_count(cid)
    except (Error, TelegramBadRequest, TelegramForbiddenError):
        with connection(True) as db:
            db.execute("UPDATE channels SET healthy=0,checked=? WHERE chat_id=?", (now(), cid))
        return
    p = await page(session, chat.username)
    values = list(p.values.values())[-20:] if p else []
    avg = sum(values) / len(values) if values else None
    with connection(True) as db:
        db.execute(
            """UPDATE channels SET subscribers=?,title=?,username=?,checked=?,healthy=1,description=?,avatar=?
            WHERE chat_id=? AND owner_id=?""",
            (
                count,
                chat.title or chat.username,
                chat.username,
                now(),
                getattr(chat, "description", None) or "",
                getattr(getattr(chat, "photo", None), "small_file_id", None),
                cid,
                owner,
            ),
        )
        db.execute(
            """INSERT INTO channel_stats VALUES(?,?,?,?) ON CONFLICT(chat_id) DO UPDATE SET
            avg_views=excluded.avg_views,samples=excluded.samples,updated_at=excluded.updated_at""",
            (cid, avg, len(values), now()),
        )


async def tick(bot, session):
    for row in read(
        """SELECT chat_id,owner_id FROM channels WHERE status='approved' AND removed=0 AND
                 (checked<? OR (healthy=0 AND checked<?)) ORDER BY checked LIMIT 20""",
        now() - TTL,
        now() - 900,
    ):
        try:
            await refresh(bot, session, *row)
        except Exception as exc:
            logging.warning("Не удалось обновить статистику %s (%s)", row[0], type(exc).__name__)
            with connection(True) as db:
                db.execute(
                    "UPDATE channels SET checked=? WHERE chat_id=?",
                    (now() - TTL + 900, row[0]),
                )
        await asyncio.sleep(1)
