#!/usr/bin/env python3
"""Post one hand-written message to the channel and pin it (Bot API).

Used for the "Start here" post that tells a newcomer what this channel is. The
text lives in the repository, so a change is a one-line diff, and the run is a
``workflow_dispatch`` with ``dry_run`` on by default: the first click prints the
exact payload, the second one sends and pins.

    TELEGRAM_BOT_TOKEN=... MAIN_TELEGRAM_CHANNEL=@GitHub_Open_Source \
        python tools/pin_message.py --file content/pinned_start_here.html --dry-run

The bot must be a channel admin with "Pin messages"; it already pins the poll.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

MAX_TEXT = 4096  # Bot API limit for sendMessage
API = "https://api.telegram.org"


def build_payload(text: str, chat_id: str | int, *, preview: bool = False) -> dict:
    """The sendMessage body: HTML parse mode, no link preview by default.

    Ten links in one post would otherwise unfold into one giant preview card
    under the message.
    """
    return {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": not preview,
    }


def text_problems(text: str) -> list[str]:
    """Cheap guards: Telegram rejects the whole message on one broken tag."""
    problems: list[str] = []
    body = str(text or "")
    if not body.strip():
        problems.append("text is empty")
    if len(body) > MAX_TEXT:
        problems.append(f"text is {len(body)} chars, limit is {MAX_TEXT}")
    for tag in ("b", "i", "u", "s", "code", "pre"):
        opened = len(re.findall(rf"<{tag}>", body))
        closed = len(re.findall(rf"</{tag}>", body))
        if opened != closed:
            problems.append(f"<{tag}> opened {opened} times, closed {closed}")
    for match in re.finditer(r"<a(\s[^>]*)?>", body):
        if "href=" not in (match.group(1) or ""):
            problems.append(f"<a> without href: {match.group(0)}")
    for match in re.finditer(r'<a href="([^"]*)"', body):
        if not match.group(1).startswith(("https://", "http://", "tg://")):
            problems.append(f"unsupported link: {match.group(1)}")
    # Telegram parses HTML strictly: a bare & or < breaks the whole message.
    if re.search(r"&(?!amp;|lt;|gt;|quot;|#\d+;)", body):
        problems.append("raw & must be written as &amp;")
    return problems


def call(token: str, method: str, payload: dict) -> dict:
    request = urllib.request.Request(
        f"{API}/bot{token}/{method}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
        answer = json.loads(response.read().decode("utf-8"))
    if not answer.get("ok"):
        raise RuntimeError(f"{method} failed: {answer.get('description') or answer}")
    return dict(answer.get("result") or {})


def resolve_chat(explicit: str) -> str:
    if explicit:
        return explicit
    for name in ("MAIN_TELEGRAM_CHANNEL", "TELEGRAM_MAIN_CHANNEL_ID", "TELEGRAM_MAIN_CHANNEL"):
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    raise SystemExit("no chat id: pass --chat-id or set MAIN_TELEGRAM_CHANNEL")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", required=True, help="file with the message (Telegram HTML)")
    parser.add_argument("--chat-id", default="")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--preview", action="store_true", help="keep the link preview")
    parser.add_argument("--unpin-id", type=int, default=0, help="also unpin this message id")
    args = parser.parse_args()

    text = Path(args.file).read_text(encoding="utf-8").strip("\n")
    problems = text_problems(text)
    if problems:
        for problem in problems:
            print(f"::error::{problem}", file=sys.stderr)
        return 2

    chat = resolve_chat(args.chat_id)
    payload = build_payload(text, chat, preview=args.preview)
    if args.dry_run:
        print(json.dumps({"method": "sendMessage", "chars": len(text), "payload": payload},
                         ensure_ascii=False, indent=1))
        return 0

    token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is not set")

    sent = call(token, "sendMessage", payload)
    message_id = sent.get("message_id")
    print(f"posted message {message_id}")
    if message_id:
        call(token, "pinChatMessage", {"chat_id": chat, "message_id": message_id,
                                       "disable_notification": True})
        print(f"pinned message {message_id}")
    if args.unpin_id:
        call(token, "unpinChatMessage", {"chat_id": chat, "message_id": args.unpin_id})
        print(f"unpinned message {args.unpin_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
