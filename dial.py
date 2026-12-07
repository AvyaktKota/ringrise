"""
The dialer: asks the agent on LiveKit Cloud to phone MY_PHONE, then follows
the wake-call rules in config.toml.

    python dial.py              # the morning wake call
    python dial.py --backup     # GitHub's backup schedule (skips if a call already went out)
    python dial.py --test       # one test call, any time; doesn't count toward the day

Rules (config.toml [wake_call]):
  - At most max_calls_per_day wake calls in a day, counted from calls/ in this
    repo, so a backup or repeat run can never add more.
  - Missed call (no answer, voicemail, mumbling, error): try again after
    retry_minutes.
  - "Call me back": try again after callback_minutes (or the time you asked for).
  - Awake, "stop calling", declined, hung up on, or wrong person: done for the day.

The agent saves each call's result to calls/<room>.json. The dialer only
trusts that file once the phone has left the call, so a stray early write
can't make it dial you again mid-conversation.

Off switch: set the repo variable CALLS_ENABLED to false.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import aiohttp
from livekit import api

from settings import SETTINGS as CFG

TZ = CFG.tz
ROOT = Path(__file__).resolve().parent
AGENT_NAME = "ringrise"
TRUNK_NAME = "telnyx-out"
CALLER_IDENTITY = "phone"  # must match agent.py
DONE_FOR_DAY = {"awake", "stopped", "declined", "hung_up", "wrong_person", "blocked"}
CALL_TIMEOUT = 16 * 60  # cold start + ringing + a 10-minute call, with room to spare
CALL_HOURS = os.getenv("CALL_HOURS") or "0-24"  # repo variable; e.g. 6-23 for quiet nights
REPO = os.getenv("GITHUB_REPOSITORY") or ""


def within_call_hours(now: datetime | None = None) -> bool:
    try:
        start, end = (int(x) for x in CALL_HOURS.split("-"))
    except ValueError:
        start, end = 0, 24
    hour = (now or datetime.now(TZ)).hour
    return start <= hour < end if start <= end else (hour >= start or hour < end)


def log(msg: str) -> None:
    print(f"[dialer {datetime.now(TZ):%H:%M:%S}] {msg}", flush=True)


def todays_calls(calls_dir: Path = ROOT / "calls") -> list[str]:
    """Outcomes of today's wake calls, from the repo checkout (oldest first)."""
    today = datetime.now(TZ).strftime("%Y%m%d")
    outcomes = []
    for f in sorted(calls_dir.glob(f"wake-{today}-*.json")):
        try:
            outcomes.append(json.loads(f.read_text(encoding="utf-8")).get("outcome") or "unknown")
        except (OSError, json.JSONDecodeError):
            outcomes.append("unknown")
    return outcomes


def next_step(outcome: str, data: dict, calls_made: int) -> tuple[str, int]:
    """Decide what happens after a call: ("stop", 0) or ("wait", seconds)."""
    if outcome in DONE_FOR_DAY:
        return "stop", 0
    if calls_made >= CFG.max_calls_per_day:
        return "stop", 0
    if outcome == "callback":
        minutes = int(data.get("callback_minutes") or CFG.callback_minutes)
        return "wait", max(5, minutes) * 60
    return "wait", CFG.retry_minutes * 60


async def find_trunk(lk: api.LiveKitAPI) -> str:
    res = await lk.sip.list_outbound_trunk(api.ListSIPOutboundTrunkRequest())
    for t in res.items:
        if t.name == TRUNK_NAME:
            return t.sip_trunk_id
    raise RuntimeError(f"no LiveKit outbound trunk named {TRUNK_NAME}; run 'Phone setup (one time)' first")


async def read_outcome(http: aiohttp.ClientSession, room: str) -> dict | None:
    url = f"https://api.github.com/repos/{REPO}/contents/calls/{room}.json"
    headers = {"Accept": "application/vnd.github+json", "Cache-Control": "no-cache"}
    if os.getenv("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    async with http.get(url, headers=headers, params={"ref": "main", "t": str(time.time())}) as r:
        if r.status != 200:
            return None
        data = await r.json()
        return json.loads(base64.b64decode(data["content"]))


async def phone_in_call(lk: api.LiveKitAPI, room: str) -> bool:
    """True while the phone line is still in the call room (ringing or talking)."""
    try:
        res = await lk.room.list_participants(api.ListParticipantsRequest(room=room))
    except Exception:
        return False  # room gone
    return any(p.identity == CALLER_IDENTITY for p in res.participants)


async def wait_for_outcome(lk: api.LiveKitAPI, room: str, poll: float = 5) -> dict:
    """Wait until the call is really over, then return its saved result."""
    start = time.monotonic()
    quiet_since: float | None = None  # when the phone was last seen gone
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as http:
        while time.monotonic() - start < CALL_TIMEOUT:
            await asyncio.sleep(poll)
            if await phone_in_call(lk, room):
                quiet_since = None
                continue
            quiet_since = quiet_since or time.monotonic()
            try:
                out = await read_outcome(http, room)
            except Exception as e:  # GitHub hiccup: keep waiting
                log(f"(outcome check failed: {e})")
                out = None
            # The phone is gone. Give the agent a few seconds to save its final
            # result (an early write could be stale), then trust the file.
            if out is not None and time.monotonic() - quiet_since >= 3 * poll:
                return out
            # No file long after the phone left (or never joined): the call failed.
            if out is None and time.monotonic() - start > 120 and time.monotonic() - quiet_since > 60:
                return {"outcome": "failed"}
    return {"outcome": "timeout"}


def write_summary(results: list[str]) -> None:
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if not path:
        return
    lines = ["### Wake call", "", "| Try | Outcome |", "| --- | --- |"]
    lines += [f"| {i} | {o} |" for i, o in enumerate(results, 1)]
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


async def place_call(lk: api.LiveKitAPI, trunk: str, attempt: int, test: bool) -> dict:
    room = f"{'test' if test else 'wake'}-{datetime.now(TZ):%Y%m%d-%H%M%S}"
    meta = {
        "mode": "wake",
        "trunk": trunk,
        "test": test,
        "attempt": attempt,
        "max_calls": 1 if test else CFG.max_calls_per_day,
        "retry_minutes": CFG.retry_minutes,
    }
    await lk.agent_dispatch.create_dispatch(
        api.CreateAgentDispatchRequest(agent_name=AGENT_NAME, room=room, metadata=json.dumps(meta))
    )
    log(f"Call {attempt}: asked the agent to dial ({room}).")
    return await wait_for_outcome(lk, room)


def calls_enabled() -> bool:
    return os.getenv("CALLS_ENABLED", "true").strip().lower() != "false"


async def run(test: bool = False, backup: bool = False) -> int:
    if not calls_enabled():
        log("CALLS_ENABLED is false, so no call.")
        return 0
    if not within_call_hours():
        log(f"Outside CALL_HOURS ({CALL_HOURS}), so no call.")
        return 0

    already = [] if test else todays_calls()
    if backup:
        if already:
            log("Backup run: today's wake call already went out, so nothing to do.")
            return 0
        if datetime.now(TZ).hour >= CFG.backup_latest_hour:
            log(f"Backup run started after {CFG.backup_latest_hour}:00, too late for a wake call.")
            return 0
    if any(o in DONE_FOR_DAY for o in already):
        log("Already done for today.")
        return 0
    if len(already) >= CFG.max_calls_per_day:
        log(f"Already made {len(already)} wake calls today, the daily limit.")
        return 0

    results: list[str] = []
    calls_made = len(already)
    lk = api.LiveKitAPI()
    try:
        trunk = await find_trunk(lk)
        while True:
            calls_made += 1
            data = await place_call(lk, trunk, calls_made, test)
            outcome = data.get("outcome", "unknown")
            results.append(outcome)
            log(f"Call {calls_made}: {outcome}.")
            if test:
                break
            step, wait = next_step(outcome, data, calls_made)
            if step == "stop":
                if outcome not in DONE_FOR_DAY:
                    log(f"That was call {calls_made} of {CFG.max_calls_per_day}. No more calls today.")
                break
            log(f"Next call in {wait // 60} minutes.")
            await asyncio.sleep(wait)
    finally:
        await lk.aclose()
        write_summary(results)
    return 0  # a missed wake call isn't an error, so GitHub sends no failure email


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--test", action="store_true", help="one test call that doesn't count toward the day")
    p.add_argument("--backup", action="store_true", help="backup schedule: skip if a call already went out")
    p.add_argument("--tries", type=int, help=argparse.SUPPRESS)  # old workflows; rules come from config.toml
    p.add_argument("--gap", type=int, help=argparse.SUPPRESS)
    args = p.parse_args()
    sys.exit(asyncio.run(run(test=args.test, backup=args.backup)))


if __name__ == "__main__":
    main()
