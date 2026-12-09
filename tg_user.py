"""Post to the Telegram channel from Valerii's own account (Telethon), not the bot.

Bots can't use premium (custom) emoji: Telegram silently drops them. A Premium user
account can, so posts sent this way keep the animated emoji from emoji.json.

Env (GitHub secrets):
  TG_API_ID, TG_API_HASH   from my.telegram.org -> API development tools
  TG_SESSION               StringSession made once with gen_session.py
  TG_CHANNEL               channel username or -100... id (default: tapkisannye)
"""

import asyncio
import html
import json
import os
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CAPTION_MAX = 1024
EMOJI_FILE = ROOT / "emoji.json"


def enabled():
    return all(os.environ.get(k) for k in ("TG_API_ID", "TG_API_HASH", "TG_SESSION"))


def to_html(text):
    """Escape text and wrap every emoji from emoji.json in <tg-emoji> so it goes out as premium."""
    emap = json.loads(EMOJI_FILE.read_text(encoding="utf-8")) if EMOJI_FILE.exists() else {}
    keys = sorted(emap, key=len, reverse=True)
    out, i = [], 0
    while i < len(text):
        for k in keys:
            if text.startswith(k, i):
                out.append(f'<tg-emoji emoji-id="{emap[k]}">{k}</tg-emoji>')
                i += len(k)
                break
        else:
            out.append(html.escape(text[i], quote=False))
            i += 1
    return "".join(out)


def _local_file(item, tmpdir):
    p = ROOT / "media" / item
    if p.exists():
        return str(p)
    url = item
    if item.startswith("drive:"):
        url = f"https://drive.usercontent.google.com/download?id={item[6:]}&export=download"
    dst = Path(tmpdir) / f"img{abs(hash(item))}.jpg"
    with urllib.request.urlopen(url, timeout=60) as r:
        dst.write_bytes(r.read())
    return str(dst)


def _expected_emoji(text):
    emap = json.loads(EMOJI_FILE.read_text(encoding="utf-8")) if EMOJI_FILE.exists() else {}
    return sum(text.count(k) for k in emap)


def _check_emoji(msgs, want):
    """Premium emoji can be dropped silently; count what actually went out."""
    from telethon.tl.types import MessageEntityCustomEmoji
    got = sum(isinstance(e, MessageEntityCustomEmoji) for m in msgs for e in (m.entities or []))
    if got < want:
        import publish
        publish.WARNINGS.append(f"премиум-смайлы: ушло {got} из {want}")


async def _send(post):
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    channel = os.environ.get("TG_CHANNEL") or "tapkisannye"
    if channel.lstrip("-").isdigit():
        channel = int(channel)
    text = post.get("tg_text") or post.get("text", "")
    fits = len(text) <= CAPTION_MAX

    client = TelegramClient(StringSession(os.environ["TG_SESSION"]),
                            int(os.environ["TG_API_ID"]), os.environ["TG_API_HASH"])
    await client.connect()
    if not await client.is_user_authorized():
        raise RuntimeError("TG_SESSION is not authorized, run gen_session.py again")
    try:
        if isinstance(channel, int):
            await client.get_dialogs(limit=200)  # cache the channel's access hash
        entity = await client.get_entity(channel)
        with tempfile.TemporaryDirectory() as tmp:
            files = [_local_file(i, tmp) for i in post.get("images", [])][:10]
            want = _expected_emoji(text)
            sent = []
            if not files:
                msg = await client.send_message(entity, to_html(text), parse_mode="html", link_preview=False)
                _check_emoji([msg], want)
                return str(msg.id)
            caption = to_html(text) if fits else ""
            if len(files) == 1:
                msg = await client.send_file(entity, files[0], caption=caption, parse_mode="html")
                first = msg.id
                sent.append(msg)
            else:
                msgs = await client.send_file(entity, files, caption=[caption] + [""] * (len(files) - 1),
                                              parse_mode="html")
                first = msgs[0].id
                sent.extend(msgs)
            if not fits:
                for i in range(0, len(text), 4096):
                    sent.append(await client.send_message(entity, to_html(text[i:i + 4096]), parse_mode="html",
                                                          link_preview=False))
            _check_emoji(sent, want)
            return str(first)
    finally:
        await client.disconnect()


def send_post(post):
    return asyncio.run(_send(post))
