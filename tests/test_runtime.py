import asyncio
import logging
import os
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.types import Update

from app import analytics, bot, channels, config, monitor, setup

from .support import BUYER, CID, SELLER, Case, message


class Runtime(Case):
    async def test_polling(self):
        seen = asyncio.Event()

        async def mock(session, bot, method, **kwargs):
            name = method.__api_method__
            if name == "getWebhookInfo":
                return SimpleNamespace(url="")
            if name == "getUpdates":
                if method.limit == 1:
                    return []
                if method.offset is None:
                    return [Update(update_id=88, message=message(BUYER, "/start"))]
                await asyncio.sleep(0.01)
                return []
            result = await self.tg(method)
            if name == "sendMessage":
                seen.set()
            return result

        monitor.last_poll = 0
        with patch.object(AiohttpSession, "make_request", mock), redirect_stdout(StringIO()):
            task = asyncio.create_task(bot.run(self.tg.token))
            try:
                await asyncio.wait_for(seen.wait(), 5)
                await bot.dp.stop_polling()
                await asyncio.wait_for(task, 5)
            finally:
                if not task.done():
                    task.cancel()
        self.assertEqual(monitor.last_poll, self.t)
        self.assertIn("AdMarket", self.tg.sent("sendMessage", BUYER)[0].text)

    async def test_setup_token_not_printed(self):
        path = Path(self.tmp.name)
        out = StringIO()
        with (
            patch.object(setup, "ROOT", path),
            patch("sys.stdin.isatty", return_value=True),
            patch("getpass.getpass", return_value=self.tg.token),
            patch("builtins.input", side_effect=["101", str(CID), "https://ads.example.org", ""]),
            redirect_stdout(out),
        ):
            setup.configure(path)
        self.assertNotIn(self.tg.token, out.getvalue())
        self.assertEqual((path / ".env").stat().st_mode & 0o777, 0o600)
        with patch.object(config, "ROOT", path), patch.dict(os.environ, {}, clear=True):
            self.assertEqual(config.load(), self.tg.token)
            self.assertEqual(config.fast_channel(), CID)
        log = bot.SafeLog().format(
            logging.makeLogRecord({"msg": "bot" + self.tg.token + "/sendMessage"})
        )
        self.assertNotIn(self.tg.token, log)

    async def test_http_and_stats(self):
        await self.add()

        class Session:
            status = 200

            def get(self, url, allow_redirects):
                self.content = self
                return self

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def iter_chunked(self, n):
                for i, views in enumerate(["1.5K", "500"], 1):
                    yield f'<div class="tgme_widget_message" data-post="testchannel{abs(CID)}/{i}"><span class="tgme_widget_message_views">{views}</span></div>'.encode()

        session = Session()
        await analytics.refresh(self.tg, session, CID, SELLER)
        self.assertEqual(channels.channel(CID)["avg_views"], 1000)
        session.status = 503
        await analytics.refresh(self.tg, session, CID, SELLER)
        self.assertIsNone(channels.channel(CID)["avg_views"])
        self.tg.delete = False
        await analytics.refresh(self.tg, session, CID, SELLER)
        self.assertFalse(channels.catalog(BUYER))
