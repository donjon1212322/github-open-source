#!/usr/bin/env python3
"""Is the external alarm still alive, and does it tick the minutes the repo expects?

Why a separate script. A Cloudflare Cron Trigger has no retries and no failure
alerts: if the Worker quietly stopped calling GitHub (expired `GH_PAT`, a deploy
that dropped the secret, a slot forgotten during an update), the only signal is
the absence of posts - discovered hours later. This check takes seconds and
answers three questions:

1. the Cloudflare token is still valid;
2. the Worker still runs on a minute cron;
3. the due-minute table in the deployed code matches ``worker.js`` in the repo.

It reads only. It never deploys, never puts a secret, never posts.

Usage:
    CF_API_TOKEN=... python3 tools/external_tick/check.py
    CF_API_TOKEN=... GH_TOKEN=... python3 tools/external_tick/check.py   # + tick freshness
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any

import requests

WORKER = "ghos-v6-tick"
API = "https://api.cloudflare.com/client/v4"
SOURCE = "tools/external_tick/worker.js"
SLOT_RE = re.compile(r'\["(\d{2}:\d{2})",\s*\{([^}]*)\}(?:,\s*(\d))?\]')
TABLE_RE = re.compile(r"(?:const|var) SLOTS = \[(.*?)\n\];", re.S)

Slot = tuple[str, str, str]  # (UTC minute, command[:slot], UTC weekday or "")


def slots_from_source(text: str) -> list[Slot]:
    """Read the due-minute table from worker source or from its built output.

    The deployed script is esbuild's output: ``var SLOTS`` instead of
    ``const SLOTS``, comments stripped. Only the triples matter, so one
    expression parses both.
    """
    match = TABLE_RE.search(text)
    if not match:
        return []
    table: list[Slot] = []
    for minute, inputs, weekday in SLOT_RE.findall(match.group(1)):
        command = re.search(r'command:\s*"([^"]+)"', inputs)
        slot = re.search(r'slot:\s*"([^"]+)"', inputs)
        label = command.group(1) if command else ""
        if slot:
            label = f"{label}:{slot.group(1)}"
        table.append((minute, label, weekday))
    return sorted(table)


def slot_diff(repo: list[Slot], deployed: list[Slot]) -> tuple[list[Slot], list[Slot]]:
    """What the live Worker is missing, and what it has that the repo does not."""
    repo_set, deployed_set = set(repo), set(deployed)
    return sorted(repo_set - deployed_set), sorted(deployed_set - repo_set)


def check(token: str, account: str = "", gh_token: str = "") -> tuple[list[str], list[str]]:
    """Return (findings, problems); an empty problem list means healthy."""
    findings: list[str] = []
    problems: list[str] = []
    verify = _cf_get(token, "/user/tokens/verify")
    findings.append(f"Cloudflare token: {verify.get('status')}")
    if verify.get("status") != "active":
        problems.append("the Cloudflare token is not active: a redeploy would fail")
        return findings, problems

    account = _account_id(token, account)
    findings.append(f"account: {account}")

    schedules = (_cf_get(token, f"/accounts/{account}/workers/scripts/{WORKER}/schedules")
                 or {}).get("schedules") or []
    crons = [str(item.get("cron")) for item in schedules]
    findings.append(f"cron: {', '.join(crons) or 'none'}")
    if "* * * * *" not in crons:
        problems.append("no minute cron: the alarm ticks less often and slots drift")

    with open(SOURCE, encoding="utf-8") as handle:
        repo_slots = slots_from_source(handle.read())
    deployed_slots = slots_from_source(_deployed_script(token, account))
    findings.append(f"slots: {len(repo_slots)} in the repo, {len(deployed_slots)} in the Worker")
    missing, extra = slot_diff(repo_slots, deployed_slots)
    for minute, label, _day in missing:
        problems.append(f"the Worker never fires {minute} {label}")
    for minute, label, _day in extra:
        problems.append(f"the Worker fires {minute} {label}, which the repo does not have")
    if not repo_slots:
        problems.append(f"{SOURCE} has no SLOTS table: the parser or the file is wrong")

    if gh_token:
        findings.extend(_recent_ticks(gh_token, problems))
    return findings, problems


def _recent_ticks(gh_token: str, problems: list[str]) -> list[str]:
    """How long ago the watchdog last answered the alarm."""
    repo = os.getenv("GH_REPO") or "donjon1212322/github-open-source"
    response = requests.get(
        f"https://api.github.com/repos/{repo}/actions/runs",
        params={"event": "repository_dispatch", "per_page": 1},
        headers={"Authorization": f"Bearer {gh_token}",
                 "Accept": "application/vnd.github+json"},
        timeout=30,
    )
    if response.status_code != 200:
        problems.append(f"GitHub runs: HTTP {response.status_code}")
        return []
    runs = response.json().get("workflow_runs") or []
    if not runs:
        problems.append("no watchdog tick in the run history")
        return []
    last = runs[0]
    return [f"last tick: {last.get('created_at')} ({last.get('conclusion')})"]


def _cf_get(token: str, path: str, **kwargs: Any) -> Any:
    response = requests.get(f"{API}{path}", headers={"Authorization": f"Bearer {token}"},
                            timeout=30, **kwargs)
    payload = response.json() if response.content else {}
    if response.status_code != 200 or not payload.get("success", False):
        raise SystemExit(f"Cloudflare {path}: HTTP {response.status_code} {payload}")
    return payload.get("result")


def _account_id(token: str, wanted: str) -> str:
    if wanted:
        return wanted
    accounts = _cf_get(token, "/accounts") or []
    if len(accounts) != 1:
        raise SystemExit("more than one Cloudflare account: set CF_ACCOUNT_ID")
    return str(accounts[0]["id"])


def _deployed_script(token: str, account: str) -> str:
    response = requests.get(
        f"{API}/accounts/{account}/workers/scripts/{WORKER}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/javascript"},
        timeout=60,
    )
    if response.status_code != 200:
        raise SystemExit(f"Cloudflare script: HTTP {response.status_code}")
    text = response.text
    # The API answers a download with a multipart body wrapped in headers.
    marker = min([index for index in (text.find("var SLOTS"), text.find("const SLOTS"))
                  if index >= 0], default=-1)
    return text[marker:] if marker > 0 else text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check the external alarm")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)
    token = (os.getenv("CF_API_TOKEN") or "").strip()
    if not token:
        print("CF_API_TOKEN is required (Cloudflare -> My Profile -> API Tokens)",
              file=sys.stderr)
        return 2
    findings, problems = check(token, (os.getenv("CF_ACCOUNT_ID") or "").strip(),
                               (os.getenv("GH_TOKEN") or "").strip())
    if args.json:
        print(json.dumps({"ok": not problems, "findings": findings,
                          "problems": problems}, ensure_ascii=False))
    else:
        for line in findings:
            print(f"ok   {line}")
        for line in problems:
            print(f"!    {line}")
        print("alive" if not problems else "PROBLEM")
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
