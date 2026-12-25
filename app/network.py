"""Opt-in CPA in sandbox. Only Telegram updates can verify an answer."""

import hashlib
import hmac
import json
import os
import re
import secrets
from typing import Literal
from urllib.parse import urlsplit

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from pydantic import BaseModel, ConfigDict, Field

from . import database as db
from . import stars
from .config import Error, admins, moderators, require
from .creative import parse_button, units
from .database import allowed, audit, connection, notify, now, one


class Input(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, str_strip_whitespace=True, str_max_length=1200
    )
    id: int = Field(default=0, ge=0, le=10**16)
    title: str = Field(default="", max_length=64)
    body: str = Field(default="", max_length=850)
    category: str = Field(default="", max_length=42)
    url: str = Field(default="", max_length=500)
    question: str = Field(default="", max_length=140)
    choices: list[str] = Field(default_factory=list, max_length=4)
    correct: int = Field(default=0, ge=0, le=3)
    target: Literal["all", "bot", "mini"] = "all"
    model: Literal["cpa_quiz"] = "cpa_quiz"
    cooldown: int = Field(default=24, ge=1, le=168)
    price: int = Field(default=10, ge=10, le=100000)
    budget: int = Field(default=100, ge=10, le=10000000)
    reward: str = Field(default="", max_length=80)
    nonce: str = Field(default="", max_length=64)
    flag: bool = False
    offset: int = Field(default=0, ge=0, le=1000000)


class RequestAd(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    telegram_id: int = Field(ge=1, lt=2**53)
    reference: str = Field(pattern=r"^[a-zA-Z0-9_-]{12,64}$")
    consent: bool


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def secret(label):
    path = db.DB.parent / "network.key"
    if not path.exists():
        require(
            not db.read("SELECT 1 FROM partners WHERE key_hash IS NOT NULL LIMIT 1"),
            "Восстановите network.key либо отзовите ключи площадок.",
        )
        with path.open("xb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(secrets.token_bytes(32))
    key = path.read_bytes()
    require(len(key) == 32 and not path.stat().st_mode & 0o077, "Проверьте права network.key.")
    return hmac.digest(key, label.encode(), "sha256").hex()


def signing_key(site):
    return secret("hook:" + site["key_hash"])


def sandbox():
    require(stars.mode() == "sandbox", "Рекламная сеть доступна только в sandbox.")


def hook_host(url):
    u = urlsplit(url)
    require(
        u.scheme == "https"
        and u.hostname
        and not u.username
        and not u.password
        and not u.query
        and not u.fragment
        and u.port in (None, 443)
        and re.fullmatch(r"https://[a-zA-Z0-9.-]+(/[a-zA-Z0-9_./-]*)?", url),
        "Нужен HTTPS URL без параметров и порта.",
    )
    require(
        u.hostname in [x.strip().lower() for x in os.getenv("WEBHOOK_HOSTS", "").split(",")],
        "Хост не разрешён. Оставьте URL пустым для получения событий через API.",
    )
    return u.hostname


def rows(c, sql, *params):
    return [dict(r) for r in c.execute(sql, params)]


def site_for(c, token):
    require(re.fullmatch(r"am_test_[a-zA-Z0-9_-]{43}", token), "Неверный API-ключ.")
    p = one(c, "SELECT * FROM partners WHERE key_hash=? AND state='approved'", digest(token))
    require(p, "Ключ отозван или площадка приостановлена.")
    allowed(c, p["owner"])
    return p


def local_site(c, uid, pid):
    p = one(c, "SELECT * FROM partners WHERE id=? AND owner=?", pid, uid)
    require(p, "Нет доступа к площадке.")
    return p


def create_site(c, uid, d):
    handle = d.title.lstrip("@").lower()
    require(
        re.fullmatch(r"[a-z][a-z0-9_]{1,28}bot", handle) and d.target != "all",
        "Укажите @username бота, включая бота Mini App.",
    )
    require(d.reward and units(d.reward) <= 100, "Опишите награду до 100 знаков.")
    if d.url:
        hook_host(d.url)
    require(
        not one(
            c,
            "SELECT 1 FROM partners WHERE handle=? AND (owner=? OR state='approved')",
            handle,
            uid,
        ),
        "Площадка уже добавлена.",
    )
    challenge = "AM-" + secrets.token_hex(8)
    pid = c.execute(
        """INSERT INTO partners(owner,handle,kind,category,reward,hook,challenge,created)
        VALUES(?,?,?,?,?,?,?,?)""",
        (uid, handle, d.target, d.category, d.reward, d.url, challenge, now()),
    ).lastrowid
    db.notify_admins(c, f"Проверьте описание @{handle} и код площадки №{pid}.")
    return dict(id=pid, challenge=challenge)


def create_campaign(c, uid, d):
    require(re.fullmatch("[a-zA-Z0-9_-]{12,64}", d.nonce), "Нужен идентификатор операции.")
    prev = one(c, "SELECT id FROM campaigns WHERE owner=? AND nonce=?", uid, d.nonce)
    if prev:
        return dict(id=prev[0])
    require(
        d.title
        and d.body
        and d.question
        and 2 <= len(d.choices) <= 4
        and d.correct < len(d.choices)
        and all(0 < units(x) <= 48 for x in d.choices)
        and len({x.casefold() for x in d.choices}) == len(d.choices),
        "Проверьте объявление, вопрос и варианты ответа.",
    )
    if d.url:
        parse_button("Подробнее | " + d.url)
    require(
        d.price % 10 == 0 and d.price <= d.budget and d.budget % d.price == 0,
        "Ставка кратна 10, бюджет должен быть кратен ставке.",
    )
    cfg = stars.options(c)
    cid = c.execute(
        """INSERT INTO campaigns(owner,title,body,url,question,choices,correct,category,
       target,budget,price,fee_pct,cooldown,created,nonce) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            uid,
            d.title,
            d.body,
            d.url,
            d.question,
            json.dumps(d.choices, ensure_ascii=False),
            d.correct,
            d.category,
            d.target,
            d.budget,
            d.price,
            cfg["network_fee_pct"],
            d.cooldown,
            now(),
            d.nonce,
        ),
    ).lastrowid
    db.notify_admins(c, f"Новое объявление №{cid}. Проверьте текст, ссылку и вопрос.")
    return dict(id=cid)


METRICS = """count(*) requested,count(s.delivered) delivered,count(s.verified) verified,
 count(s.rewarded) rewarded,count(s.billed) billed,coalesce(sum(s.net+s.fee),0) spend,
 coalesce(sum(s.net),0) earned,coalesce(sum(s.fee),0) commission,
 coalesce(sum(s.state='review'),0) frozen"""


def overview(c, uid):
    campaigns = rows(c, "SELECT * FROM campaigns WHERE owner=? ORDER BY id DESC", uid)
    sites = rows(
        c,
        """SELECT id,handle,category,kind,reward,hook,state,challenge,risk,no_fill,key_hash IS NOT NULL keyed
                    FROM partners WHERE owner=? ORDER BY id DESC""",
        uid,
    )
    stats = rows(
        c,
        f"""SELECT s.campaign,s.site,p.handle,{METRICS} FROM sessions s
      JOIN partners p ON s.site=p.id JOIN campaigns a ON s.campaign=a.id
      WHERE p.owner=? OR a.owner=? GROUP BY s.campaign,s.site""",
        uid,
        uid,
    )
    return dict(
        campaigns=campaigns, sites=sites, stats=stats, fee_pct=stars.options(c)["network_fee_pct"]
    )


def manage(uid, action, d):
    sandbox()
    with connection(True) as c:
        allowed(c, uid)
        if action == "overview":
            return overview(c, uid)
        if action in ("partner", "campaign"):
            require(
                one(c, "SELECT 1 FROM categories WHERE active=1 AND name=?", d.category),
                "Выберите категорию.",
            )
            return create_site(c, uid, d) if action == "partner" else create_campaign(c, uid, d)
        if action in ("rotate", "revoke"):
            p = local_site(c, uid, d.id)
            require(
                p["state"] == "approved" or action == "revoke",
                "Сначала подтвердите управление площадкой.",
            )
            if action == "rotate":
                secret("init")
            token = "am_test_" + secrets.token_urlsafe(32) if action == "rotate" else None
            c.execute(
                "UPDATE partners SET key_hash=? WHERE id=?",
                (digest(token) if token else None, d.id),
            )
            c.execute(
                "UPDATE sessions SET state='cancelled' WHERE site=? AND state IN ('issued','opened','delivered')",
                (d.id,),
            )
            notify(
                c, uid, "API-ключ площадки №" + str(d.id) + (" заменён." if token else " отозван.")
            )
            if token:
                return dict(key=token, webhook_secret=signing_key(local_site(c, uid, d.id)))
        elif action in ("start", "pause", "finish"):
            target = {"start": "active", "pause": "paused", "finish": "finished"}[action]
            a = one(c, "SELECT * FROM campaigns WHERE id=? AND owner=?", d.id, uid)
            require(
                a and a["state"] in ("paused", "active") and a["spent"] < a["budget"],
                "Запуск доступен после модерации.",
            )
            c.execute("UPDATE campaigns SET state=? WHERE id=?", (target, d.id))
        else:
            raise Error("Неизвестная операция.")
    return dict(ok=True)


def event(c, pid, kind, s=None):
    eid = secrets.token_hex(16)
    value = dict(id=eid, kind=kind, site=pid, mode="sandbox", created=now())
    if s:
        value.update(reference=s["reference"], session=s["id"], reward=s["reward"])
        if kind == "publisher.credited":
            value.update(earned=s["net"], unit="TEST")
    c.execute(
        """INSERT INTO webhooks(id,site,sid,kind,body,created,due) VALUES(?,?,?,?,?,?,?)""",
        (
            eid,
            pid,
            s["id"] if s else None,
            kind,
            json.dumps(value, ensure_ascii=False, separators=(",", ":")),
            now(),
            now(),
        ),
    )
    return dict(id=eid)


def request_ad(c, p, d, bot_name):
    require(d.consent, "Пользователь должен сам выбрать задание.")
    require(not stars.options(c)["paused"], "Раздача приостановлена.")
    allowed(c, d.telegram_id)
    require(d.telegram_id != p["owner"], "На своей площадке используйте /v1/test.")
    visitor = secret("tg:" + str(d.telegram_id))
    require(
        not one(c, "SELECT 1 FROM sessions WHERE site=? AND reference=?", p["id"], d.reference),
        "Идентификатор уже использован.",
    )
    require(
        not one(c, "SELECT 1 FROM sessions WHERE visitor=? AND created>?", visitor, now() - 60),
        "Слишком часто. Повторите через минуту.",
    )
    a = one(
        c,
        """SELECT a.* FROM campaigns a WHERE a.state='active' AND a.owner NOT IN (?,?)
       AND a.owner NOT IN (SELECT uid FROM blocked_users) AND a.owner NOT IN (SELECT uid FROM retired)
       AND a.category=? AND a.target IN ('all',?)
       AND EXISTS(SELECT 1 FROM categories WHERE name=a.category AND active=1)
       AND NOT EXISTS(SELECT 1 FROM sessions s WHERE s.campaign=a.id AND s.visitor=? AND s.created>?-a.cooldown*3600)
       AND a.spent+a.price*(1+(SELECT count(*) FROM sessions s WHERE s.campaign=a.id AND
         (s.state IN ('review','verified') OR (s.state IN ('issued','opened','delivered') AND s.expires>?))))<=a.budget
       ORDER BY coalesce((SELECT max(id) FROM sessions WHERE campaign=a.id),0),a.id LIMIT 1""",
        p["owner"],
        d.telegram_id,
        p["category"],
        p["kind"],
        visitor,
        now(),
        now(),
    )
    if not a:
        c.execute("UPDATE partners SET no_fill=no_fill+1 WHERE id=?", (p["id"],))
        return dict(ad=None, mode="sandbox")
    # Cap reservations from one publisher that have not reached Telegram.
    require(
        one(
            c,
            "SELECT count(*) FROM sessions WHERE site=? AND state IN ('issued','opened') AND expires>?",
            p["id"],
            now(),
        )[0]
        < 20,
        "Слишком много незавершённых запросов площадки.",
    )
    token = secrets.token_urlsafe(24)
    expires = now() + 600
    c.execute(
        """INSERT INTO sessions(token_hash,site,campaign,visitor,reference,created,expires)
               VALUES(?,?,?,?,?,?,?)""",
        (digest(token), p["id"], a["id"], visitor, d.reference, now(), expires),
    )
    return dict(
        mode="sandbox",
        ad=dict(
            title=a["title"],
            body=a["body"],
            reward=p["reward"],
            link=f"https://t.me/{bot_name}?start=ad_{token}",
            expires=expires,
        ),
    )


JOIN = """SELECT s.*,p.reward,p.risk,p.owner publisher,p.state partner_state,p.key_hash,
    a.owner advertiser,a.state campaign_state,a.title,a.body,a.url,a.question,a.choices,a.correct,
    a.price,a.fee_pct FROM sessions s JOIN partners p ON p.id=s.site JOIN campaigns a ON a.id=s.campaign """


def task(c, uid, token, state):
    sandbox()
    r = one(c, JOIN + " WHERE s.token_hash=?", digest(token))
    require(
        r
        and r["visitor"] == secret("tg:" + str(uid))
        and r["state"] == state
        and r["expires"] > now(),
        "Ссылка недоступна, истекла или уже использована.",
    )
    allowed(c, uid, r["publisher"], r["advertiser"])
    require(
        r["partner_state"] == "approved"
        and r["key_hash"]
        and r["campaign_state"] == "active"
        and not stars.options(c)["paused"],
        "Показ приостановлен.",
    )
    return r


async def show_task(m, uid, token):
    with connection(True) as c:
        s = task(c, uid, token, "issued")
        c.execute("UPDATE sessions SET opened=?,state='opened' WHERE id=?", (now(), s["id"]))
    buttons = [
        [InlineKeyboardButton(text=v, callback_data=f"quiz:{token}:{i}")]
        for i, v in enumerate(json.loads(s["choices"]))
    ]
    secrets.SystemRandom().shuffle(buttons)
    if s["url"]:
        buttons.append([InlineKeyboardButton(text="Подробнее ↗", url=s["url"])])
    await m.answer(
        f"Тестовая реклама · {s['title']}\n\n{s['body']}\n\n{s['question']}\n"
        f"За один верный ответ площадка предлагает «{s['reward']}». Участие добровольное. Ссылку открывать не нужно.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode=None,
    )
    with connection(True) as c:
        c.execute(
            "UPDATE sessions SET delivered=?,state='delivered' WHERE id=? AND state='opened'",
            (now(), s["id"]),
        )


def answer(uid, token, choice):
    with connection(True) as c:
        s = task(c, uid, token, "delivered")
        require(0 <= choice < len(json.loads(s["choices"])))
        correct = choice == s["correct"]
        rapid = now() - s["delivered"] < 3
        burst = (
            one(
                c,
                "SELECT count(*) FROM sessions WHERE site=? AND answered>?",
                s["site"],
                now() - 60,
            )[0]
            >= 15
        )
        risk = min(100, s["risk"] + 35 * int(rapid) + 20 * int(burst))
        c.execute("UPDATE partners SET risk=? WHERE id=?", (risk, s["site"]))
        reason = (
            "Ответ быстрее 3 секунд"
            if rapid
            else "Всплеск ответов"
            if burst
            else "Риск площадки"
            if risk >= 60
            else None
        )
        state = "verified" if correct else "wrong"
        c.execute(
            "UPDATE sessions SET state=?,answered=?,verified=?,reason=? WHERE id=?",
            (state, now(), now() if correct else None, reason, s["id"]),
        )
        if not correct:
            return "Ответ неверный. Награда и начисление отсутствуют."
        event(c, s["site"], "task.verified", s)
        return "Ответ подтверждён. Выдача награды ожидает подтверждения площадки."


def settle(c, s):
    require(
        s
        and s["rewarded"]
        and s["state"] in ("verified", "review")
        and s["partner_state"] == "approved"
    )
    allowed(c, s["publisher"], s["advertiser"])
    price = s["price"]
    fee = price * s["fee_pct"] // 100
    net = price - fee
    require(
        c.execute(
            "UPDATE campaigns SET spent=spent+? WHERE id=? AND spent+?<=budget",
            (price, s["campaign"], price),
        ).rowcount,
        "Недостаточно бюджета.",
    )
    c.execute("UPDATE campaigns SET state='finished' WHERE id=? AND spent=budget", (s["campaign"],))
    sid = s["id"]
    c.execute(
        "UPDATE sessions SET state='billed',net=?,fee=?,billed=? WHERE id=?", (net, fee, now(), sid)
    )
    for uid, kind, amount in (
        (s["advertiser"], "ad_spend", -price),
        (s["publisher"], "ad_earned", net),
        (0, "ad_fee", fee),
    ):
        stars.post(c, "session:" + str(sid), uid, kind, amount, "TEST")
    # Negative IDs are reserved for sandbox CPA; positive IDs always identify orders.
    c.execute(
        "INSERT INTO earnings(oid,uid,stars,unlock) VALUES(?,?,?,?)",
        (-sid, s["publisher"], net, now() + stars.options(c)["hold_days"] * 86400),
    )
    event(c, s["site"], "publisher.credited", {**dict(s), "net": net})


def ack(c, p, eid):
    e = one(c, "SELECT * FROM webhooks WHERE id=? AND site=?", eid, p["id"])
    require(e, "Событие недоступно.")
    if e["delivered"]:
        return dict(ok=True, duplicate=True)
    c.execute("UPDATE webhooks SET delivered=? WHERE id=?", (now(), eid))
    if e["kind"] == "task.verified":
        c.execute("UPDATE sessions SET rewarded=? WHERE id=?", (now(), e["sid"]))
        s = one(c, JOIN + " WHERE s.id=?", e["sid"])
        if (
            s["reason"]
            or s["risk"] >= 60
            or s["campaign_state"] == "rejected"
            or one(c, "SELECT 1 FROM blocked_users WHERE uid=?", s["advertiser"])
        ):
            c.execute(
                "UPDATE sessions SET state='review',reason=coalesce(reason,'Проверка участника') WHERE id=?",
                (s["id"],),
            )
            db.notify_admins(c, f"Начисление за сессию №{s['id']} на проверке.")
        else:
            settle(c, s)
    return dict(ok=True)


def sign(p, body):
    ts = str(now())
    sig = hmac.digest(signing_key(p).encode(), (ts + "." + body).encode(), "sha256").hex()
    return {"X-AdMarket-Time": ts, "X-AdMarket-Signature": sig}


def moderate(uid, action, d):
    require(uid in moderators(), "Нет доступа.")
    with connection(True) as c:
        allowed(c, uid)
        views = {
            "partners": "SELECT id,owner,handle,category,kind,reward,hook,state,risk FROM partners ORDER BY state='pending' DESC,id DESC",
            "campaigns": "SELECT * FROM campaigns ORDER BY state='pending' DESC,id DESC",
            "risk": "SELECT id,site,campaign,state,reason,answered FROM sessions WHERE state='review' ORDER BY answered",
            "categories": "SELECT rowid id,name,active FROM categories ORDER BY rowid",
            "referrals": "SELECT inviter id,count(*) invited FROM referrals GROUP BY inviter",
            "delivery": "SELECT id,site,sid,kind,attempts,created,delivered FROM webhooks ORDER BY created DESC",
        }
        if action in views:
            require(action not in ("referrals", "delivery") or uid in admins())
            return rows(c, views[action] + " LIMIT 20 OFFSET ?", d.offset)
        if action == "partner":
            p = one(c, "SELECT * FROM partners WHERE id=?", d.id)
            require(p and p["owner"] != uid, "Нужен другой модератор.")
            if d.flag:
                allowed(c, p["owner"])
                require(
                    p["state"] != "approved" and d.title == p["challenge"],
                    "Сверьте код в описании бота.",
                )
                require(
                    not one(
                        c, "SELECT 1 FROM partners WHERE handle=? AND state='approved'", p["handle"]
                    ),
                    "Уже подтверждено.",
                )
            c.execute(
                "UPDATE partners SET state=?, key_hash=NULL WHERE id=?",
                ("approved" if d.flag else "rejected", d.id),
            )
            notify(
                c,
                p["owner"],
                f"Площадка @{p['handle']} "
                + ("подтверждена. Создайте ключ." if d.flag else "приостановлена."),
            )
        elif action == "campaign":
            a = one(c, "SELECT * FROM campaigns WHERE id=?", d.id)
            require(
                a and a["owner"] != uid and a["state"] != "finished",
                "Нужен другой модератор или кампания завершена.",
            )
            c.execute(
                "UPDATE campaigns SET state=? WHERE id=?",
                ("paused" if d.flag else "rejected", d.id),
            )
            notify(
                c,
                a["owner"],
                f"Кампания №{d.id} " + ("одобрена. Доступен запуск." if d.flag else "отклонена."),
            )
        else:
            require(uid in admins(), "Нужен владелец сервиса.")
            if action == "adjudicate":
                sandbox()
                s = one(c, JOIN + " WHERE s.id=? AND s.state='review'", d.id)
                require(s and uid not in (s["advertiser"], s["publisher"]))
                if d.flag:
                    settle(c, s)
                else:
                    c.execute("UPDATE sessions SET state='denied' WHERE id=?", (d.id,))
            elif action == "clear-risk":
                require(
                    c.execute(
                        "UPDATE partners SET risk=0 WHERE id=? AND owner!=?", (d.id, uid)
                    ).rowcount
                )
            elif action == "category":
                require(2 <= len(d.category) <= 40)
                c.execute(
                    "INSERT INTO categories(name,active) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET active=excluded.active",
                    (d.category, d.flag),
                )
            elif action == "notify":
                require(d.body and one(c, "SELECT 1 FROM users WHERE telegram_id=?", d.id))
                notify(c, d.id, "AdMarket · " + d.body)
            else:
                raise Error("Неизвестная операция.")
        audit(
            c,
            uid,
            d.id,
            f"network/{action}/{int(d.flag)}/" + (d.category if action == "category" else ""),
        )
    return dict(ok=True)


def invite(uid, code=None):
    with connection(True) as c:
        allowed(c, uid)
        if not stars.options(c)["referrals"]:
            return dict(enabled=False)
        if code:
            r = one(c, "SELECT uid FROM invites WHERE code=? AND uid!=?", code, uid)
            if r:
                c.execute("INSERT OR IGNORE INTO referrals VALUES(?,?,?)", (uid, r[0], now()))
        c.execute("INSERT OR IGNORE INTO invites VALUES(?,?)", (uid, secrets.token_urlsafe(12)))
        return dict(
            enabled=True,
            code=one(c, "SELECT code FROM invites WHERE uid=?", uid)[0],
            count=one(c, "SELECT count(*) FROM referrals WHERE inviter=?", uid)[0],
        )
