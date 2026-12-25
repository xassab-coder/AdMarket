import asyncio
import logging
import os
import re
import signal
import traceback
from contextlib import contextmanager, suppress
from functools import partial

import aiohttp
import uvicorn
from aiogram import Bot, Dispatcher, F
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import PRODUCTION, TEST
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramConflictError,
    TelegramForbiddenError,
    TelegramUnauthorizedError,
)
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.methods import GetUpdates
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonWebApp,
    Message,
    PreCheckoutQuery,
    WebAppInfo,
)

from . import (
    analytics,
    api,
    catalog,
    config,
    control,
    creative,
    database,
    hooks,
    monitor,
    network,
    notifications,
    orders,
    publication,
    stars,
    ton,
    views,
)
from .config import Error, require
from .keyboards import BUY, MENU, ORDERS, PROFILE, SELL, number, page, show

dp = Dispatcher(events_isolation=SimpleEventIsolation())


def log_error(where, exc):
    frame = traceback.extract_tb(exc.__traceback__)[-1]
    logging.error(
        "%s · %s · %s:%d",
        where,
        type(exc).__name__,
        os.path.basename(frame.filename),
        frame.lineno,
    )


def mini_button(text="Открыть AdMarket", path=""):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=text, web_app=WebAppInfo(url=os.environ["MINI_APP_URL"].rstrip("/") + path)
                )
            ]
        ]
    )


async def home(m, state):
    await state.clear()
    if os.getenv("MINI_APP_URL"):
        return await m.answer("AdMarket · реклама в Telegram", reply_markup=mini_button())
    await m.answer(
        "AdMarket · биржа рекламы\nСредства тестовые. Публикации в каналах настоящие.\nВыберите раздел.",
        reply_markup=MENU,
    )


async def action(m, state, uid, bot, args):
    match args:
        case ["home"]:
            return await home(m, state)
        case ["adm", *rest]:
            return await control.panel(m, uid, rest, bot, state)
        case ["profile"]:
            await state.clear()
            return await views.profile(m, uid)
        case ["history", offset]:
            return await views.history(m, uid, page(offset))
        case ["support"]:
            await state.set_data({"step": "support"})
            return await show(
                m,
                "Опишите вопрос одним сообщением до 1000 символов. Ответ придёт сюда. Не отправляйте пароли и токены.",
                [[("Отмена", "profile")]],
            )
        case ["sell", offset]:
            await state.clear()
            return await views.sell(m, uid, page(offset))
        case [mode, offset] if mode in ("orders", "all", "disputes"):
            await state.clear()
            return await views.order_list(m, uid, page(offset), mode)
        case ["material", key]:
            o = orders.get(uid, number(key))
            return await creative.send(bot, uid, o["creative"], o["material"])
        case ["dispute", key]:
            o = orders.get(uid, number(key))
            require(uid in (o["buyer_id"], o["seller_id"]) and o["status"] in ("live", "closing"))
            await state.set_data(dict(step="complain", oid=o["id"]))
            return await show(
                m,
                "Опишите проблему в 5–500 символах. Резерв будет заморожен до решения администратора.",
                [[("Отмена", f"order:{key}")]],
            )
        case [op, key] if op in ("accept", "reject", "cancel", "order"):
            oid = number(key)
            if op != "order":
                await orders.decide(bot, uid, oid, op)
            await state.clear()
            return await views.order(m, uid, oid)
        case _:
            return await catalog.callback(m, state, uid, bot, args)


async def handle(m, user, state, bot, data=None):
    try:
        require(user and m.chat.id == user.id and not user.is_bot, "Нет доступа.")
        start = (m.text or "") if not data else ""
        referred = re.fullmatch(r"/start ref_([A-Za-z0-9_-]{16})", start)
        new_user = referred and not database.read(
            "SELECT 1 FROM users WHERE telegram_id=?", user.id
        )
        database.register(user)
        uid = user.id
        if new_user:
            network.invite(uid, referred[1])
        if match := re.fullmatch(r"/start ad_([A-Za-z0-9_-]{32})", start):
            api.limit(("quiz", uid), 12)
            return await network.show_task(m, uid, match[1])
        if match := re.fullmatch(r"quiz:([A-Za-z0-9_-]{32}):([0-3])", data or ""):
            api.limit(("answer", uid), 12)
            return await m.answer(network.answer(uid, match[1], int(match[2])))
        if os.getenv("MINI_APP_URL"):
            if data:
                bits = data.split(":")
                if len(bits) == 2 and bits[0] in ("accept", "reject"):
                    oid = number(bits[1])
                    if orders.get(uid, oid)["stage"]:
                        await stars.decide(bot, uid, oid, bits[0])
                        return await show(
                            m, "Заказ принят." if bits[0] == "accept" else "Заказ отклонён."
                        )
                if not data.startswith(
                    (
                        "order:",
                        "material:",
                        "orders:",
                        "accept:",
                        "reject:",
                        "cancel:",
                        "dispute:",
                        "adm:",
                        "disputes:",
                        "all:",
                    )
                ):
                    return await home(m, state)
            else:
                cmd = (m.text or "").split("@")[0].split(" ")[0]
                if cmd in ("/paysupport", "/support"):
                    await state.set_data({"step": "support"})
                    return await m.answer(
                        "Укажите номер заказа и опишите вопрос. Ответ придёт в этот чат."
                    )
                if cmd == "/admin" and uid in config.admins():
                    return await m.answer(
                        "Управление AdMarket",
                        reply_markup=mini_button("Открыть управление", "/?page=admin"),
                    )
                if cmd == "/legacyadmin" and uid in config.admins():
                    return await views.order_list(m, uid, 0, "disputes")
                if cmd == "/legacy":
                    return await views.order_list(m, uid, 0)
                if (await state.get_data()).get("step") not in (
                    "support",
                    "reply",
                    "complain",
                ) or cmd.startswith("/"):
                    return await home(m, state)
        if data is not None:
            require(
                1 <= len(data) <= 64 and re.fullmatch(r"[a-z0-9:-]+", data),
                "Кнопка устарела.",
            )
            return await action(m, state, uid, bot, data.split(":"))
        text = m.text or ""
        command = text.split(maxsplit=1)[0].split("@")[0] if text.strip() else ""
        if command in ("/start", "/cancel", "/menu"):
            return await home(m, state)
        if command == "/admin":
            return await control.panel(m, uid, [], bot, state)
        menus = {BUY: "reset", SELL: "sell:0", ORDERS: "orders:0", PROFILE: "profile"}
        if text in menus:
            await state.clear()
            return await action(m, state, uid, bot, menus[text].split(":"))
        return await catalog.input_text(m, state, uid, bot)
    except Error as exc:
        message = str(exc)
    except (TelegramBadRequest, TelegramForbiddenError):
        message = "Telegram отклонил действие. Проверьте ссылку, материал и права бота. Состояние заказа доступно в «Мои заказы»."
    except (TelegramAPIError, TimeoutError):
        message = "Telegram временно недоступен. Проверьте статус в меню и повторите позже."
    except Exception as exc:
        log_error("Ошибка действия", exc)
        message = "Сбой обработки. Проверьте состояние в меню. Если ошибка повторится, напишите в поддержку."
    await m.answer(message)


@dp.pre_checkout_query()
async def pay_check(q: PreCheckoutQuery):
    try:
        require(stars.mode() == "telegram-test" and os.getenv("MINI_APP_URL"))
        stars.checkout(q.from_user.id, q.invoice_payload, q.total_amount, q.currency, q.id)
    except Error as exc:
        return await q.answer(ok=False, error_message=str(exc))
    await q.answer(ok=True)


def process_receipt(m):
    if not os.getenv("MINI_APP_URL") or stars.mode() != "telegram-test":
        return
    if p := m.successful_payment:
        stars.receive(
            m.chat.id, p.invoice_payload, p.total_amount, p.currency, p.telegram_payment_charge_id
        )
    elif p := m.refunded_payment:
        stars.refunded(p.telegram_payment_charge_id, m.chat.id, p.total_amount, p.currency)


@dp.message(F.chat.type == "private")
async def message(m: Message, state, bot):
    if m.successful_payment or m.refunded_payment:
        return process_receipt(m)
    await handle(m, m.from_user, state, bot)


@dp.callback_query()
async def callback(q: CallbackQuery, state, bot):
    if not isinstance(q.message, Message) or q.message.chat.type != "private" or not q.data:
        return await q.answer("Нет доступа.")
    try:
        await q.answer()
    except TelegramAPIError as exc:
        log_error("Ответ на кнопку", exc)
    await handle(q.message, q.from_user, state, bot, q.data)


@dp.channel_post()
async def post(m: Message):
    monitor.event(m)


@dp.edited_channel_post()
async def edit(m: Message):
    monitor.event(m, True)


async def periodic(stop, action, seconds, *args):
    while not stop.done():
        try:
            await action(*args)
        except Exception as exc:
            log_error(action.__module__, exc)
            try:
                api.record_error(action.__module__ + " · " + type(exc).__name__)
            except Exception as log_exc:
                log_error("Ошибка записи журнала", log_exc)
        await asyncio.wait([stop], timeout=seconds)


async def maintenance():
    with database.connection(True) as db:
        db.execute("DELETE FROM events WHERE ts<?", (database.now() - 3 * 86400,))
    await asyncio.to_thread(database.backup, False)


async def polling_status(make_request, bot, method, *, stop):
    try:
        result = await make_request(bot, method)
    except (TelegramConflictError, TelegramUnauthorizedError):
        # Dispatcher normally retries forever, even when another host owns this token.
        if isinstance(method, GetUpdates) and not stop.done():
            stop.set_result(
                Error("Опрос Telegram остановлен. Проверьте токен и другие экземпляры.")
            )
        raise
    if isinstance(method, GetUpdates):
        # Commit payments before Dispatcher advances the offset. Delivery can repeat.
        for update in result:
            if update.message and update.message.chat.type == "private":
                process_receipt(update.message)
        monitor.poll_ok()
    return result


class LocalServer(uvicorn.Server):
    @contextmanager
    def capture_signals(self):
        yield

    async def serve(self):
        try:
            await super().serve()
        except SystemExit as exc:
            # Uvicorn exits on bind failure. Let the supervisor release the bot and lock.
            raise Error("Не удалось запустить HTTP-сервер. Проверьте PORT.") from exc


async def connect(bot, url):
    while True:
        try:
            api.app.state.bot_name = (await bot.get_me()).username
            info = await bot.get_webhook_info()
            require(not info.url, "У бота активен вебхук. Остановите его перед запуском опроса.")
            if url:
                stars.bind(bot.id)
            # No offset, so Telegram will deliver the first update again to Dispatcher.
            await bot.get_updates(
                limit=1, timeout=0, allowed_updates=dp.resolve_used_update_types()
            )
            if url:
                await bot.set_chat_menu_button(
                    menu_button=MenuButtonWebApp(
                        text="Открыть AdMarket", web_app=WebAppInfo(url=url)
                    )
                )
            return
        except TelegramUnauthorizedError:
            raise Error("Токен отклонён Telegram.") from None
        except TelegramConflictError:
            raise Error("Остановите другой экземпляр бота.") from None
        except (TelegramAPIError, TimeoutError) as exc:
            log_error("Нет связи с Telegram. Повтор через 15 секунд", exc)
            await asyncio.sleep(15)


async def supervise(bot, session, url, stop):
    jobs = [
        (publication.tick, 2, bot),
        (monitor.tick, 3, bot, session),
        (notifications.tick, 1, bot),
        (analytics.tick, 60, bot, session),
        (maintenance, 86400),
    ]
    server = None
    polling = None
    tasks = []
    try:
        if url:
            server = LocalServer(
                uvicorn.Config(
                    api.app,
                    host="0.0.0.0" if config.cloud() else "127.0.0.1",
                    port=config.port(),
                    log_config=None,
                    access_log=False,
                    proxy_headers=False,
                    timeout_graceful_shutdown=15,
                    lifespan="off",
                )
            )
            web = asyncio.create_task(server.serve())
            tasks.append(web)
            while not server.started:
                await asyncio.wait([web, stop], timeout=0.05, return_when=asyncio.FIRST_COMPLETED)
                if web.done():
                    web.result()
                    raise Error("HTTP-сервер остановлен при запуске.")
                if stop.done():
                    return
            jobs.extend([(stars.tick, 4, bot), (ton.tick, 20), (hooks.tick, 5)])
        polling = asyncio.create_task(
            dp.start_polling(
                bot,
                close_bot_session=False,
                handle_signals=False,
                polling_timeout=10,
                allowed_updates=dp.resolve_used_update_types(),
                tasks_concurrency_limit=50,
                tasks_shutdown_timeout=15,
            )
        )
        tasks.append(polling)
        tasks.extend(asyncio.create_task(periodic(stop, *job)) for job in jobs)
        api.app.state.ready = True
        print("AdMarket запущен.", flush=True)
        done, _ = await asyncio.wait([stop, *tasks], return_when=asyncio.FIRST_COMPLETED)
        if not stop.done() and polling not in done:
            raise Error("Неожиданно остановлен служебный процесс.")
    finally:
        api.app.state.ready = False
        if not stop.done():
            stop.set_result(None)
        if server:
            server.should_exit = True
        if polling and not polling.done():
            tasks.append(asyncio.create_task(dp.stop_polling()))
        # Let in-flight calls commit before closing either HTTP session.
        if tasks:
            _, unfinished = await asyncio.wait(tasks, timeout=20)
            if unfinished:
                logging.warning("Истёк срок завершения. Прервано задач: %d", len(unfinished))
                for task in unfinished:
                    task.cancel()
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for result in results:
                if isinstance(result, Exception):
                    raise result


async def run(token, stop=None):
    if stop is None:
        stop = asyncio.get_running_loop().create_future()
    stars.check_mode()
    url = os.getenv("MINI_APP_URL", "").rstrip("/")
    if url:
        require((config.ROOT / "web/dist/index.html").is_file(), "Соберите Mini App.")
    if os.getenv("REQUIRE_EXISTING_DB") == "yes":
        require(
            database.DB.is_file() and database.DB.stat().st_size > 0, "Рабочая база не найдена."
        )
    database.init_db()
    if not url:
        require(
            not database.read("SELECT 1 FROM deployment"), "Укажите MINI_APP_URL для этой базы."
        )
    if database.read("SELECT 1 FROM partners WHERE key_hash IS NOT NULL LIMIT 1"):
        network.secret("startup")
    for row in database.read("""SELECT DISTINCT channel_id FROM orders WHERE status IN
            ('accepted','sending','live','closing','waiting') OR cleanup IN ('pending','deleting','unknown')"""):
        require(
            config.can_publish(row[0]),
            "Есть незавершённые размещения вне списка тестовых каналов. Проверьте прежнюю установку.",
        )
    async with (
        Bot(
            token,
            session=AiohttpSession(
                timeout=12, api=TEST if stars.mode() == "telegram-test" else PRODUCTION
            ),
        ) as bot,
        aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=7)) as session,
    ):
        api.app.state.bot = bot
        bot.session.middleware(partial(polling_status, stop=stop))
        startup = asyncio.create_task(connect(bot, url))
        try:
            await asyncio.wait([startup, stop], return_when=asyncio.FIRST_COMPLETED)
        finally:
            if not startup.done():
                startup.cancel()
            with suppress(asyncio.CancelledError):
                await startup
        if not stop.done():
            publication.recover()
            await supervise(bot, session, url, stop)
        if stop.done() and stop.result():
            raise stop.result()


async def service(token):
    loop = asyncio.get_running_loop()
    stop = loop.create_future()

    def shutdown():
        if not stop.done():
            api.app.state.ready = False
            stop.set_result(None)

    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, shutdown)
    await run(token, stop)


class SafeLog(logging.Formatter):
    def format(self, record):
        return re.sub(r"\d{5,16}(:|%3[Aa])[\w-]{15,}", "[скрыто]", super().format(record))


def main():
    os.umask(0o077)
    handler = logging.StreamHandler()
    handler.setFormatter(SafeLog("%(asctime)s %(levelname)s %(message)s"))
    logging.basicConfig(level=logging.WARNING, handlers=[handler], force=True)
    try:
        token = config.load()
        with database.exclusive():
            asyncio.run(service(token))
    except Error as exc:
        raise SystemExit(str(exc)) from None
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        log_error("Остановка бота", exc)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
