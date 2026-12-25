import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import dotenv_values, load_dotenv

ROOT = Path(__file__).resolve().parents[1]
TZ = timezone(timedelta(hours=3))


class Error(ValueError):
    """Безопасное сообщение для пользователя."""


def require(condition, message="Действие недоступно или уже выполнено."):
    if not condition:
        raise Error(message)


def admins():
    raw = os.getenv("ADMIN_IDS", "")
    require(
        re.fullmatch(r"\s*[1-9]\d{0,15}(?:\s*,\s*[1-9]\d{0,15})*\s*", raw),
        "Нужны числовые ADMIN_IDS через запятую.",
    )
    return {int(i) for i in raw.split(",")}


def fast_channel():
    flag = os.getenv("TEST_FAST_REVIEW", "0")
    require(flag in ("0", "1"), "TEST_FAST_REVIEW должен быть 0 или 1.")
    if flag == "1":
        raw = os.getenv("TEST_CHANNEL_ID", "")
        require(
            re.fullmatch("-100[0-9]{5,13}", raw),
            "Для ускорения нужен числовой TEST_CHANNEL_ID вида -100…",
        )
        return int(raw)


def cloud():
    return os.getenv("ADMARKET_CLOUD") == "1" or bool(os.getenv("RAILWAY_SERVICE_ID"))


def data_dir():
    raw = os.getenv("DATA_DIR")
    if raw is None and not cloud():
        # The backup and maintenance CLIs also need the path before bot startup.
        raw = dotenv_values(ROOT / ".env", interpolate=False).get("DATA_DIR")
    if not raw:
        return Path("/data") if cloud() else ROOT / "data"
    path = Path(raw)
    require(path.is_absolute(), "Для DATA_DIR нужен абсолютный путь.")
    if cloud():
        require(path.resolve().is_relative_to("/data"), "DATA_DIR должен находиться на томе /data.")
    return path.resolve()


def port():
    raw = os.getenv("PORT", "8765")
    require(re.fullmatch(r"[0-9]{1,5}", raw) and 0 < int(raw) <= 65535, "Проверьте PORT.")
    return int(raw)


def load():
    if cloud():
        require(
            os.getenv("ENABLE_LIVE_STARS", "no") == os.getenv("ENABLE_TON_SEND", "no") == "no"
            and not os.getenv("TON_KEY_FILE"),
            "В облаке отключите реальные платежи и отправку TON. Не передавайте ключ кошелька.",
        )
        if not os.getenv("MINI_APP_URL") and os.getenv("RAILWAY_PUBLIC_DOMAIN"):
            os.environ["MINI_APP_URL"] = "https://" + os.environ["RAILWAY_PUBLIC_DOMAIN"]
        require(os.getenv("MINI_APP_URL"), "Укажите MINI_APP_URL или добавьте домен Railway.")
    else:
        load_dotenv(data_dir() / "runtime.env", interpolate=False)
        load_dotenv(ROOT / ".env", interpolate=False)
    require(
        os.getenv("REQUIRE_EXISTING_DB", "no") in ("yes", "no"), "Проверьте REQUIRE_EXISTING_DB."
    )
    if os.getenv("MINI_APP_URL"):
        port()
        require(
            re.fullmatch(r"https://[A-Za-z0-9.-]+", os.environ["MINI_APP_URL"].rstrip("/")),
            "Укажите HTTPS-адрес без пути.",
        )
    admins()
    fast_channel()
    token = os.getenv("BOT_TOKEN", "")
    require(
        re.fullmatch(r"[1-9]\d{4,15}:[A-Za-z0-9_-]{20,100}", token),
        "Проверьте токен бота.",
    )
    return token


def display(ts):
    return datetime.fromtimestamp(ts, TZ).strftime("%d.%m.%Y %H:%M МСК") if ts else "не назначено"


def format_name(top):
    return "1/5 · тест, минуты" if top == 60 else "1/24 · часы"


def durations(cid):
    return (60, 300) if cid == fast_channel() else (3600, 86400)


def moderators():
    return admins() | {
        int(v) for v in os.getenv("MODERATOR_IDS", "").split(",") if v.strip().isdigit()
    }


def test_channels():
    values = [os.getenv("TEST_CHANNEL_ID", ""), *os.getenv("EXTRA_TEST_CHANNELS", "").split(",")]
    return {int(v) for v in values if re.fullmatch(r"-100[0-9]{5,13}", v)}


def can_publish(cid):
    return (
        os.getenv("PAYMENT_MODE", "sandbox") in ("sandbox", "telegram-test")
        and os.getenv("ALLOW_TEST_POSTS") == "yes"
        and cid in test_channels()
    )
