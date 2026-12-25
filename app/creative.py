import hashlib
import json
from urllib.parse import urlsplit

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, MessageEntity

from .config import Error, require

PREFIX = "[ТЕСТОВАЯ РЕКЛАМА]\n"


def units(s):
    return len(s.encode("utf-16-le")) // 2


def pack(m):
    require(
        not m.media_group_id and (m.photo or m.video or m.text),
        "Пришлите текст, одно фото или видео без альбома.",
    )
    kind = "photo" if m.photo else "video" if m.video else "text"
    text = m.text if kind == "text" else m.caption or ""
    entities = m.entities if kind == "text" else m.caption_entities
    limit = (4096 if kind == "text" else 1024) - units(PREFIX)
    require(
        (kind != "text" or text.strip()) and units(text) <= limit,
        f"Проверьте текст. Лимит с учётом эмодзи {limit}.",
    )
    return dict(
        kind=kind,
        text=text,
        file=m.photo[-1].file_id if m.photo else m.video.file_id if m.video else None,
        entities=[e.model_dump(mode="json", exclude_none=True) for e in entities or []],
        button=None,
    )


def parse_button(text):
    try:
        label, url = map(str.strip, text.split("|", 1))
        u = urlsplit(url)
        valid = (
            1 <= len(label) <= 64
            and len(url) <= 1024
            and u.scheme == "https"
            and u.hostname
            and u.username is None
            and u.password is None
            and not any(c.isspace() or ord(c) < 32 or c == "\\" for c in url)
        )
        _ = u.port
        if valid:
            return [label, url]
    except ValueError:
        pass
    raise Error("Укажите кнопку в виде «Название | https://example.com».")


async def send(bot, chat, creative, legacy=""):
    d = json.loads(creative) if isinstance(creative, str) else creative
    d = d or dict(kind="text", text=legacy, entities=[], button=None)
    prefix = "" if d.get("production") else PREFIX
    entities = [
        MessageEntity.model_validate({**e, "offset": e["offset"] + units(prefix)})
        for e in d["entities"]
    ]
    markup = None
    buttons = d.get("buttons") or ([d["button"]] if d.get("button") else [])
    if buttons:
        markup = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text=label, url=url)] for label, url in buttons]
        )
    kw = dict(chat_id=chat, parse_mode=None, reply_markup=markup)
    text = prefix + d["text"]
    if d["kind"] == "photo":
        return await bot.send_photo(photo=d["file"], caption=text, caption_entities=entities, **kw)
    if d["kind"] == "video":
        return await bot.send_video(video=d["file"], caption=text, caption_entities=entities, **kw)
    return await bot.send_message(text=text, entities=entities, **kw)


def fingerprint(m):
    file = m.photo[-1] if m.photo else m.video
    data = [
        m.text or m.caption or "",
        file.file_unique_id if file else None,
        [
            e.model_dump(mode="json", exclude_none=True)
            for e in (m.entities or m.caption_entities or [])
        ],
        m.reply_markup.model_dump(mode="json", exclude_none=True) if m.reply_markup else None,
    ]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
