"""Send drafts to the owner's private chat with the bot, so they can check them before posting.

Sends every pending post from queue.json and every draft from preview.json,
each as photo(s) + caption exactly as it will look, with a short header.

Env:
  TELEGRAM_BOT_TOKEN  bot token (extracted by regex, the secret may contain extra text)
  PREVIEW_CHAT_ID     optional; private chat id. If empty, the latest private chat
                      from getUpdates is used (write /start to the bot first).
  GITHUB_REPOSITORY   owner/repo, for media URLs
"""

import json
import os
import re
from pathlib import Path

from publish import image_url, tg

ROOT = Path(__file__).resolve().parent


def find_private_chat(token):
    updates = tg(token, "getUpdates", {"allowed_updates": ["message"]})
    chats = [u["message"]["chat"] for u in updates if "message" in u and u["message"]["chat"]["type"] == "private"]
    if not chats:
        raise SystemExit("No private chat found. Write /start to the bot in Telegram, then rerun.")
    c = chats[-1]
    print(f"private chat: id={c['id']} username={c.get('username')}")
    return c["id"]


def main():
    m = re.search(r"\d+:[A-Za-z0-9_-]{30,}", os.environ.get("TELEGRAM_BOT_TOKEN", ""))
    if not m:
        raise SystemExit("TELEGRAM_BOT_TOKEN not set")
    token = m.group(0)
    chat = os.environ.get("PREVIEW_CHAT_ID") or find_private_chat(token)
    repo = os.environ.get("GITHUB_REPOSITORY", "OWNER/REPO")
    media_base = f"https://raw.githubusercontent.com/{repo}/main/media"

    items = []
    for p in json.loads((ROOT / "queue.json").read_text(encoding="utf-8")):
        if p.get("status", "pending") == "pending":
            where = "+".join(p.get("targets", ["threads"]))
            items.append((f"В ОЧЕРЕДИ · {where} · {p['time']} · {p['id']}", p))
    pv = ROOT / "preview.json"
    if pv.exists():
        for p in json.loads(pv.read_text(encoding="utf-8")):
            items.append((f"ЧЕРНОВИК · {p.get('label', p['id'])}", p))

    for header, p in items:
        text = p.get("tg_text") or p.get("text", "")
        tg(token, "sendMessage", {"chat_id": chat, "text": f"⬇️ {header} · {len(text)} зн."})
        urls = [image_url(i, media_base) for i in p.get("images", [])]
        if not urls:
            tg(token, "sendMessage", {"chat_id": chat, "text": text})
        elif len(urls) == 1:
            tg(token, "sendPhoto", {"chat_id": chat, "photo": urls[0], "caption": text[:1024]})
        else:
            media = [{"type": "photo", "media": u} for u in urls[:10]]
            media[0]["caption"] = text[:1024]
            tg(token, "sendMediaGroup", {"chat_id": chat, "media": media})
        print("sent:", header)


if __name__ == "__main__":
    main()
