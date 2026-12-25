"""Оформление из каталога и отклика, биржа, формы площадки."""

import json
import re
import secrets
from datetime import datetime

from . import channels, control, creative, market, orders, views
from .config import TZ, Error, display, durations, format_name, require
from .database import connection, now
from .finance import money
from .keyboards import number, page, show

CANCEL = [[("Отмена", "home")]]
MATERIAL = "Пришлите рекламный текст, одно фото или видео. Поддерживаются подписи, ссылки и форматирование."
PRICE = "Укажите сумму в рублях от 100 до 1 000 000, например 500,50."
DATE = "Введите дату и время по Москве в формате ДД.ММ.ГГГГ ЧЧ:ММ или выберите интервал ниже."


def topics(action):
    return [[(c, f"{action}:{i}")] for i, c in enumerate(channels.CATEGORIES)]


def category(key):
    i = number(key)
    require(0 <= i < len(channels.CATEGORIES))
    return channels.CATEGORIES[i]


def token():
    return secrets.token_hex(6)


async def preview(m, state, d, bot, uid):
    d.pop("ts", None)
    await creative.send(bot, uid, d["creative"])
    await state.set_data({**d, "step": "details", "nonce": token()})
    rows = []
    if not d.get("locked"):
        rows = [[("Изменить материал", "redo"), ("URL-кнопка", "buttons")]]
    if d["kind"] == "request":
        text = "Предпросмотр заявки. Материал увидят продавцы. Выберите тему."
        rows += topics("topic")
    else:
        text = f"Предпросмотр · {d['title']} · {money(d['price'])} (тест)\n{DATE}"
        options = [(10, "Через 10 мин"), (60, "Через час"), (1440, "Через сутки")]
        if d["top"] == 60:
            options.insert(0, (2, "Через 2 мин"))
        rows.append([(label, f"later:{minutes}") for minutes, label in options])
    await show(m, text, rows + CANCEL)


async def confirm(m, state, d, ts):
    require(d.get("step") == "details" and d.get("kind") in ("c", "o"))
    orders.valid_time(ts, d["top"])
    nonce = token()
    await state.update_data(ts=ts, nonce=nonce)
    await show(
        m,
        f"Подтвердите заказ · {d['title']}\n{display(ts)} · {format_name(d['top'])}\n"
        f"В резерв уйдёт {money(d['price'])} тестовых средств. После согласия продавца бот опубликует материал в канале.",
        [[("Подтвердить заказ", f"submit:{nonce}")], [("Изменить время", "date")]] + CANCEL,
    )


async def start_order(m, state, uid, bot, kind, key):
    with connection() as db:
        r = orders.source(db, uid, kind, key)
    d = dict(
        step="material",
        kind=kind,
        key=key,
        price=r["price"],
        title=r["title"],
        top=durations(r["chat_id"])[0],
    )
    if r["creative"]:
        d.update(creative=json.loads(r["creative"]), locked=True)
        return await preview(m, state, d, bot, uid)
    await state.set_data(d)
    await show(
        m,
        f"{d['title']} · {money(d['price'])} · {format_name(d['top'])} · тест\n{MATERIAL}",
        CANCEL,
    )


async def input_text(m, state, uid, bot):
    text = (m.text or "").strip()
    d = await state.get_data()
    step = d.get("step")
    if step == "material":
        d["creative"] = creative.pack(m)
        return await preview(m, state, d, bot, uid)
    require(text, "Пришлите текст или выберите раздел меню.")
    if step in ("query", "budget"):
        filters = d["filters"]
        if step == "query":
            require(1 <= len(text.lstrip("@")) <= 80, "Введите от 1 до 80 символов.")
            filters["query"] = text.lstrip("@")
        else:
            filters["budget"] = channels.parse_price(text)
        await state.set_data({"filters": filters})
        return await views.catalog(m, uid, 0, filters)
    if step == "buttons":
        lines = text.splitlines()
        require(1 <= len(lines) <= 5, "Можно добавить до пяти кнопок.")
        d["creative"] = {
            **d["creative"],
            "buttons": [creative.parse_button(line) for line in lines],
        }
        return await preview(m, state, d, bot, uid)
    if step == "details" and d["kind"] != "request":
        try:
            ts = int(datetime.strptime(text, "%d.%m.%Y %H:%M").replace(tzinfo=TZ).timestamp())
        except (ValueError, OverflowError, OSError):
            raise Error(DATE) from None
        return await confirm(m, state, d, ts)
    if step == "request_budget":
        price = channels.parse_price(text)
        nonce = token()
        await state.update_data(price=price, nonce=nonce)
        return await show(
            m,
            f"Опубликовать на бирже?\n{d['category']} · до {money(price)} (тест)\nРезерв появится только после оформления заказа.",
            [[("Опубликовать заявку", f"post:{nonce}")]] + CANCEL,
        )
    if step == "channel":
        match = re.fullmatch(r"(?:@|https://t\.me/)([a-zA-Z0-9_]{4,32})/?", text)
        require(match, "Пришлите @username или https://t.me/username.")
        chat = await channels.verify(bot, "@" + match[1], uid)
        await state.set_data({"step": "theme", "cid": chat.id})
        return await show(m, f"{chat.title} · выберите категорию.", topics("theme") + CANCEL)
    if step in ("price", "addprice"):
        price = channels.parse_price(text)
        if step == "addprice":
            await channels.add(bot, uid, d["cid"], d["category"], price)
        else:
            await channels.change(bot, uid, d["cid"], "price", price)
        await state.clear()
        return await views.my_channel(m, uid, d["cid"])
    if step in ("support", "reply"):
        tid = control.ticket(uid, text, d.get("tid"))
        await state.clear()
        return await show(
            m, f"Сообщение по обращению №{tid} принято.", [[("В кабинет", "profile")]]
        )
    if step == "complain":
        orders.complain(uid, d["oid"], text)
        await state.clear()
        return await views.order(m, uid, d["oid"])
    raise Error("Выберите действие кнопкой. /start — главное меню.")


async def callback(m, state, uid, bot, args):
    d = await state.get_data()
    filters = d.get("filters", {}).copy()
    step = d.get("step")
    match args:
        case ["catalog", offset]:
            await state.set_data({"filters": filters})
            return await views.catalog(m, uid, page(offset), filters)
        case ["reset"]:
            filters = {}
        case ["sort"]:
            return await show(
                m,
                "Сортировать по",
                [[(v[0], f"sort:{k}")] for k, v in channels.SORT.items()]
                + [[("‹ Каталог", "catalog:0")]],
            )
        case ["sort", key]:
            require(key in channels.SORT)
            filters["sort"] = key
        case ["categories"]:
            return await show(
                m,
                "Выберите тематику",
                topics("filter") + [[("Все темы", "filter:all")]],
            )
        case ["filter", key]:
            if key == "all":
                filters.pop("category", None)
            else:
                filters["category"] = category(key)
        case [key] if key in ("budget", "query"):
            await state.set_data(dict(step=key, filters=filters))
            return await show(
                m,
                "Введите название канала или @username."
                if key == "query"
                else "Максимальная цена. " + PRICE,
                [[("‹ Каталог", "catalog:0")]],
            )
        case [op, key] if op in ("buy", "choose"):
            return await start_order(
                m, state, uid, bot, "o" if op == "choose" else "c", number(key)
            )
        case ["newrequest"]:
            await state.set_data(dict(step="material", kind="request"))
            return await show(m, "Новая заявка. " + MATERIAL, CANCEL)
        case [key] if key in ("buttons", "redo") and step == "details" and not d.get("locked"):
            await state.update_data(
                step="buttons" if key == "buttons" else "material", nonce=token()
            )
            return await show(
                m,
                MATERIAL
                if key == "redo"
                else "По одной кнопке на строку, до пяти. Формат «Название | https://example.com».",
                CANCEL,
            )
        case ["date"] if step == "details":
            await state.update_data(nonce=token())
            return await show(m, DATE.split(" или")[0] + ".", CANCEL)
        case ["later", minutes] if minutes in ("2", "10", "60", "1440"):
            return await confirm(m, state, d, ((now() + 59) // 60 + int(minutes)) * 60)
        case ["submit", nonce] if step == "details" and nonce == d.get("nonce") and "ts" in d:
            oid = orders.create(
                uid,
                d["kind"],
                d["key"],
                d["price"],
                d["creative"],
                d["ts"],
                nonce,
                d["top"],
            )
            await state.clear()
            return await views.order(m, uid, oid)
        case ["topic", key] if step == "details" and d["kind"] == "request":
            await state.update_data(step="request_budget", category=category(key), nonce=token())
            return await show(m, "Бюджет заявки. " + PRICE, CANCEL)
        case ["post", nonce] if (
            step == "request_budget" and nonce == d.get("nonce") and "price" in d
        ):
            rid = market.create(uid, d["creative"], d["category"], d["price"])
            await state.clear()
            return await views.request_card(m, uid, rid)
        case ["add"]:
            me = await bot.get_me()
            await state.set_data(dict(step="channel"))
            return await show(
                m,
                f"Назначьте @{me.username} администратором публичного канала с правами публикации и удаления. Пришлите @username или ссылку на канал.",
                CANCEL,
            )
        case ["theme", key] if step == "theme":
            await state.update_data(step="addprice", category=category(key))
            return await show(m, "Цена размещения. " + PRICE, CANCEL)
        case ["price", key]:
            cid = number(key)
            channels.channel(cid, uid)
            await state.set_data(dict(step="price", cid=cid))
            return await show(
                m,
                "Новая цена. " + PRICE + " Существующие отклики и заказы сохранят свою цену.",
                CANCEL,
            )
        case [op, key] if op in ("pause", "resume", "resubmit", "my"):
            cid = number(key)
            if op != "my":
                await channels.change(bot, uid, cid, op)
            await state.clear()
            return await views.my_channel(m, uid, cid)
        case [mode, offset] if mode in ("board", "mine"):
            await state.clear()
            return await views.requests(m, uid, mode, page(offset))
        case [op, key] if op in ("sample", "close", "request"):
            rid = number(key)
            if op == "close":
                market.close(uid, rid)
            if op == "sample":
                r = views.request(uid, rid)
                return await creative.send(bot, uid, r["creative"], r["description"])
            return await views.request_card(m, uid, rid)
        case [op, key, offset] if op in ("pick", "offers"):
            return await views.offers(m, uid, number(key), page(offset), op == "pick")
        case ["offer", key, ch, price]:
            market.offer(uid, number(key), number(ch), number(price))
            return await show(m, "Предложение отправлено.", [[("‹ Заявки", "board:0")]])
        case _:
            raise Error("Кнопка устарела. Выберите действие заново.")
    await state.set_data({"filters": filters})
    await views.catalog(m, uid, 0, filters)
