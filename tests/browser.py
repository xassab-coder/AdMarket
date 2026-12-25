"""Optional Chromium smoke test. Run as python -m tests.browser."""

import hmac
import json
import os
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

import uvicorn
from playwright.sync_api import sync_playwright

from app import api, creative, stars
from app import database as db
from tests.support import ADMIN, BUYER, CID, SELLER, Telegram, message, user

with TemporaryDirectory() as tmp, sync_playwright() as pw:
    os.environ.update(
        ADMIN_IDS=str(ADMIN),
        PAYMENT_MODE="sandbox",
        ALLOW_TEST_POSTS="yes",
        TEST_CHANNEL_ID=str(CID),
        TEST_FAST_REVIEW="0",
        MINI_APP_URL="https://test.invalid",
    )
    db.DB = Path(tmp) / "test.db"
    db.init_db()
    api.app.state.bot = Telegram()
    api.app.state.bot_name = "market_bot"

    def raw(uid):
        d = dict(
            auth_date=str(db.now()),
            user=user(uid).model_dump_json(exclude={"is_bot"}, exclude_none=True),
        )
        data = "\n".join(f"{k}={d[k]}" for k in sorted(d))
        return urlencode(
            {
                **d,
                "hash": hmac.digest(
                    hmac.digest(b"WebAppData", api.app.state.bot.token.encode(), "sha256"),
                    data.encode(),
                    "sha256",
                ).hex(),
            }
        )

    for u in [BUYER, SELLER, ADMIN]:
        db.register(user(u))
    config = uvicorn.Config(api.app, port=0, host="127.0.0.1", log_level="error")
    listener = config.bind_socket()
    origin = "http://127.0.0.1:" + str(listener.getsockname()[1])
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    browser = pw.chromium.launch(
        executable_path=os.getenv("CHROMIUM_PATH") or shutil.which("chromium")
    )
    page = browser.new_page(locale="ru-RU", viewport={"width": 512, "height": 512})
    page.set_viewport_size({"width": 360, "height": 800})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("response", lambda r: errors.append(str(r.status)) if r.status >= 400 else None)
    page.route(
        "**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort()
    )
    page.add_init_script(
        "window.Telegram={WebApp:{ready(){},expand(){},initData:" + json.dumps(raw(BUYER)) + "}}"
    )
    page.goto(origin)
    page.get_by_text("Пока нет заказов").first.wait_for()
    page.set_default_timeout(6000)
    output = os.getenv("CAPTURES")

    def capture(name):
        if output:
            page.wait_for_timeout(300)
            page.screenshot(path=str(Path(output) / (name + ".png")))

    capture("home")
    for width in [320, 390, 430, 768]:
        page.set_viewport_size(dict(width=width, height=820))
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.set_viewport_size(dict(width=360, height=800))
    with db.connection(True) as conn:
        conn.execute(
            "INSERT INTO channels(chat_id,owner_id,title,username,subscribers,category,price_kopecks,status,stars) VALUES(?,?,'Тестовый канал','mywork_testing',118,'Новости',1,'approved',1000)",
            (CID, SELLER),
        )
    future = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 100000))
    reserved = int(datetime.fromisoformat(future + "T12:00:00+03:00").timestamp())
    stars.create(BUYER, CID, creative.pack(message()), reserved, 1000, "browser-existing")
    page.get_by_text("Купить рекламу").first.click(timeout=3000)

    page.get_by_text("Подробнее").first.click(timeout=3000)
    page.get_by_text("Купить рекламу").first.click(timeout=3000)
    page.locator("textarea").first.fill("Проверка оформления")
    page.get_by_role("button", name="Ближайшее свободное время").click()
    page.get_by_text("Выбрано:", exact=False).wait_for()
    page.locator("input[type=date]").fill(future)
    page.locator(".slot.busy").get_by_text("12:00", exact=True).wait_for()
    assert page.get_by_role("button", name="12:00 Занято").is_disabled()
    page.locator("input[type=time]").fill("12:30")
    page.get_by_text("Это время занято другой рекламой. Выберите свободное.").wait_for()
    assert page.get_by_text("Отправить заказ").is_disabled()
    page.locator(".slot.busy").first.evaluate("n=>n.scrollIntoView({block:'center'})")
    capture("calendar")
    page.locator("input[type=time]").fill("14:50")
    page.get_by_text("Отправить заказ").first.click()
    page.get_by_text("На согласовании", exact=True).first.wait_for()

    assert "На согласовании" in page.locator("body").inner_text()
    page.set_default_timeout(8500)
    page.evaluate("d=>window.Telegram.WebApp.initData=d", raw(SELLER))
    page.get_by_text("Обновить").click()
    page.get_by_text("Принять", exact=True).click()
    page.get_by_text("Ждёт оплаты", exact=True).first.wait_for()
    page.evaluate("d=>window.Telegram.WebApp.initData=d", raw(BUYER))
    page.get_by_text("Обновить").click()
    page.on("dialog", lambda d: d.accept(challenge) if d.type == "prompt" else d.accept())
    page.get_by_text("Оплатить ", exact=False).first.click()
    page.get_by_text("Запланирован", exact=True).first.wait_for()

    page.get_by_text("Профиль", exact=True).first.click()
    page.get_by_text("Финансы и TON").click()
    page.get_by_text("Подключить через TON Connect").wait_for()
    page.evaluate("d=>window.Telegram.WebApp.initData=d", raw(ADMIN))
    page.locator("nav").get_by_text("Профиль").click()
    page.get_by_text("Управление", exact=True).first.click()
    sel = page.locator("select").first
    for section in [
        "users",
        "orders",
        "channels",
        "disputes",
        "settings",
        "stats",
        "entries",
        "errors",
        "audit",
        "refunds",
    ]:
        sel.select_option(section)
        page.wait_for_timeout(200)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")

    def switch(uid, section):
        page.evaluate("d=>window.Telegram.WebApp.initData=d", raw(uid))
        page.locator("nav").get_by_text(section, exact=True).click()

    def button(label):
        return page.get_by_role("button", name=label, exact=True)

    def form(label, value):
        page.get_by_label(label, exact=True).fill(value)

    for section in ("partners", "campaigns", "risk", "delivery", "categories", "referrals"):
        sel.select_option(section)
        page.wait_for_timeout(150)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    switch(BUYER, "Главная")
    button("Создать кампанию").click()
    form("Название объявления", "Летние занятия")
    form("Текст объявления", "Курс по фотографии в июле")
    form("Вопрос по тексту", "В каком месяце курс?")
    form("Верный ответ", "Июль")
    form("Другой ответ", "Май")
    capture("editor")
    button("Отправить на модерацию").click()
    page.get_by_text("На модерации", exact=True).first.wait_for()
    switch(SELLER, "Главная")
    button("Подключить площадку").click()
    form("Имя бота", "example_sandbox_bot")
    form("Награда за верный ответ", "Дополнительная попытка")
    button("Получить код").click()
    challenge = page.locator("input[readonly]").first.input_value()
    assert challenge.startswith("AM-")
    switch(ADMIN, "Профиль")
    page.get_by_text("Управление", exact=True).click()
    sel.select_option("campaigns")
    button("Одобрить").first.click()
    page.get_by_text("На паузе", exact=True).first.wait_for()
    sel.select_option("partners")
    button("Одобрить").first.click()
    page.get_by_text("Одобрен", exact=True).first.wait_for()
    switch(BUYER, "Кампании")
    button("Запустить").click()
    page.get_by_text("Активна", exact=True).first.wait_for()
    for width in (320, 390, 430, 768):
        page.set_viewport_size(dict(width=width, height=820))
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.set_viewport_size(dict(width=390, height=844))
    capture("campaign")
    button("На паузу").click()
    button("Завершить").click()
    page.get_by_text("Завершена", exact=True).first.wait_for()
    switch(SELLER, "Профиль")
    page.get_by_text("ID " + str(SELLER), exact=True).wait_for()
    switch(SELLER, "Кампании")
    button("Мои площадки").click()
    button("Создать API-ключ").click()
    assert page.locator("input[readonly]").first.input_value().startswith("am_test_")
    button("Отозвать ключ").click()
    button("Создать API-ключ").wait_for()
    assert not errors, errors
    server.should_exit = True
    browser.close()
    thread.join(5)
    print(
        "Проверены мобильная вёрстка, заказ, согласование, тестовая оплата, кошелёк, модерация, кампания и управление API-ключом."
    )
