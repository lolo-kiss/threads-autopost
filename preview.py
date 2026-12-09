"""Show drafts and queued posts in the owner's private chat with the bot.

Incremental: only what changed is touched.
  - unchanged post            -> left as is
  - text changed, same photos -> caption/text edited in place
  - status/time changed       -> its label line edited in place (✏️ черновик -> ✅ в отложке)
  - photos changed or new     -> old messages deleted, post sent again (at the bottom)
  - gone (posted or dropped)  -> deleted
State (message ids, hashes) lives in preview_state.json, committed by the workflow.

Env: TELEGRAM_BOT_TOKEN, PREVIEW_CHAT_ID (optional), GITHUB_REPOSITORY
"""

import hashlib
import json
import os
import re
import time
from pathlib import Path
from datetime import datetime, timedelta, timezone

LOCAL_TZ = timezone(timedelta(hours=7))  # owner's local time (Bangkok)


def local_time(iso):
    return datetime.fromisoformat(iso).astimezone(LOCAL_TZ).strftime("%d.%m %H:%M")

from publish import custom_emoji_entities, image_url, send_post_telegram, tg

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "preview_state.json"
REFRESH_AFTER = 40 * 3600  # seconds; Telegram lets a bot delete its own messages only within 48 h
h = lambda x: hashlib.sha1(json.dumps(x, ensure_ascii=False).encode()).hexdigest()[:12]


def find_private_chat(token):
    updates = tg(token, "getUpdates", {"allowed_updates": ["message"]})
    chats = [u["message"]["chat"] for u in updates if "message" in u and u["message"]["chat"]["type"] == "private"]
    if not chats:
        raise SystemExit("No private chat found. Write /start to the bot in Telegram, then rerun.")
    return chats[-1]["id"]


def safe(token, method, payload):
    for attempt in range(5):
        try:
            return tg(token, method, payload)
        except RuntimeError as e:
            if "message is not modified" not in str(e):
                print(f"{method}: {e}")
            return None
        except OSError as e:  # connection reset / timeout: wait and retry
            print(f"{method}: {e}, retry {attempt + 1}")
            time.sleep(3 * (attempt + 1))
    return None


def main():
    m = re.search(r"\d+:[A-Za-z0-9_-]{30,}", os.environ.get("TELEGRAM_BOT_TOKEN", ""))
    if not m:
        raise SystemExit("TELEGRAM_BOT_TOKEN not set")
    token = m.group(0)
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    chat = os.environ.get("PREVIEW_CHAT_ID") or state.get("chat") or find_private_chat(token)
    media_base = f"https://raw.githubusercontent.com/{os.environ.get('GITHUB_REPOSITORY', 'OWNER/REPO')}/main/media"
    posts_state = state.get("posts", {})

    # first run of the incremental version: clear the old full dump
    if "posts" not in state and state.get("sent"):
        safe(token, "deleteMessages", {"chat_id": chat, "message_ids": state["sent"][:100]})
        for i in range(100, len(state["sent"]), 100):
            safe(token, "deleteMessages", {"chat_id": chat, "message_ids": state["sent"][i:i + 100]})
        safe(token, "unpinAllChatMessages", {"chat_id": chat})

    queue = [p for p in json.loads((ROOT / "queue.json").read_text(encoding="utf-8"))
             if p.get("status", "pending") == "pending"]
    drafts = json.loads((ROOT / "preview.json").read_text(encoding="utf-8")) if (ROOT / "preview.json").exists() else []
    is_tg = lambda p: "telegram" in p.get("targets", ["threads"])
    current = [(p, False) for p in drafts] + [(p, True) for p in sorted(queue, key=lambda p: p["time"])]
    # TG first, then Threads; inside each, drafts then queued
    current.sort(key=lambda x: (not is_tg(x[0]), x[1]))

    def label_text(p, queued):
        text = p.get("tg_text") or p.get("text", "")
        where = "ТГ" if is_tg(p) else "THREADS"
        status = f"✅ В ОТЛОЖКЕ · {local_time(p['time'])} (Бангкок)" if queued else "✏️ ЧЕРНОВИК"
        return f"{'📣' if is_tg(p) else '🧵'} {where} · {status}\n{p.get('label', p['id'])} · {len(text)} зн."

    seen = set()
    for p, queued in current:
        pid = p["id"]
        seen.add(pid)
        text = p.get("tg_text") or p.get("text", "")
        st = posts_state.get(pid)
        lbl = label_text(p, queued)
        img_hash = h(p.get("images", []))

        # bots can delete their messages only for 48 h: refresh older previews so they stay deletable
        stale = st and time.time() - st.get("sent_at", 0) > REFRESH_AFTER
        if st and st["img"] == img_hash and not stale:
            if st["label"] != lbl:
                safe(token, "editMessageText", {"chat_id": chat, "message_id": st["label_id"], "text": lbl})
                st["label"] = lbl
            if st["text"] != h(text):
                first = st["ids"][0]
                ents = custom_emoji_entities(text) if is_tg(p) else []
                if p.get("images"):
                    r = safe(token, "editMessageCaption", {"chat_id": chat, "message_id": first, "caption": text,
                                                           **({"caption_entities": ents} if ents else {})})
                else:
                    r = safe(token, "editMessageText", {"chat_id": chat, "message_id": first, "text": text,
                                                        **({"entities": ents} if ents else {})})
                if r is not None:
                    st["text"] = h(text)
                    print("edited:", pid)
            continue

        # new post, or photos changed: (re)send
        if st:
            safe(token, "deleteMessages", {"chat_id": chat, "message_ids": [st["label_id"]] + st["ids"]})
        lab = tg(token, "sendMessage", {"chat_id": chat, "text": lbl})
        if is_tg(p):
            ids = send_post_telegram(p, token, chat, media_base, return_all=True)
        else:
            urls = [image_url(i, media_base) for i in p.get("images", [])]
            if not urls:
                ids = [tg(token, "sendMessage", {"chat_id": chat, "text": text})["message_id"]]
            elif len(urls) == 1:
                ids = [tg(token, "sendPhoto", {"chat_id": chat, "photo": urls[0], "caption": text})["message_id"]]
            else:
                media = [{"type": "photo", "media": u} for u in urls[:10]]
                media[0]["caption"] = text
                ids = [x["message_id"] for x in tg(token, "sendMediaGroup", {"chat_id": chat, "media": media})]
        posts_state[pid] = {"label_id": lab["message_id"], "ids": ids, "img": img_hash, "text": h(text), "label": lbl,
                            "sent_at": int(time.time())}
        print("sent:", pid)

    for pid in [k for k in posts_state if k not in seen]:
        st = posts_state.pop(pid)
        safe(token, "deleteMessages", {"chat_id": chat, "message_ids": [st["label_id"]] + st["ids"]})
        print("removed:", pid)

    STATE.write_text(json.dumps({"chat": chat, "posts": posts_state}, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
