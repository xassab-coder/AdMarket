import os
import secrets
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aiogram import Bot
from aiogram.types import Message, Update, User

from app import bot, channels, config, creative, finance, monitor, orders, publication
from app import database as db

BUYER, SELLER, ADMIN, OTHER = 101, 202, 303, 404
CID = -1001234567890
PRICE = 12345


def user(uid):
    return User(id=uid, first_name="Иван", is_bot=False, username=f"user{uid}")


def message(uid=BUYER, text="Реклама 👍", mid=1, **kwargs):
    channel = uid < 0
    return Message.model_validate(
        dict(
            message_id=mid,
            date=db.now(),
            chat=dict(id=uid, type="channel" if channel else "private"),
            from_user=None if channel else user(uid),
            text=text,
            **kwargs,
        )
    )


class Telegram(Bot):
    def __init__(self):
        super().__init__(str(secrets.randbelow(9999999) + 100000) + ":" + secrets.token_urlsafe(27))
        self.calls = []
        self.errors = {}
        self.owner = SELLER
        self.post = True
        self.delete = True
        self.title = "Новости России"
        self.mid = 70
        self.next_id = CID

    async def __call__(self, method, request_timeout=None):
        self.calls.append(method)
        name = method.__api_method__
        if self.errors.get(name):
            raise self.errors[name].pop(0)
        if name == "getMe":
            return User(id=self.id, first_name="Бот", is_bot=True, username="market_bot")
        if name == "getChat":
            cid = self.next_id if isinstance(method.chat_id, str) else method.chat_id
            return SimpleNamespace(
                id=cid,
                title=self.title,
                type="channel",
                username="testchannel" + str(abs(cid)),
            )
        if name == "getChatMember":
            if method.user_id == self.id:
                return SimpleNamespace(
                    status="administrator",
                    can_post_messages=self.post,
                    can_delete_messages=self.delete,
                )
            return SimpleNamespace(status="creator" if method.user_id == self.owner else "member")
        if name == "getChatMemberCount":
            return 1001
        if name in ("deleteMessage", "answerCallbackQuery"):
            return True
        if name in ("sendMessage", "sendPhoto", "sendVideo", "editMessageText"):
            self.mid += 1
            kwargs = {
                k: getattr(method, k)
                for k in ("entities", "caption", "caption_entities", "reply_markup")
                if getattr(method, k, None)
            }
            if name == "sendPhoto":
                kwargs["photo"] = [photo()]
            if name == "sendVideo":
                kwargs["video"] = video()
            if "reply_markup" in kwargs and not hasattr(kwargs["reply_markup"], "inline_keyboard"):
                del kwargs["reply_markup"]
            return message(method.chat_id, getattr(method, "text", None), self.mid, **kwargs).as_(
                self
            )
        raise AssertionError(name)

    def sent(self, method, uid=CID):
        return [
            r
            for r in self.calls
            if r.__api_method__ == method and getattr(r, "chat_id", None) == uid
        ]


def photo():
    return dict(file_id="photo", file_unique_id="ph", width=100, height=100)


def video():
    return dict(file_id="video", file_unique_id="vi", width=100, height=100, duration=15)


class Case(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.t = 1800000000
        for p in (
            patch.dict(
                os.environ,
                ADMIN_IDS=str(ADMIN),
                MINI_APP_URL="",
                PAYMENT_MODE="sandbox",
                ENABLE_TON_SEND="",
                TON_SOURCE="",
                TON_API_KEY="",
                ALLOW_TEST_POSTS="yes",
                MODERATOR_IDS="",
                EXTRA_TEST_CHANNELS="",
                TEST_FAST_REVIEW="1",
                TEST_CHANNEL_ID=str(CID),
            ),
            patch.object(db, "DB", Path(self.tmp.name) / "data/admarket.db"),
            patch.object(db, "time", SimpleNamespace(time=lambda: self.t)),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.tg = Telegram()
        self.addAsyncCleanup(self.tg.session.close)
        db.init_db()
        for uid in (BUYER, SELLER, OTHER, ADMIN):
            db.register(user(uid))
        self.mat = creative.pack(message())
        self.seq = 0
        monitor.poll_ok()

    async def add(self, cid=CID, price=PRICE):
        await channels.add(self.tg, SELLER, cid, "Новости", price)
        await channels.moderate(self.tg, ADMIN, cid, True)

    def wallet(self, uid=BUYER):
        with db.connection() as conn:
            return tuple(finance.balance(conn, uid))

    def order(self, nonce="abc", uid=BUYER, cid=CID, price=PRICE, material=None, delay=600):
        return orders.create(
            uid,
            "c",
            cid,
            price,
            material or self.mat,
            self.t + delay,
            nonce,
            config.durations(cid)[0],
        )

    async def accepted(self, material=None):
        await self.add()
        oid = self.order(material=material)
        await orders.decide(self.tg, SELLER, oid, "accept")
        self.t += 600
        return oid

    async def live(self, material=None):
        self.oid = await self.accepted(material)
        await publication.tick(self.tg)
        o = self.row()
        self.assertEqual(o["status"], "live")
        self.ts = o["published"]
        self.mid = o["mid"]

    def row(self):
        return orders.get(BUYER, self.oid)

    async def check(self, seconds, ids=True):
        self.t = self.ts + seconds
        monitor.poll_ok()
        with patch.object(monitor, "snapshot", return_value={self.mid} if ids is True else ids):
            await monitor.tick(self.tg, None)

    async def ui(self, uid, text=None, key=None):
        self.seq += 1
        if key is not None:
            m = message(uid, "Экран").model_copy(update={"from_user": await self.tg.get_me()})
            update = Update.model_validate(
                dict(
                    update_id=self.seq,
                    callback_query=dict(
                        id=str(self.seq),
                        from_user=user(uid),
                        chat_instance="123",
                        message=m,
                        data=key,
                    ),
                )
            )
        else:
            update = Update(update_id=self.seq, message=message(uid, text))
        start = len(self.tg.calls)
        await bot.dp.feed_update(self.tg, update)
        replies = [
            r
            for r in self.tg.calls[start:]
            if r.__api_method__ in ("sendMessage", "editMessageText")
        ]
        self.assertTrue(replies)
        self.assertNotIn("Сбой обработки", replies[-1].text)
        if replies[-1].reply_markup and hasattr(replies[-1].reply_markup, "inline_keyboard"):
            for row in replies[-1].reply_markup.inline_keyboard:
                for btn in row:
                    if btn.callback_data:
                        self.assertLessEqual(len(btn.callback_data.encode()), 64)
        return replies[-1]
