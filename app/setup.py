"""Локальная настройка. Никаких запросов к Telegram."""

import argparse
import fcntl
import getpass
import os
import re
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from dotenv import dotenv_values

from . import database
from .config import ROOT, Error, require


def import_database(source):
    source = source.resolve()
    target = database.DB
    require(source.is_file(), "Не удалось найти старую базу data/admarket.db.")
    require(not target.exists(), "В папке назначения уже есть база. Перезапись запрещена.")
    target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src:
        require(
            src.execute("PRAGMA quick_check").fetchone()[0] == "ok",
            "Исходная база не прошла проверку.",
        )
        require(
            src.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'"
            ).fetchone(),
            "В базе нет таблицы пользователей.",
        )
        with tempfile.TemporaryDirectory(dir=target.parent) as temp:
            path = Path(temp) / "copy.db"
            with closing(sqlite3.connect(path)) as dest:
                src.backup(dest)
                require(
                    dest.execute("PRAGMA quick_check").fetchone()[0] == "ok",
                    "Копия не прошла проверку.",
                )
            path.chmod(0o600)
            # Use the same lock as the bot so it cannot create or open the
            # destination between the existence check and the atomic rename.
            with (target.parent / "bot.lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise Error("Остановите бот в папке назначения перед переносом.") from None
                require(
                    not os.path.lexists(target),
                    "В папке назначения уже есть база. Перезапись запрещена.",
                )
                path.replace(target)


def configure(source, force=False):
    target = ROOT / ".env"
    if target.is_file() and not force:
        target.chmod(0o600)
        print("Используется существующий .env. Для изменения выполните bash run.sh --setup")
        return
    if source.resolve() != ROOT.resolve() and (source / ".env").is_file():
        with target.open("xb") as f:
            f.write((source / ".env").read_bytes())
        target.chmod(0o600)
        print(
            "Настройки скопированы без изменений. Для новых параметров используйте data/runtime.env."
        )
        return
    old = dotenv_values(source / ".env", interpolate=False) if (source / ".env").is_file() else {}
    token = old.get("BOT_TOKEN", "")
    ids = old.get("ADMIN_IDS", "")
    channel = old.get("TEST_CHANNEL_ID", "") if old.get("TEST_FAST_REVIEW") == "1" else ""
    if not sys.stdin.isatty():
        require(
            os.getenv("BOT_TOKEN") and os.getenv("ADMIN_IDS"),
            "Запустите настройку в терминале или задайте BOT_TOKEN и ADMIN_IDS в окружении.",
        )
        return
    while True:
        prompt = "Токен от BotFather" + (" (Enter — сохранить)" if token else "") + " > "
        token = getpass.getpass(prompt) or token
        if token and re.fullmatch(r"[1-9]\d{4,15}:[A-Za-z0-9_-]{20,100}", token):
            break
        print("Проверьте формат токена.")
    while True:
        ids = (
            input(
                "Числовой ID администратора, несколько через запятую"
                + (f" [{ids}]" if ids else "")
                + " > "
            ).strip()
            or ids
        )
        if ids and re.fullmatch(r"\s*[1-9]\d{0,15}(?:\s*,\s*[1-9]\d{0,15})*\s*", ids):
            break
        print("Нужен числовой ID, без @.")
    print("По умолчанию публикации запрещены. Используйте отдельного тестового бота и канал.")
    while True:
        value = (
            input(
                "ID канала для 1/5 в минутах. Enter — "
                + (f"оставить {channel}, 0 — выключить" if channel else "без ускорения")
                + " > "
            ).strip()
            or channel
        )
        if value in ("0", "", None):
            channel = ""
            break
        if re.fullmatch("-100[0-9]{5,13}", value):
            channel = value
            break
        print("Нужен числовой ID вида -100… из карточки вашей площадки.")
    url = old.get("MINI_APP_URL") or ""
    while True:
        url = (
            input(
                "HTTPS-адрес Mini App без пути"
                + (f" [{url}]" if url else " (Enter — только классический бот)")
                + " > "
            ).strip()
            or url
        ).rstrip("/")
        if not url or re.fullmatch(r"https://[A-Za-z0-9.-]+", url):
            break
        print("Пример https://ads.example.org")
    mode = old.get("PAYMENT_MODE") or "sandbox"
    if url and mode != "live":
        while True:
            choice = (
                input(
                    "Платежи sandbox (локальная имитация) или telegram-test (тестовый сервер Telegram) ["
                    + mode
                    + "] > "
                ).strip()
                or mode
            )
            if choice in ("sandbox", "telegram-test"):
                mode = choice
                break
    if mode == "live":
        print("Рабочая конфигурация заблокирована. Нужна отдельная тестовая база.")
    with tempfile.NamedTemporaryFile(mode="w", dir=ROOT, delete=False, encoding="utf-8") as f:
        f.write(
            f"BOT_TOKEN={token}\nADMIN_IDS={ids}\nTEST_FAST_REVIEW={int(bool(channel))}\nTEST_CHANNEL_ID={channel}\n"
        )
        f.write(f"MINI_APP_URL={url}\nPAYMENT_MODE={mode}\n")
        for key, default in dict(
            PORT="8765",
            ENABLE_LIVE_STARS="no",
            ENABLE_TON_SEND="no",
            TON_SOURCE="",
            TON_KEY_FILE="",
            TON_API_KEY="",
        ).items():
            value = old.get(key) or default
            require(
                not any(ch in value for ch in ("\n", "\r", "'")), "Некорректное значение в .env."
            )
            f.write(f"{key}='{value}'\n")
        f.flush()
        os.fsync(f.fileno())
    if target.exists():
        target = ROOT / ".env.new"
        require(not target.exists(), "Уже существует .env.new.")
        print("Исходный .env сохранён. Новые настройки записаны в .env.new.")
    Path(f.name).replace(target)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="Настройка AdMarket")
    parser.add_argument("--from", type=Path, dest="old", help="папка предыдущей версии")
    parser.add_argument("--setup", action="store_true", help="изменить настройки")
    args = parser.parse_args()
    if args.old:
        require(
            not database.DB.exists(), "База уже существует. Используйте новую папку для переноса."
        )
        require(
            (args.old / "data/admarket.db").is_file(), "Не найдена data/admarket.db в старой папке."
        )
    if args.old:
        with (args.old / "data/bot.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Error("Остановите прежний бот перед обновлением.") from None
            configure(args.old, args.setup)
            import_database(args.old / "data/admarket.db")
            for filename in ("runtime.env", "network.key"):
                src = args.old / "data" / filename
                if src.is_file():
                    dst = database.DB.parent / filename
                    with dst.open("xb") as f:
                        f.write(src.read_bytes())
                    dst.chmod(0o600)
            database.init_db()
            print("Снимок обновлённой версии", database.backup())
            print("Создана отдельная копия базы, миграции выполнены.")
    else:
        configure(ROOT, args.setup)


if __name__ == "__main__":
    try:
        main()
    except Error as exc:
        raise SystemExit(str(exc)) from None
