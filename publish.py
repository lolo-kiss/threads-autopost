"""Publish due posts from queue.json to Threads via the official Threads API.

Runs in GitHub Actions on a cron. Standard library only.

Env:
  THREADS_TOKEN      long-lived Threads user access token (required unless DRY_RUN)
  GITHUB_REPOSITORY  owner/repo, set by Actions; used to build public image URLs
  MEDIA_BRANCH       branch that holds media/ (default: main)
  DRY_RUN            "1" = print what would be posted, call nothing
  MAX_PER_RUN        max posts published in one run (default 1, avoids bursts)
"""

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import tg_user

API ="https://graph.threads.net/v1.0"
ROOT = Path(__file__).resolve().parent
QUEUE = ROOT / "queue.json"
MAX_ATTEMPTS = 3
RETRY_MINUTES = 5  # pause between attempts (5, then 10 min), so a failing API isn't hammered
WARNINGS = []  # problems that did not stop the post (e.g. premium emoji lost); sent to Valerii


def ready_at(post):
    """When the post may be tried: its time, or later if it is waiting out a retry pause."""
    t = datetime.fromisoformat(post["time"])
    if post.get("retry_after"):
        t = max(t, datetime.fromisoformat(post["retry_after"]))
    return t


def api(method, path, params):
    data = urllib.parse.urlencode(params).encode()
    url = f"{API}/{path}"
    if method == "GET":
        url += "?" + data.decode()
        data = None
    req = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        raise RuntimeError(f"{method} {path} -> HTTP {e.code}: {body}") from None


def wait_ready(container_id, token):
    for _ in range(20):
        st = api("GET", container_id, {"fields": "status,error_message", "access_token": token})
        status = st.get("status")
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"container {container_id}: {st}")
        time.sleep(6)
    raise RuntimeError(f"container {container_id} not ready in time")


def image_url(item, media_base):
    """Queue image -> public URL Threads can fetch.

    "https://..."  used as is
    "drive:<ID>"   Google Drive file shared "anyone with the link"
    "name.jpg"     file in media/ (only works if the repo is public)
    """
    if item.startswith(("http://", "https://")):
        return item
    if item.startswith("drive:"):
        return f"https://drive.usercontent.google.com/download?id={item[6:]}&export=download"
    return f"{media_base}/{urllib.parse.quote(item)}"


def publish(post, token, user_id, media_base):
    urls = [image_url(i, media_base) for i in post.get("images", [])]
    text = post.get("text", "")

    if len(urls) == 0:
        c = api("POST", f"{user_id}/threads", {"media_type": "TEXT", "text": text, "access_token": token})
    elif len(urls) == 1:
        c = api("POST", f"{user_id}/threads",
                {"media_type": "IMAGE", "image_url": urls[0], "text": text, "access_token": token})
    else:
        children = []
        for u in urls:
            item = api("POST", f"{user_id}/threads",
                       {"media_type": "IMAGE", "image_url": u, "is_carousel_item": "true", "access_token": token})
            children.append(item["id"])
        for cid in children:
            wait_ready(cid, token)
        c = api("POST", f"{user_id}/threads",
                {"media_type": "CAROUSEL", "children": ",".join(children), "text": text, "access_token": token})

    wait_ready(c["id"], token)
    res = api("POST", f"{user_id}/threads_publish", {"creation_id": c["id"], "access_token": token})
    return res["id"]


TG_API = "https://api.telegram.org/bot{token}/{method}"
TG_CAPTION_MAX = 1024


def tg(token, method, payload):
    req = urllib.request.Request(
        TG_API.format(token=token, method=method),
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            res = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"telegram {method} -> HTTP {e.code}: {e.read().decode(errors='replace')}") from None
    if not res.get("ok"):
        raise RuntimeError(f"telegram {method}: {res}")
    return res["result"]


EMOJI_FILE = ROOT / "emoji.json"


def custom_emoji_entities(text):
    """Every emoji from emoji.json found in the text becomes a custom (premium) emoji entity.
    Offsets are in UTF-16 code units, as Telegram wants."""
    if not EMOJI_FILE.exists():
        return []
    emap = json.loads(EMOJI_FILE.read_text(encoding="utf-8"))
    keys = sorted(emap, key=len, reverse=True)
    ents, i = [], 0
    u16 = lambda s: len(s.encode("utf-16-le")) // 2
    while i < len(text):
        for k in keys:
            if text.startswith(k, i):
                ents.append({"type": "custom_emoji", "offset": u16(text[:i]), "length": u16(k),
                             "custom_emoji_id": emap[k]})
                i += len(k)
                break
        else:
            i += 1
    return ents


def tg_send(token, method, payload, text_key, entities_key):
    """Send with custom emoji; if Telegram refuses them, send again with plain emoji."""
    ents = custom_emoji_entities(payload.get(text_key, ""))
    if ents:
        try:
            return tg(token, method, {**payload, entities_key: ents})
        except RuntimeError as e:
            print(f"  custom emoji refused, sending plain: {e}", file=sys.stderr)
            WARNINGS.append(f"премиум-смайлы не прошли, ушли обычные ({str(e)[:150]})")
    return tg(token, method, payload)


def send_post_telegram(post, token, chat_id, media_base, return_all=False):
    """Photo(s) with caption; if the text is longer than a caption allows,
    send the photo(s) first and the text as a separate message."""
    urls = [image_url(i, media_base) for i in post.get("images", [])]
    text = post.get("tg_text") or post.get("text", "")
    fits = len(text) <= TG_CAPTION_MAX

    all_ids = []
    if not urls:
        msg = tg_send(token, "sendMessage", {"chat_id": chat_id, "text": text}, "text", "entities")
        return [msg["message_id"]] if return_all else str(msg["message_id"])

    caption = text if fits else ""
    if len(urls) == 1:
        msg = tg_send(token, "sendPhoto", {"chat_id": chat_id, "photo": urls[0], "caption": caption},
                      "caption", "caption_entities")
        first_id = msg["message_id"]
        all_ids.append(first_id)
    else:
        media = [{"type": "photo", "media": u} for u in urls[:10]]
        ents = custom_emoji_entities(caption) if caption else []
        if caption:
            media[0]["caption"] = caption
        msgs = None
        if ents:
            try:
                m0 = {**media[0], "caption_entities": ents}
                msgs = tg(token, "sendMediaGroup", {"chat_id": chat_id, "media": [m0] + media[1:]})
            except RuntimeError as e:
                print(f"  custom emoji refused, sending plain: {e}", file=sys.stderr)
        if msgs is None:
            msgs = tg(token, "sendMediaGroup", {"chat_id": chat_id, "media": media})
        first_id = msgs[0]["message_id"]
        all_ids.extend(m["message_id"] for m in msgs)

    if not fits:
        for i in range(0, len(text), 4096):
            r = tg_send(token, "sendMessage", {"chat_id": chat_id, "text": text[i:i + 4096]}, "text", "entities")
            all_ids.append(r["message_id"])
    return all_ids if return_all else str(first_id)


publish_telegram = send_post_telegram


def alert(text):
    """DM Valerii through the bot right away; never let this break posting."""
    m = re.search(r"\d+:[A-Za-z0-9_-]{30,}", os.environ.get("TELEGRAM_BOT_TOKEN", ""))
    chat = os.environ.get("PREVIEW_CHAT_ID")
    if not chat:
        try:
            chat = json.loads((ROOT / "preview_state.json").read_text(encoding="utf-8")).get("chat")
        except Exception:
            chat = None
    if not (m and chat):
        print("alert: no bot token / chat, not sent", file=sys.stderr)
        return
    try:
        tg(m.group(0), "sendMessage", {"chat_id": chat, "text": text[:4000]})
    except Exception as e:
        print(f"alert: {e}", file=sys.stderr)


def main():
    dry = os.environ.get("DRY_RUN") == "1"
    max_per_run = int(os.environ.get("MAX_PER_RUN", "1"))
    token = os.environ.get("THREADS_TOKEN", "")
    import re
    _m = re.search(r"\d+:[A-Za-z0-9_-]{30,}", os.environ.get("TELEGRAM_BOT_TOKEN", ""))
    tg_token = _m.group(0) if _m else ""
    tg_chat = os.environ.get("TELEGRAM_CHAT_ID", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "OWNER/REPO")
    branch = os.environ.get("MEDIA_BRANCH", "main")
    media_base = f"https://raw.githubusercontent.com/{repo}/{branch}/media"

    queue = json.loads(QUEUE.read_text(encoding="utf-8"))
    now = datetime.now(timezone.utc)
    due = [p for p in queue
           if p.get("status", "pending") == "pending"
           and ready_at(p) <= now
           and p.get("attempts", 0) < MAX_ATTEMPTS]
    due.sort(key=lambda p: datetime.fromisoformat(p["time"]))

    if not due:
        print("Nothing due.")
        return 0

    threads_user = None
    failed = False
    for post in due[:max_per_run]:
        targets = post.get("targets", ["threads"])
        done = post.setdefault("done", {})
        print(f"Posting {post['id']} ({post['time']}) -> {targets}: {post.get('text', '')[:60]!r}, {len(post.get('images', []))} image(s)")
        if dry:
            continue
        errors = []
        for target in targets:
            if target in done:
                continue
            try:
                if target == "threads":
                    if not token:
                        raise RuntimeError("THREADS_TOKEN is not set")
                    if threads_user is None:
                        threads_user = api("GET", "me", {"fields": "id", "access_token": token})["id"]
                    done[target] = publish(post, token, threads_user, media_base)
                elif target == "telegram" and tg_user.enabled():
                    # from Valerii's Premium account: keeps premium emoji (bots get them stripped)
                    done[target] = tg_user.send_post(post)
                elif target == "telegram":
                    if not (tg_token and tg_chat):
                        raise RuntimeError("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set")
                    done[target] = publish_telegram(post, tg_token, tg_chat, media_base)
                else:
                    raise RuntimeError(f"unknown target {target}")
                print(f"  -> {target}: {done[target]}")
            except Exception as e:  # keep going, record the error
                errors.append(f"{target}: {e}")
                print(f"  !! {target}: {e}", file=sys.stderr)

        if errors:
            post["attempts"] = post.get("attempts", 0) + 1
            post["error"] = " | ".join(errors)[:500]
            post["retry_after"] = (datetime.now(timezone.utc)
                                   + timedelta(minutes=RETRY_MINUTES * post["attempts"])).isoformat(timespec="seconds")
            # account/app blocked or token dead: retrying only looks more suspicious to Meta
            if post["attempts"] >= MAX_ATTEMPTS or re.search(r"access blocked|OAuthException", post["error"]):
                post["status"] = "failed"
                what = "ОСТАНОВЛЕН, сам больше не повторю"
            else:
                what = f"попытка {post['attempts']}/{MAX_ATTEMPTS}, повтор через {RETRY_MINUTES * post['attempts']} мин"
            alert(f"⚠️ Отложка: пост {post['id']} ({post['time']}) не вышел — {what}.\n\n{post['error']}")
            failed = True
        else:
            post["status"] = "posted"
            post["posted_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            post.pop("error", None)
            post.pop("retry_after", None)
        if WARNINGS:
            alert(f"⚠️ Отложка: пост {post['id']} вышел, но: " + "; ".join(WARNINGS))
            WARNINGS.clear()

    if not dry:
        QUEUE.write_text(json.dumps(queue, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
