#!/usr/bin/env python3
"""Create a Telegram session for the daily stats collector - on the owner's machine.

The session string is a full login to the account that owns the channel: whoever
holds it can read the channel's statistics, and Telethon sessions are account
level, not channel level. So it is generated where the code is trusted (your
laptop), never pasted into a chat, and stored only as a GitHub Actions secret.

    pip install "telethon>=1.36"
    TG_API_ID=1234567 TG_API_HASH=abcdef... python tools/tg_session.py --login
    (enter the phone, the code from Telegram, and the 2FA password if asked)
    -> prints TG_SESSION=1BVts... once

    python tools/tg_session.py --check --channel GitHub_Open_Source
    -> verifies the session can read the channel and its statistics

The session is printed to stdout only. ``--out FILE`` writes it to a file with
0600 permissions instead, which keeps it out of your shell history.
"""
from __future__ import annotations

import argparse
import os
import sys


def mask(session: str, keep: int = 6) -> str:
    """Show enough of a session to recognise it, never enough to use it."""
    text = str(session or "")
    if len(text) <= keep * 2:
        return "*" * len(text)
    return f"{text[:keep]}…{text[-keep:]} ({len(text)} chars)"


def credentials() -> tuple[int, str]:
    api_id = (os.environ.get("TG_API_ID") or "").strip()
    api_hash = (os.environ.get("TG_API_HASH") or "").strip()
    if not api_id.isdigit() or not api_hash:
        raise SystemExit(
            "Set TG_API_ID and TG_API_HASH first (my.telegram.org -> API development tools)."
        )
    return int(api_id), api_hash


def login() -> int:
    api_id, api_hash = credentials()
    try:
        from telethon.sessions import StringSession
        from telethon.sync import TelegramClient
    except ImportError:
        raise SystemExit('pip install "telethon>=1.36"') from None

    with TelegramClient(StringSession(), api_id, api_hash) as client:
        me = client.get_me()
        print(f"logged in as {getattr(me, 'username', None) or me.id}", file=sys.stderr)
        session = client.session.save()
    print(session)
    return 0


def check(session: str, channel: str) -> int:
    api_id, api_hash = credentials()
    try:
        from telethon.sessions import StringSession
        from telethon.sync import TelegramClient
    except ImportError:
        raise SystemExit('pip install "telethon>=1.36"') from None

    with TelegramClient(StringSession(session), api_id, api_hash) as client:
        entity = client.get_entity(channel)
        print(f"channel: {getattr(entity, 'title', channel)} (id {entity.id})", file=sys.stderr)
        full = None
        try:
            from telethon.tl.functions.channels import GetFullChannelRequest

            full = client(GetFullChannelRequest(entity)).full_chat
            print(f"subscribers: {getattr(full, 'participants_count', '?')}", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001
            print(f"participants: {exc}", file=sys.stderr)
        try:
            from telethon.tl.functions.stats import GetBroadcastStatsRequest

            stats = client(GetBroadcastStatsRequest(channel=entity, dark=False))
            period = getattr(stats, "period", None)
            followers = getattr(stats, "followers", None)
            views = getattr(stats, "views_per_post", None)
            since = getattr(period, "min_date", None)
            until = getattr(period, "max_date", None)
            window = f"{since:%d.%m.%Y}..{until:%d.%m.%Y}" if since and until else "unknown period"
            print(
                f"stats access: ok - {window}, followers {getattr(followers, 'current', '?')} "
                f"(prev {getattr(followers, 'previous', '?')}), "
                f"views/post {getattr(views, 'current', '?')}",
                file=sys.stderr,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"stats access: FAILED - {exc}", file=sys.stderr)
            return 2
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--login", action="store_true", help="interactive login, prints the session")
    parser.add_argument("--check", action="store_true", help="verify the session can read the channel")
    parser.add_argument("--channel", default=os.environ.get("TG_CHANNEL", "GitHub_Open_Source"))
    parser.add_argument("--out", default="", help="write the session to this file (chmod 600)")
    args = parser.parse_args()

    if args.login:
        api_id, api_hash = credentials()
        try:
            from telethon.sessions import StringSession
            from telethon.sync import TelegramClient
        except ImportError:
            raise SystemExit('pip install "telethon>=1.36"') from None
        with TelegramClient(StringSession(), api_id, api_hash) as client:
            me = client.get_me()
            print(f"logged in as {getattr(me, 'username', None) or me.id}", file=sys.stderr)
            session = client.session.save()
        if args.out:
            path = os.path.abspath(args.out)
            handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                out.write(session)
            print(f"session written to {path} ({mask(session)}), mode 600", file=sys.stderr)
        else:
            print(session)
            print(
                "Store it as the GitHub Actions secret TG_SESSION. Do not paste it into a chat.",
                file=sys.stderr,
            )
        return 0

    if args.check:
        session = (os.environ.get("TG_SESSION") or "").strip()
        if not session:
            raise SystemExit("TG_SESSION is not set")
        return check(session, args.channel)

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
