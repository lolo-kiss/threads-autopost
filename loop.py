"""Long-running poster: stays up to ~5.5 hours, posts each item at its exact time.

GitHub's cron fires only every few hours on this repo, so instead of relying on it
this job sleeps until the next due post, publishes it, commits queue.json, refreshes
the bot preview, and keeps going. The workflow re-dispatches itself when the job ends,
so one job is always waiting. Every few minutes it pulls the repo to pick up edits.
"""

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import publish

ROOT = Path(__file__).resolve().parent
RUNTIME = int(os.environ.get("LOOP_SECONDS", str(5 * 3600 + 30 * 60)))
PULL_EVERY = 240  # seconds


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)


def pull():
    git("stash", "--include-untracked")
    git("pull", "--rebase", "-q")
    git("stash", "pop")


def save(msg):
    git("add", "queue.json", "preview_state.json")
    if git("diff", "--cached", "--quiet").returncode != 0:
        git("commit", "-m", msg)
        for _ in range(3):
            git("pull", "--rebase", "-q")
            if git("push", "-q").returncode == 0:
                return
            time.sleep(5)


def next_due():
    q = json.loads((ROOT / "queue.json").read_text(encoding="utf-8"))
    times = [datetime.fromisoformat(p["time"]) for p in q
             if p.get("status", "pending") == "pending" and p.get("attempts", 0) < publish.MAX_ATTEMPTS]
    return min(times) if times else None


def refresh_preview(msg):
    try:
        import preview
        preview.main()
    except BaseException as e:  # preview must never stop posting
        print("preview:", e, file=sys.stderr)
    save(msg)


def main():
    end = time.time() + RUNTIME
    pull()
    refresh_preview("preview: refresh old previews")  # keeps bot previews young enough to delete
    last_pull = time.time()
    while time.time() < end:
        if time.time() - last_pull > PULL_EVERY:
            pull()
            last_pull = time.time()
        nd = next_due()
        now = datetime.now(timezone.utc)
        if nd and nd <= now:
            before = (ROOT / "queue.json").read_text(encoding="utf-8")
            publish.main()
            if (ROOT / "queue.json").read_text(encoding="utf-8") != before:
                refresh_preview("queue: update after posting")
            continue
        wait = PULL_EVERY if not nd else min(PULL_EVERY, (nd - now).total_seconds())
        time.sleep(max(1, min(wait, end - time.time())))
    print("loop finished")


if __name__ == "__main__":
    main()
