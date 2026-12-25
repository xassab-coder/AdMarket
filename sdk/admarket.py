"""Server-side SDK, Python 3.11+. Only pass user-approved requests."""

import hmac
import json
import time
from urllib.parse import urlsplit

import httpx


def verify(secret, body: bytes, headers, clock=None):
    if not secret:
        raise ValueError("Нет секрета")
    h = {k.lower(): v for k, v in headers.items()}
    ts = h.get("x-admarket-time", "")
    if not ts.isdecimal() or abs((time.time() if clock is None else clock) - int(ts)) > 300:
        raise ValueError("Событие устарело")
    expected = hmac.digest(secret.encode(), ts.encode() + b"." + body, "sha256").hex()
    if not hmac.compare_digest(expected, h.get("x-admarket-signature", "")):
        raise ValueError("Неверная подпись")
    return json.loads(body)


class Client:
    def __init__(self, base, key, webhook_secret, *, transport=None):
        u = urlsplit(base)
        if (
            u.scheme != "https"
            or not u.hostname
            or u.username
            or u.query
            or u.fragment
            or u.path not in ("", "/")
        ):
            raise ValueError("Укажите HTTPS-адрес AdMarket")
        self.secret = webhook_secret
        self.http = httpx.AsyncClient(
            base_url=base.rstrip("/") + "/v1/",
            headers={"Authorization": "Bearer " + key},
            timeout=10,
            follow_redirects=False,
            transport=transport,
        )

    async def close(self):
        await self.http.aclose()

    async def request(self, method, path, **options):
        r = await self.http.request(method, path, **options)
        r.raise_for_status()
        return r

    async def ad(self, telegram_id, reference, *, consent):
        return (
            await self.request(
                "POST",
                "ads",
                json=dict(telegram_id=telegram_id, reference=reference, consent=consent),
            )
        ).json()["ad"]

    async def test(self):
        return (await self.request("POST", "test")).json()

    async def stats(self):
        return (await self.request("GET", "stats")).json()

    async def next_event(self):
        r = await self.request("GET", "events")
        if r.status_code != 204:
            return verify(self.secret, r.content, r.headers)

    async def ack(self, event_id):
        if len(event_id) != 32 or not all(c in "0123456789abcdef" for c in event_id):
            raise ValueError("Неверный ID")
        return (await self.request("POST", f"events/{event_id}/ack")).json()
