"""Run once on your own computer to get TG_SESSION for GitHub secrets.

  pip install telethon
  python gen_session.py

It asks for your API ID / API hash (my.telegram.org -> API development tools),
your phone number, the login code Telegram sends you and, if set, your cloud password
(shown while you type so pasting works). Then it prints a long string.
Put that string into the repo secret TG_SESSION. Never share it: it is a login to your account.
"""

import subprocess
import sys

from telethon.sessions import StringSession
from telethon.sync import TelegramClient

api_id = int(input("API ID: ").strip())
api_hash = input("API hash: ").strip()
client = TelegramClient(StringSession(), api_id, api_hash)
client.start(
    phone=lambda: "+" + "".join(ch for ch in input("Phone, digits only (79...): ") if ch.isdigit()),
    code_callback=lambda: input("Code from Telegram: ").strip(),
    password=lambda: input("Cloud password (visible, Enter if none): ").strip(),
)
me = client.get_me()
print(f"\nLogged in as {me.first_name}. Premium: {getattr(me, 'premium', None)}")
session = client.session.save()
client.disconnect()
if "--to-gh" in sys.argv:
    # straight into the repo secret, never printed
    subprocess.run(["gh", "secret", "set", "TG_SESSION"], input=session, text=True, check=True)
    print("TG_SESSION saved to GitHub secrets.")
else:
    print("\nTG_SESSION (copy everything on the next line):\n")
    print(session)
    print()
