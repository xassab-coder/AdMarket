"""One dedicated V4R2 wallet, one in-flight external message at a time."""

import asyncio
import json
import os
import re
import secrets
from urllib.parse import urlsplit

import aiohttp

from .config import ROOT, admins, require
from .database import allowed, audit, connection, notify, notify_admins, now, one, read
from .stars import check_mode, mode, options, post

ADDRESS = r"0:[0-9a-f]{64}"


async def api(path, body=None):
    check_mode()
    require(body is None or mode() == "telegram-test")
    domain = "testnet.tonapi.io"
    headers = {}
    if os.getenv("TON_API_KEY"):
        headers["Authorization"] = "Bearer " + os.environ["TON_API_KEY"]
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=10), headers=headers
    ) as client:
        async with client.request(
            "POST" if body else "GET",
            "https://" + domain + "/v2/" + path,
            json=body,
            allow_redirects=False,
        ) as response:
            require(response.status == 200, "TON API временно недоступен.")
            if body is None:
                return await response.json()


async def wallet_tool(**data):
    env = {"PATH": os.environ["PATH"]}
    if data["action"] == "sign":
        require(mode() == "telegram-test" and os.getenv("ENABLE_TON_SEND") == "yes")
        env["TON_KEY_FILE"] = os.environ["TON_KEY_FILE"]
    proc = await asyncio.create_subprocess_exec(
        "node",
        str(ROOT / "signer/wallet.mjs"),
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(json.dumps(data).encode()), 15)
    except (TimeoutError, asyncio.CancelledError):
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        raise
    require(proc.returncode == 0, "Проверка TON не пройдена.")
    return json.loads(out)


def challenge(uid):
    nonce = secrets.token_hex(32)
    with connection(True) as db:
        db.execute("INSERT OR REPLACE INTO challenges VALUES(?,?,?)", (uid, nonce, now()))
    return nonce


async def connect(uid, address, network, proof):
    check_mode()
    require(network == "-3", "Проверьте сеть кошелька.")
    require(re.fullmatch(ADDRESS, address))
    host = urlsplit(os.environ["MINI_APP_URL"]).hostname
    require(
        proof["domain"] == {"value": host, "lengthBytes": len(host.encode())}
        and now() - 300 <= proof["timestamp"] <= now() + 15
    )
    token = proof["payload"]
    require(
        read("SELECT 1 FROM challenges WHERE uid=? AND token=? AND ts>=?", uid, token, now() - 300)
    )
    account = await api("accounts/" + address)
    require(
        account["status"] == "active"
        and account.get("is_wallet")
        and address != os.getenv("TON_SOURCE")
        and not account.get("memo_required"),
        "Выберите активный личный кошелёк TON.",
    )
    key = (await api("accounts/" + address + "/publickey"))["public_key"]
    require(
        re.fullmatch("[0-9a-fA-F]{64}", key)
        and await wallet_tool(action="verify", key=key, address=address, proof=proof),
        "Подпись не подтверждена.",
    )
    with connection(True) as db:
        allowed(db, uid)
        require(
            db.execute(
                "DELETE FROM challenges WHERE uid=? AND token=? AND ts>=?",
                (uid, token, now() - 300),
            ).rowcount
        )
        old = one(db, "SELECT * FROM wallets WHERE uid=?", uid)
        if old and old["address"] == address:
            return
        require(
            not one(db, "SELECT 1 FROM withdrawals WHERE uid=? AND state!='done'", uid),
            "Есть выплата в обработке.",
        )
        db.execute(
            "INSERT OR REPLACE INTO wallets VALUES(?,?,?)",
            (uid, address, now() + (options(db)["change_delay"] if old else 0)),
        )
        notify(
            db,
            uid,
            "Подтверждён TON-кошелёк " + address + ". Если это были не вы, обратитесь в поддержку.",
        )


def converted(stars, rate, rate_per, rounding):
    value, remainder = divmod(stars * rate, rate_per)
    if remainder and (rounding == 2 or (rounding == 1 and 2 * remainder >= rate_per)):
        value += 1
    return value


def convert(uid, reference, expected, rate, rate_per=1, rounding=0, expense_nano=0):
    require(type(expense_nano) is int and 0 <= expense_nano <= 10**15, "Проверьте расходы.")
    check_mode()
    require(uid in admins() and 3 <= len(reference) <= 120)
    with connection(True) as db:
        allowed(db, uid)
        cfg = options(db)
        require(
            rate == cfg["rate"]
            and rate > 0
            and expected > 0
            and rate_per == cfg["rate_per"]
            and rounding == cfg["rounding"],
            "Задайте курс или обновите страницу.",
        )
        summary = totals(db)
        require(
            not summary["gap"]
            and not summary["network_gap"]
            and not summary["nano_gap"]
            and not one(db, "SELECT 1 FROM unmatched_refunds"),
            "Перед конвертацией требуется сверка.",
        )
        require(
            not one(db, "SELECT 1 FROM conversions WHERE reference=?", reference),
            "Партия уже учтена.",
        )
        if mode() == "telegram-test":
            require(
                0 < cfg["fragment_min"] <= expected <= summary["recommended"],
                "Сверьте доступный баланс и лимит Fragment.",
            )
        rows = db.execute(
            """SELECT e.oid,e.stars,e.uid FROM payable e
            WHERE e.batch IS NULL AND e.unlock<=? ORDER BY e.oid""",
            (now(),),
        ).fetchall()
        total = 0
        selected = []
        for r in rows:
            if total + r["stars"] > expected:
                break
            total += r["stars"]
            selected.append(r)
        require(total == expected, "Сумма изменилась. Обновите страницу.")
        batch = db.execute(
            "INSERT INTO conversions(stars,rate,rate_per,rounding,ts,actor,reference,expense_nano) VALUES(?,?,?,?,?,?,?,?)",
            (total, rate, rate_per, rounding, now(), uid, reference, expense_nano),
        ).lastrowid
        if expense_nano:
            post(db, "batch:" + str(batch), 0, "conversion_cost", -expense_nano, "nano")
        for r in selected:
            amount = converted(r["stars"], rate, rate_per, rounding)
            db.execute("UPDATE earnings SET batch=?,nano=? WHERE oid=?", (batch, amount, r["oid"]))
            ref = "order:" + str(r["oid"])
            post(db, ref, r["uid"], "converted", -r["stars"], "XTR" if r["oid"] > 0 else "TEST")
            post(db, ref, r["uid"], "credit", amount, "nano")
            notify(
                db,
                r["uid"],
                ("Заказ №" + str(r["oid"]) if r["oid"] > 0 else "Тест сети №" + str(-r["oid"]))
                + f" · {r['stars']} ⭐ конвертировано в {amount} нанотонов.",
                r["oid"] if r["oid"] > 0 else None,
            )
        if cfg["available_xtr"]:
            # Force a fresh owner reading before another withdrawal.
            db.execute("INSERT OR REPLACE INTO settings VALUES('available_xtr',0)")
            audit(db, uid, 0, "setting:available_xtr")
        audit(db, uid, batch, "conversion")


def balances(db, uid):
    data = one(
        db,
        """SELECT COALESCE(sum(e.stars),0) earned,
        COALESCE(sum(CASE WHEN batch IS NULL THEN e.stars END),0) waiting,
        COALESCE(sum(CASE WHEN batch IS NOT NULL AND withdrawal IS NULL THEN e.nano END),0) available,
        min(CASE WHEN batch IS NULL THEN unlock END) unlock
        FROM payable e
        WHERE e.uid=?""",
        uid,
    )
    result = dict(data)
    result["portion"], _, ids = portion(db, uid, options(db)["maximum"])
    result["first"] = ids[0] if ids else None
    return result


def portion(db, uid, maximum):
    # A payout takes whole, oldest unspent earnings up to the per-transfer limit.
    gross, stars, ids = 0, 0, []
    for e in db.execute(
        """SELECT e.oid,e.stars,e.nano FROM payable e JOIN conversions c ON c.id=e.batch WHERE e.uid=? AND e.withdrawal IS NULL
        ORDER BY e.oid""",
        (uid,),
    ):
        amount = e["nano"]
        if gross + amount > maximum:
            break
        gross += amount
        stars += e["stars"]
        ids.append(e["oid"])
    return gross, stars, ids


def request(uid, expected, first=None, fee_quote=None):
    check_mode()
    with connection(True) as db:
        allowed(db, uid)
        cfg = options(db)
        wallet = one(db, "SELECT * FROM wallets WHERE uid=?", uid)
        require(
            wallet and wallet["valid_after"] <= now(),
            "Подтвердите кошелёк или дождитесь истечения срока защиты.",
        )
        balance, stars, ids = portion(db, uid, cfg["maximum"])
        fee = cfg["seller_fee"]
        require(
            ids
            and (first is None or first == ids[0])
            and (fee_quote is None or fee_quote == fee)
            and balance == expected
            and balance > fee
            and 0 < cfg["minimum"] <= balance <= cfg["maximum"],
            "Проверьте доступную сумму и лимиты.",
        )
        wid = db.execute(
            """INSERT INTO withdrawals(uid,address,stars,nano,fee,state,ts,tag)
          VALUES(?,?,?,?,?,'queued',?,?)""",
            (
                uid,
                wallet["address"],
                stars,
                balance - fee,
                fee,
                now(),
                "AD-" + secrets.token_hex(16),
            ),
        ).lastrowid
        db.executemany(
            "UPDATE earnings SET withdrawal=? WHERE oid=? AND withdrawal IS NULL",
            ((wid, oid) for oid in ids),
        )
        post(db, "pay:" + str(wid), uid, "reserved", -balance, "nano")
        notify(db, uid, f"Выплата №{wid} поставлена в очередь.")
        return wid


def totals(db):
    cfg = options(db)
    sums = {r[0]: r[1] for r in db.execute("SELECT kind,sum(amount) FROM entries GROUP BY kind")}
    held = one(db, "SELECT coalesce(sum(amount),0) FROM payments WHERE state='held'")[0]
    waiting, ready, due = one(
        db,
        """SELECT COALESCE(sum(CASE WHEN e.batch IS NULL THEN e.stars END),0),
        COALESCE(sum(CASE WHEN e.batch IS NULL AND unlock<=? THEN e.stars END),0),
        COALESCE(sum(CASE WHEN w.state IS NULL OR w.state!='done' THEN e.nano END),0)
        FROM earnings e LEFT JOIN withdrawals w ON e.withdrawal=w.id""",
        now(),
    )
    income = sums.get("received", 0) + sums.get("refund", 0)
    fee = sums.get("commission", 0)
    ceiling = min(ready, max(0, cfg["available_xtr"] - fee - held))
    recommended = 0
    for row in db.execute(
        "SELECT stars FROM earnings WHERE batch IS NULL AND unlock<=? ORDER BY oid", (now(),)
    ):
        if recommended + row[0] > ceiling:
            break
        recommended += row[0]
    return dict(
        received=sums.get("received", 0),
        test_network=sums.get("ad_spend", 0) * -1,
        test_commission=sums.get("ad_fee", 0),
        net_cost_nano=-sums.get("network", 0) - sums.get("withheld", 0),
        conversion_cost=-sums.get("conversion_cost", 0),
        result_nano=sums.get("network", 0)
        + sums.get("withheld", 0)
        + sums.get("conversion_cost", 0),
        network_gap=sum(sums.get(k, 0) for k in ("ad_spend", "ad_earned", "ad_fee")),
        expected_balance=income
        + one(
            db, "SELECT coalesce(sum(amount),0) FROM entries WHERE kind='converted' AND unit='XTR'"
        )[0],
        held=held,
        commission=fee,
        waiting=waiting,
        ready=ready,
        due=due,
        gap=income - held - sums.get("seller", 0) - fee,
        recommended=recommended if 0 < cfg["fragment_min"] <= recommended else 0,
        nano_gap=sums.get("credit", 0)
        + sums.get("reserved", 0)
        - one(
            db,
            "SELECT coalesce(sum(e.nano),0) FROM earnings e JOIN conversions c ON e.batch=c.id WHERE e.withdrawal IS NULL",
        )[0],
    )


def permitted(db, w, balance):
    cfg = options(db)
    summary = totals(db)
    if (
        cfg["payout_stop"]
        or summary["gap"]
        or summary["network_gap"]
        or summary["nano_gap"]
        or one(db, "SELECT 1 FROM unmatched_refunds")
    ):
        return False
    if not (0 < cfg["minimum"] <= w["nano"] + w["fee"] <= cfg["maximum"]):
        return False
    if not one(
        db,
        "SELECT 1 FROM wallets WHERE uid=? AND address=? AND valid_after<=?",
        w["uid"],
        w["address"],
        now(),
    ):
        return False
    if one(db, "SELECT 1 FROM blocked_users WHERE uid=?", w["uid"]):
        return False
    spent = one(
        db, "SELECT COALESCE(-sum(amount),0) FROM entries WHERE kind='sent' AND ts>?", now() - 86400
    )[0]
    return (
        balance >= w["nano"] + cfg["reserve_nano"]
        and 0 < w["nano"] <= cfg["maximum"]
        and spent + w["nano"] <= cfg["daily"]
        and cfg["reserve_nano"] > 0
    )


def confirm(db, w, tx, fee):
    require(
        db.execute(
            "UPDATE withdrawals SET state='done',tx=?,network_fee=? WHERE id=? AND state='sent'",
            (tx, fee, w["id"]),
        ).rowcount
    )
    ref = "pay:" + str(w["id"])
    post(db, ref, w["uid"], "sent", -w["nano"], "nano")
    post(db, ref, 0, "network", -fee, "nano")
    if w["fee"]:
        post(db, ref, 0, "withheld", w["fee"], "nano")
    notify(db, w["uid"], f"Выплата №{w['id']} подтверждена · {tx}")


async def receipt(w):
    history = await api("blockchain/accounts/" + w["source"] + "/transactions?limit=100")
    for tx in history["transactions"]:
        if (
            not tx["success"]
            or tx["aborted"]
            or tx["account"]["address"] != w["source"]
            or tx["utime"] < w["ts"] - 30
        ):
            continue
        for msg in tx["out_msgs"]:
            if (
                (msg.get("decoded_body") or {}).get("text") == w["tag"]
                and msg["value"] == w["nano"]
                and msg["destination"]["address"] == w["address"]
                and not msg["bounced"]
            ):
                trace = await api("traces/" + tx["hash"])
                if trace.get("emulated") or trace["transaction"]["hash"] != tx["hash"]:
                    continue
                for child in trace.get("children", []):
                    dest = child["transaction"]
                    if (
                        not child.get("emulated")
                        and dest["success"]
                        and not dest["aborted"]
                        and dest["in_msg"]["hash"] == msg["hash"]
                        and dest["account"]["address"] == w["address"]
                    ):
                        return tx["hash"], tx["total_fees"] + msg.get("fwd_fee", 0)


async def tick():
    if mode() not in ("sandbox", "telegram-test"):
        return
    source = os.getenv("TON_SOURCE", "")
    sandbox = mode() == "sandbox"
    if not sandbox and (not re.fullmatch(ADDRESS, source) or os.getenv("ENABLE_TON_SEND") != "yes"):
        return
    pending = read("SELECT * FROM withdrawals WHERE state='sent' LIMIT 1")
    if pending:
        require(not sandbox, "Требуется проверка перевода перед сменой режима.")
        w = pending[0]
        result = await receipt(w)
        if result:
            with connection(True) as db:
                confirm(db, w, *result)
        return
    with connection() as db:
        w = one(db, "SELECT * FROM withdrawals WHERE state='queued' ORDER BY id LIMIT 1")
        if not w or options(db)["payout_stop"]:
            return
    if not sandbox:
        require(w["address"] != source, "Получатель совпадает с расчётным кошельком.")
        account = await api("accounts/" + w["address"])
        require(
            account["status"] == "active"
            and account.get("is_wallet")
            and not account.get("memo_required"),
            "Проверьте кошелёк получателя.",
        )
        funds = (await api("accounts/" + source))["balance"]
        with connection() as db:
            if not permitted(db, w, funds):
                return
        seq = (await api("wallet/" + source + "/seqno"))["seqno"]
        signed = await wallet_tool(
            action="sign",
            source=source,
            address=w["address"],
            nano=str(w["nano"]),
            tag=w["tag"],
            seqno=seq,
        )
    with connection(True) as db:
        if not one(db, "SELECT 1 FROM withdrawals WHERE id=? AND state='queued'", w["id"]):
            return
        if sandbox:
            funds = options(db)["sim_balance"]
        if not permitted(db, w, funds) or one(db, "SELECT 1 FROM withdrawals WHERE state='sent'"):
            return
        require(
            db.execute(
                "UPDATE withdrawals SET state='sent',source=? WHERE id=? AND state='queued'",
                (source, w["id"]),
            ).rowcount
        )
        if sandbox:
            db.execute(
                "INSERT OR REPLACE INTO settings VALUES('sim_balance',?)", (funds - w["nano"],)
            )
            confirm(db, w, "SIM-" + w["tag"], 0)
            return
    # Persist before broadcast. A timeout is ambiguous. Only check the receipt thereafter.
    try:
        await api("blockchain/message", {"boc": signed})
    except Exception:
        with connection(True) as db:
            notify_admins(db, f"Проверьте отправку выплаты №{w['id']}. Повтор отключён.")
        raise
