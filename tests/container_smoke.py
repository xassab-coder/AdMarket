"""Run only on a local Docker Engine. No Telegram credentials, host mounts or egress."""

import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

IMAGE = sys.argv[1] if len(sys.argv) > 1 else "admarket:2.1-cloud"
NAME = "admarket-ci-" + secrets.token_hex(7)
VOLUME = NAME + "-state"

# Only the disposable container gets this file, after the build. Its normal ENTRYPOINT
# and CMD run with no network. Do not introduce a mock or dev-auth switch in app/.
TELEGRAM = """
import asyncio, os, secrets
from types import SimpleNamespace
from pathlib import Path
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.types import User
os.environ['BOT_TOKEN'] = '123456:' + secrets.token_urlsafe(27)

async def offline(self, bot, method, **kwargs):
    name = method.__api_method__
    if name == 'getMe':
        return User(id=bot.id, first_name='CI', username='ci_market_bot', is_bot=True)
    if name == 'getWebhookInfo':
        return SimpleNamespace(url='')
    if name == 'setChatMenuButton':
        return True
    if name == 'getUpdates':
        await asyncio.sleep(.2)
        return []
    if name == 'sendMessage' and int(method.chat_id) > 0:
        return True
    Path('/tmp/unexpected-api').touch()
    raise AssertionError(name)

AiohttpSession.make_request = offline
"""

PROBE = """
import os, json, time, urllib.request, urllib.error
from pathlib import Path
assert Path('/proc/1/status').read_text().split('Uid:')[1].split()[0] == '10001'
assert not any(Path(p).exists() for p in ('.env', 'data', 'tests','web/src', '/run/secrets/build_ca'))
url = 'http://127.0.0.1:39183'
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for _ in range(150):
    try:
        with opener.open(url+'/health',timeout=2) as r:
            assert r.status==200 and json.load(r)=={'status':'ok'}
        break
    except OSError:
        time.sleep(.2)
else:
    raise RuntimeError('No healthy response')
assert '00000000:%04X' % 39183 in Path('/proc/net/tcp').read_text()
assert b'<html' in opener.open(url + '/').read()
try:
    opener.open(url+'/api/me')
    raise AssertionError('No auth')
except urllib.error.HTTPError as e:
    assert e.code == 403
assert not Path('/tmp/unexpected-api').exists()
print('HTTP OK, PORT=39183, UID=10001, Mini App + authorization OK')
"""

SEED = """
from app import database as db, network
assert db.DB.as_posix() == '/data/admarket.db'
network.secret('ci')
with db.connection(True) as c:
    c.execute("INSERT INTO outbox(uid,body,due) VALUES(123,'future',?)", (db.now()+86400,))
    c.execute("INSERT INTO bookings VALUES(42,-10012345678,?,?)", (db.now()+900,db.now()+4500))
    c.execute("INSERT INTO payments VALUES('ci',42,123,100,'XTR','held',?)",(db.now(),))
    c.execute("INSERT INTO entries(ref,uid,kind,amount,unit,ts) VALUES('ci',123,'received',100,'XTR',?)",(db.now(),))
    c.execute('''INSERT INTO orders(id,buyer_id,seller_id,channel_id,price,material,status,attempt,
                 scheduled,stage,mode) VALUES(42,123,456,-10012345678,100,'test','sending',?,?,
                 'SCHEDULED','sandbox')''',(db.now(),db.now()))
print('Seeded committed schedule, queued notification, charge and interrupted publication')
"""

RECOVER = """
from app import database as db, stars
from pathlib import Path
import time
stars.receive(123,'ci',100,'XTR','ci')
assert len(db.read("SELECT * FROM payments"))==1
assert len(db.read("SELECT * FROM entries"))==1
assert len(db.read("SELECT * FROM bookings WHERE oid=42"))==1
assert len(db.read("SELECT * FROM outbox WHERE body='future'"))==1
assert tuple(db.read("SELECT status,stage FROM orders WHERE id=42")[0])==('review','DISPUTED')
assert len(db.read("SELECT * FROM order_events WHERE oid=42 AND stage='DISPUTED'"))==1
assert db.read("PRAGMA quick_check")[0][0]=='ok'
assert list(Path('/data/backups').glob('auto-*.db'))
assert Path('/data/network.key').stat().st_mode & 0o777==0o600
time.sleep(2.2)
assert not Path('/tmp/unexpected-api').exists()
print('Queue, schedule, charge deduplication and recovery without publication OK')
"""


def docker(*args, expect=0):
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in (
            "DOCKER_HOST",
            "DOCKER_CONTEXT",
            "DOCKER_TLS",
            "DOCKER_TLS_VERIFY",
            "DOCKER_CERT_PATH",
        )
    }
    proc = subprocess.run(
        ["docker", "--host=unix:///var/run/docker.sock", *args],
        capture_output=True,
        env=env,
        text=True,
        timeout=100,
        check=False,
    )
    if expect is not None and proc.returncode != expect:
        raise RuntimeError(
            f"Docker {args[0]} returned {proc.returncode}. {proc.stderr} {proc.stdout}"
        )
    return proc


def execute(code):
    result = docker("exec", "--user", "10001:10001", NAME, "python", "-E", "-c", code)
    if result.stdout:
        print(result.stdout.strip(), flush=True)


def start(reuse):
    docker(
        "create",
        "--name",
        NAME,
        "--network",
        "none",
        "--mount",
        f"source={VOLUME},target=/data",
        "-e",
        "PYTHONPATH=/opt",
        "-e",
        "PORT=39183",
        "-e",
        "RAILWAY_PUBLIC_DOMAIN=example.org",
        "-e",
        "ADMIN_IDS=123",
        "-e",
        "RAILWAY_VOLUME_MOUNT_PATH=/data",
        "-e",
        "TEST_CHANNEL_ID=-10012345678",
        "-e",
        "ALLOW_TEST_POSTS=yes",
        "-e",
        "REQUIRE_EXISTING_DB=" + ("yes" if reuse else "no"),
        IMAGE,
    )
    with tempfile.TemporaryDirectory() as tmp:
        fixture = Path(tmp) / "sitecustomize.py"
        fixture.write_text(TELEGRAM)
        fixture.chmod(0o644)
        docker("cp", str(fixture), NAME + ":/opt/sitecustomize.py")
    docker("start", NAME)
    execute(PROBE)


def stop(hard=False):
    if hard:
        docker("kill", NAME)
    else:
        docker("stop", "--timeout", "30", NAME)
    status = docker("inspect", "-f", "{{.State.ExitCode}}", NAME).stdout.strip()
    assert status == ("137" if hard else "0"), status
    logs = docker("logs", NAME)
    assert "ERROR" not in logs.stderr and "Traceback" not in logs.stderr, logs.stderr
    docker("rm", NAME)
    print("SIGKILL simulated" if hard else "SIGTERM exit 0", flush=True)


def main():
    result = docker("run", "--rm", "--network", "none", IMAGE, expect=1)
    assert "/data" in result.stderr
    docker("volume", "create", VOLUME)
    try:
        start(False)
        result = docker(
            "exec",
            "--user",
            "10001:10001",
            "--env",
            "DATA_DIR=/data/other",
            NAME,
            "python",
            "-m",
            "app.bot",
            expect=1,
        )
        assert "уже запущен" in result.stderr, result.stderr
        print("Missing mount and concurrent bot rejected", flush=True)
        docker(
            "exec",
            "--user",
            "10001:10001",
            NAME,
            "node",
            "-e",
            "require('./signer/node_modules/@ton/core')",
            expect=0,
        )
        execute(SEED)
        fingerprint = "sha256sum /data/network.key"
        key = docker("exec", NAME, *fingerprint.split()).stdout
        stop(hard=True)
        for _ in range(2):
            start(True)
            execute(RECOVER)
            assert docker("exec", NAME, *fingerprint.split()).stdout == key
            stop()
        docker(
            "run",
            "--rm",
            "--network",
            "none",
            "--mount",
            f"source={VOLUME},target=/data",
            IMAGE,
            "python",
            "-m",
            "app.transfer",
            "/data/offline",
        )
        docker(
            "run",
            "--rm",
            "--network",
            "none",
            "--mount",
            f"source={VOLUME},target=/data",
            "-e",
            "DATA_DIR=/data/offline",
            IMAGE,
            "python",
            "-c",
            "from app import database as db; assert db.healthy(); assert len(db.read('SELECT 1 FROM payments'))==1; assert (db.DB.parent/'network.key').is_file()",
        )
        print("Offline export reopened in /data/offline", flush=True)
    except Exception:
        log = docker("logs", NAME, expect=None)
        print(log.stdout, log.stderr)
        raise
    finally:
        docker("rm", "-f", NAME, expect=None)
        docker("volume", "rm", VOLUME)


if __name__ == "__main__":
    main()
