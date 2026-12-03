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
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API = "https://graph.threads.net/v1.0"
ROOT = Path(__file__).resolve().parent
QUEUE = ROOT / "queue.json"
MAX_ATTEMPTS = 3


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


def main():
    dry = os.environ.get("DRY_RUN") == "1"
    max_per_run = int(os.environ.get("MAX_PER_RUN", "1"))
    token = os.environ.get("THREADS_TOKEN", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "OWNER/REPO")
    branch = os.environ.get("MEDIA_BRANCH", "main")
    media_base = f"https://raw.githubusercontent.com/{repo}/{branch}/media"

    queue = json.loads(QUEUE.read_text(encoding="utf-8"))
    now = datetime.now(timezone.utc)
    due = [p for p in queue
           if p.get("status", "pending") == "pending"
           and datetime.fromisoformat(p["time"]) <= now
           and p.get("attempts", 0) < MAX_ATTEMPTS]
    due.sort(key=lambda p: datetime.fromisoformat(p["time"]))

    if not due:
        print("Nothing due.")
        return 0
    if not dry and not token:
        print("THREADS_TOKEN is not set", file=sys.stderr)
        return 1

    user_id = "me"
    if not dry:
        user_id = api("GET", "me", {"fields": "id,username", "access_token": token})["id"]

    failed = False
    for post in due[:max_per_run]:
        print(f"Posting {post['id']} ({post['time']}): {post.get('text', '')[:60]!r}, {len(post.get('images', []))} image(s)")
        if dry:
            continue
        try:
            post["post_id"] = publish(post, token, user_id, media_base)
            post["status"] = "posted"
            post["posted_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            post.pop("error", None)
            print(f"  -> published {post['post_id']}")
        except Exception as e:  # keep the queue moving, record the error
            post["attempts"] = post.get("attempts", 0) + 1
            post["error"] = str(e)[:500]
            if post["attempts"] >= MAX_ATTEMPTS:
                post["status"] = "failed"
            print(f"  !! {e}", file=sys.stderr)
            failed = True

    if not dry:
        QUEUE.write_text(json.dumps(queue, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
