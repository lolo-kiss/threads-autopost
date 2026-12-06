"""Show drafts and queued posts in the owner's private chat with the bot.

Each run first deletes everything the previous run sent, then sends four sections:
  ТГ · ЧЕРНОВИКИ (preview.json, target telegram)   — still being edited
  ТГ · В ОТЛОЖКЕ (queue.json pending, telegram)     — approved, waiting for its time
  THREADS · ЧЕРНОВИКИ / THREADS · В ОТЛОЖКЕ          — same for Threads
Ids of sent messages are kept in preview_state.json (committed by the workflow).

Env: TELEGRAM_BOT_TOKEN, PREVIEW_CHAT_ID (optional), GITHUB_REPOSITORY
"""

import json
import os
import re
from pathlib import Path

from publish import image_url, send_post_telegram, tg

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "preview_state.json"


def find_private_chat(token):
    updates = tg(token, "getUpdates", {"allowed_updates": ["message"]})
    chats = [u["message"]["chat"] for u in updates if "message" in u and u["message"]["chat"]["type"] == "private"]
    if not chats:
        raise SystemExit("No private chat found. Write /start to the bot in Telegram, then rerun.")
    return chats[-1]["id"]


def delete_ids(token, chat, ids):
    ids = sorted(set(ids))
    for i in range(0, len(ids), 100):
        try:
            tg(token, "deleteMessages", {"chat_id": chat, "message_ids": ids[i:i + 100]})
        except RuntimeError as e:
            print("delete:", e)


def ids_of(res):
    if isinstance(res, list):
        return [m["message_id"] for m in res]
    return [res["message_id"]]


def main():
    m = re.search(r"\d+:[A-Za-z0-9_-]{30,}", os.environ.get("TELEGRAM_BOT_TOKEN", ""))
    if not m:
        raise SystemExit("TELEGRAM_BOT_TOKEN not set")
    token = m.group(0)
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    chat = os.environ.get("PREVIEW_CHAT_ID") or state.get("chat") or find_private_chat(token)
    media_base = f"https://raw.githubusercontent.com/{os.environ.get('GITHUB_REPOSITORY', 'OWNER/REPO')}/main/media"

    sent = []

    def send(method, payload):
        r = tg(token, method, {"chat_id": chat, **payload})
        sent.extend(ids_of(r))
        return r

    # 1. delete what the previous run sent (first run: sweep the recent history once)
    old = state.get("sent", [])
    if not old and not state.get("swept"):
        probe = send("sendMessage", {"text": "…"})
        top = probe["message_id"]
        old = list(range(max(1, top - 400), top + 1))
        sent.clear()
    delete_ids(token, chat, old)
    try:
        tg(token, "unpinAllChatMessages", {"chat_id": chat})
    except RuntimeError as e:
        print("unpin:", e)

    # 2. collect
    queue = [p for p in json.loads((ROOT / "queue.json").read_text(encoding="utf-8"))
             if p.get("status", "pending") == "pending"]
    drafts = json.loads((ROOT / "preview.json").read_text(encoding="utf-8")) if (ROOT / "preview.json").exists() else []
    is_tg = lambda p: "telegram" in p.get("targets", ["threads"])
    sections = [
        ("✏️ ТГ · ЧЕРНОВИКИ (правим)", [p for p in drafts if is_tg(p)], False),
        ("✅ ТГ · В ОТЛОЖКЕ (согласовано)", sorted([p for p in queue if is_tg(p)], key=lambda p: p["time"]), True),
        ("✏️ THREADS · ЧЕРНОВИКИ (правим)", [p for p in drafts if not is_tg(p)], False),
        ("✅ THREADS · В ОТЛОЖКЕ (согласовано)", sorted([p for p in queue if not is_tg(p)], key=lambda p: p["time"]), True),
    ]

    # 3. send
    for title, posts, queued in sections:
        if not posts:
            continue
        h = send("sendMessage", {"text": f"━━━━━━━━━━━━━━\n{title} · {len(posts)}\n━━━━━━━━━━━━━━"})
        # pinned headers = jump bar at the top of the chat: tap it to cycle between sections
        try:
            tg(token, "pinChatMessage", {"chat_id": chat, "message_id": h["message_id"], "disable_notification": True})
        except RuntimeError as e:
            print("pin:", e)
        for p in posts:
            text = p.get("tg_text") or p.get("text", "")
            label = p.get("label", p["id"])
            when = f" · {p['time'][5:16].replace('T', ' ')} МСК" if queued else ""
            send("sendMessage", {"text": f"⬇️ {label}{when} · {len(text)} зн."})
            if is_tg(p):
                r = send_post_telegram(p, token, chat, media_base, return_all=True)
                sent.extend(r)
            else:
                urls = [image_url(i, media_base) for i in p.get("images", [])]
                if not urls:
                    send("sendMessage", {"text": text})
                elif len(urls) == 1:
                    send("sendPhoto", {"photo": urls[0], "caption": text})
                else:
                    media = [{"type": "photo", "media": u} for u in urls[:10]]
                    media[0]["caption"] = text
                    send("sendMediaGroup", {"media": media})
            print("sent:", title, label)

    STATE.write_text(json.dumps({"chat": chat, "sent": sent, "swept": True}) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
