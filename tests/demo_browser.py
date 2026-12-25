"""Headless publisher Mini App -> SDK -> ASGI -> simulated Telegram -> reward."""

import asyncio
import hmac
import json
import os
import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlencode

import httpx
import uvicorn
from playwright.async_api import async_playwright

from app import api, network
from app import database as db
from examples import demo
from sdk.admarket import Client
from tests.support import ADMIN, BUYER, OTHER, SELLER, Telegram, message, user


async def run():
    with tempfile.TemporaryDirectory() as tmp:
        db.DB = Path(tmp) / "market.db"
        demo.DB = Path(tmp) / "publisher.db"
        tg = Telegram()
        publisher = Telegram()
        os.environ.update(
            DEMO_TOKEN=publisher.token,
            ADMIN_IDS=str(ADMIN),
            MINI_APP_URL="https://example.test",
            PAYMENT_MODE="sandbox",
            MODERATOR_IDS="",
        )
        demo.setup()
        db.init_db()
        api.app.state.bot = tg
        api.app.state.bot_name = "market_bot"
        for uid in (ADMIN, BUYER, SELLER, OTHER):
            db.register(user(uid))
        placement = network.manage(
            SELLER,
            "partner",
            network.Input(
                title="Sample_developer_bot", category="Игры", target="mini", reward="Одна попытка"
            ),
        )
        network.moderate(
            ADMIN,
            "partner",
            network.Input(id=placement["id"], title=placement["challenge"], flag=True),
        )
        keys = network.manage(SELLER, "rotate", network.Input(id=placement["id"]))
        demo.client = Client(
            "https://example.test",
            keys["key"],
            keys["webhook_secret"],
            transport=httpx.ASGITransport(app=api.app),
        )
        campaign = network.manage(
            BUYER,
            "campaign",
            network.Input(
                nonce="demo-browser-test",
                category="Игры",
                target="mini",
                title="Турнир",
                body="Начало утром",
                question="Когда?",
                choices=["Утром", "Вечером"],
            ),
        )
        network.moderate(ADMIN, "campaign", network.Input(id=campaign["id"], flag=True))
        network.manage(BUYER, "start", network.Input(id=campaign["id"]))
        config = uvicorn.Config(demo.demo, port=0, host="127.0.0.1", log_level="error")
        listener = config.bind_socket()
        origin = "http://127.0.0.1:" + str(listener.getsockname()[1])
        server = uvicorn.Server(config)
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(
                    executable_path=os.getenv("CHROMIUM_PATH") or shutil.which("chromium")
                )
                page = await browser.new_page(viewport={"width": 320, "height": 700})
                page.set_default_timeout(10000)
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                await page.route(
                    "**/*",
                    lambda r: (
                        r.continue_() if r.request.url.startswith(origin + "/") else r.abort()
                    ),
                )
                data = dict(
                    auth_date=str(db.now()), user=user(OTHER).model_dump_json(exclude_none=True)
                )
                key = hmac.digest(b"WebAppData", publisher.token.encode(), "sha256")
                raw = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
                signed = urlencode({**data, "hash": hmac.digest(key, raw.encode(), "sha256").hex()})
                await page.add_init_script(
                    "window.Telegram={WebApp:{ready(){},openTelegramLink(x){window.link=x},initData:"
                    + json.dumps(signed)
                    + "}}"
                )
                await page.goto(origin)
                await page.get_by_text("Попыток · 0").wait_for()
                await page.get_by_text("Получить рекламное задание").click()
                await page.get_by_text("Открыть задание").click()
                link = await page.evaluate("window.link")
                assert link.startswith("https://t.me/market_bot?start=ad_")
                token = link.split("ad_")[-1]
                await network.show_task(message(OTHER).as_(tg), OTHER, token)
                await asyncio.sleep(3.1)
                network.answer(OTHER, token, 0)
                event = await demo.client.next_event()
                demo.grant(event)
                await demo.client.ack(event["id"])
                await page.get_by_text("Обновить баланс").click()
                await page.get_by_text("Попыток · 1").wait_for()
                assert await page.evaluate(
                    "document.documentElement.scrollWidth <= window.innerWidth"
                )
                assert (await demo.client.stats())["billed"] == 1
                assert not errors, errors
                await browser.close()
        finally:
            server.should_exit = True
            await task
            await demo.client.close()
            await tg.session.close()
            await publisher.session.close()
    print("Мини-приложение издателя, SDK, выдача попытки и тестовый расчёт проверены.")


if __name__ == "__main__":
    asyncio.run(run())
