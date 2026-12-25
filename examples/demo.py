"""A separate publisher's bot and Mini App. One extra attempt per completed task."""

import asyncio
import logging
import os
import secrets
import sqlite3
from pathlib import Path

import httpx
import uvicorn
from aiogram import Bot, Dispatcher, F
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

from app.api import verify_init
from sdk.admarket import Client, verify

demo = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
dp = Dispatcher()
DB = Path("data/demo.db")


def store(sql, *args):
    with sqlite3.connect(DB) as c:
        return c.execute(sql, args).fetchone()


def setup():
    DB.parent.mkdir(exist_ok=True, mode=0o700)
    store("CREATE TABLE IF NOT EXISTS requests(ref TEXT PRIMARY KEY,uid INTEGER,event TEXT UNIQUE)")
    store("CREATE TABLE IF NOT EXISTS used(uid INTEGER PRIMARY KEY,n INTEGER NOT NULL)")


def balance(uid):
    return store(
        "SELECT count(event)-coalesce((SELECT n FROM used WHERE uid=?),0) FROM requests WHERE uid=?",
        uid,
        uid,
    )[0]


def grant(e):
    if e["kind"] == "task.verified":
        r = store(
            "UPDATE requests SET event=? WHERE ref=? AND (event IS NULL OR event=?) RETURNING uid",
            e["id"],
            e["reference"],
            e["id"],
        )
        if not r:
            raise ValueError("Неизвестный запрос")


async def offer(uid):
    ref = secrets.token_urlsafe(16)
    store("INSERT INTO requests VALUES(?,?,NULL)", ref, uid)
    return await client.ad(uid, ref, consent=True)


@dp.message(F.chat.type == "private")
async def handle(m):
    uid = m.from_user.id
    if m.text == "/ad":
        try:
            a = await offer(uid)
        except httpx.HTTPError:
            return await m.answer("Задание недоступно. Попробуйте позже.")
        if not a:
            return await m.answer("Сейчас заданий нет.")
        return await m.answer(
            "Тестовая реклама · " + a["title"] + "\n" + a["body"],
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[InlineKeyboardButton(text="Ответить за попытку", url=a["link"])]]
            ),
        )
    if m.text == "/play" and balance(uid) > 0:
        store("INSERT INTO used VALUES(?,1) ON CONFLICT(uid) DO UPDATE SET n=n+1", uid)
        return await m.answer("На кубике выпало " + str(secrets.randbelow(6) + 1))
    url = os.getenv("DEMO_URL")
    markup = (
        InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="Мини-приложение", web_app=WebAppInfo(url=url))]
            ]
        )
        if url
        else None
    )
    await m.answer(
        f"Попыток · {balance(uid)}. /play — бросить кубик. /ad — добровольное задание за попытку. "
        "При выборе /ad ваш Telegram ID передаётся AdMarket. /balance — обновить.",
        reply_markup=markup,
    )


@demo.get("/")
async def home():
    return FileResponse(Path(__file__).with_name("mini.html"))


@demo.post("/me")
async def me(req: Request, ad: bool = False):
    try:
        user = verify_init(req.headers["X-Telegram-Init-Data"], os.environ["DEMO_TOKEN"], 900)
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(403) from exc
    return dict(balance=balance(user.id), ad=await offer(user.id) if ad else None)


@demo.post("/hook")
async def webhook(req: Request):
    try:
        if (
            not 0 < int(req.headers.get("content-length", "0")) <= 8192
            or "transfer-encoding" in req.headers
        ):
            raise ValueError()
        grant(verify(client.secret, await req.body(), req.headers))
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(403) from exc
    return {"ok": True}


async def pull():
    while True:
        try:
            e = await client.next_event()
            if e:
                grant(e)
                await client.ack(e["id"])
        except (ValueError, httpx.HTTPError, sqlite3.Error) as exc:
            logging.warning("Не удалось обработать событие %s", type(exc).__name__)
        await asyncio.sleep(4)


async def main():
    global client
    os.umask(0o077)
    setup()
    client = Client(
        os.environ["ADMARKET_URL"], os.environ["ADMARKET_KEY"], os.environ["ADMARKET_SECRET"]
    )
    server = uvicorn.Server(uvicorn.Config(demo, host="127.0.0.1", port=8766, access_log=False))
    workers = [asyncio.create_task(server.serve())]
    if os.getenv("DEMO_PUSH") != "yes":
        workers.append(asyncio.create_task(pull()))
    try:
        async with Bot(os.environ["DEMO_TOKEN"]) as bot:
            await dp.start_polling(bot, handle_as_tasks=False, close_bot_session=False)
    finally:
        for t in workers:
            t.cancel()
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
