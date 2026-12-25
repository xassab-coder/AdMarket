"""HTTPS push is optional. The same durable events can be pulled behind NAT."""

import ipaddress
import socket

import aiohttp

from .config import Error, require
from .database import connection, now, one, read
from .network import ack, hook_host, sign
from .stars import mode


class PublicResolver(aiohttp.ThreadedResolver):
    async def resolve(self, host, port=0, family=socket.AF_INET):
        records = await super().resolve(host, port, family)
        for record in records:
            ip = ipaddress.ip_address(record["host"])
            require(ip.is_global and not ip.is_multicast and not ip.is_reserved)
        return records


async def push(p, body):
    host = hook_host(p["hook"])
    # Literal IPs skip aiohttp's resolver. Permit DNS names only.
    require(host.split(".")[-1].isalpha() and "." in host)
    connector = aiohttp.TCPConnector(resolver=PublicResolver(), family=socket.AF_INET)
    async with aiohttp.ClientSession(
        connector=connector,
        timeout=aiohttp.ClientTimeout(total=6),
        auto_decompress=False,
        trust_env=False,
    ) as client:
        headers = {**sign(p, body), "Content-Type": "application/json"}
        async with client.post(
            p["hook"], data=body.encode(), headers=headers, allow_redirects=False
        ) as r:
            return 200 <= r.status < 300


async def tick():
    if mode() != "sandbox":
        return
    for e in read(
        """SELECT w.id event_id,w.body,w.attempts,p.* FROM webhooks w JOIN partners p ON w.site=p.id
        WHERE w.delivered IS NULL AND w.due<=? AND w.attempts<16 AND p.state='approved'
          AND p.key_hash IS NOT NULL AND p.hook!='' AND p.owner NOT IN (SELECT uid FROM blocked_users)
        ORDER BY w.due LIMIT 8""",
        now(),
    ):
        with connection(True) as c:
            if not c.execute(
                """UPDATE webhooks SET attempts=attempts+1,due=? WHERE id=?
                AND delivered IS NULL AND due<=?""",
                (now() + min(3600, 10 * 2 ** e["attempts"]), e["event_id"], now()),
            ).rowcount:
                continue
        try:
            if await push(e, e["body"]):
                with connection(True) as c:
                    p = one(
                        c,
                        "SELECT * FROM partners WHERE key_hash=? AND state='approved'",
                        e["key_hash"],
                    )
                    if p and not one(c, "SELECT 1 FROM blocked_users WHERE uid=?", p["owner"]):
                        ack(c, p, e["event_id"])
        except (aiohttp.ClientError, TimeoutError, Error, OSError):
            continue
