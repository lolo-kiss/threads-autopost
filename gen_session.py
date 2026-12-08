"""Run once on your own computer to get TG_SESSION for GitHub secrets.

  pip install telethon
  python gen_session.py

It asks for your API ID / API hash (my.telegram.org -> API development tools),
your phone number and the login code Telegram sends you, then prints a long string.
Put that string into the repo secret TG_SESSION. Never share it: it is a login to your account.
"""

from telethon.sessions import StringSession
from telethon.sync import TelegramClient

api_id = int(input("API ID: ").strip())
api_hash = input("API hash: ").strip()
with TelegramClient(StringSession(), api_id, api_hash) as client:
    print("\nTG_SESSION (copy everything on the next line):\n")
    print(client.session.save())
    me = client.get_me()
    print(f"\nLogged in as {me.first_name} (@{me.username}). Premium: {getattr(me, 'premium', None)}")
