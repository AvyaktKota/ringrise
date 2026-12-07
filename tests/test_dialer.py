"""
End-to-end tests for the wake-call rules in dial.py.

Each test runs the real dialer loop against a fake LiveKit and a fake clock,
so a whole morning (retries, call-backs, the daily cap) plays out in
milliseconds. A "script" describes one call from the phone's side:

    [(seconds_into_call, phone_still_in_room, outcome_file_or_None, extra), ...]

The last entry whose time has passed is the current state of that call.
"""

from __future__ import annotations

import asyncio
import json
import types
from datetime import datetime, timedelta

import pytest

import dial


class FakeMorning:
    """A fake LiveKit + GitHub + clock wired into dial.py."""

    def __init__(self, monkeypatch, tmp_path, scripts, already=(), start_hour=8):
        self.scripts = scripts
        self.calls: list[tuple[float, dict]] = []  # (minute placed, dispatch metadata)
        self.rooms: dict[str, tuple[float, list]] = {}
        self.now = 0.0  # fake seconds since the job started

        base = datetime.now(dial.TZ).replace(hour=start_hour, minute=0, second=0, microsecond=0)
        calls_dir = tmp_path / "calls"
        calls_dir.mkdir()
        for i, outcome in enumerate(already):
            (calls_dir / f"wake-{base:%Y%m%d}-07{i:02d}00.json").write_text(json.dumps({"outcome": outcome}))

        morning = self

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return base + timedelta(seconds=morning.now)

        async def sleep(seconds):
            morning.now += seconds
            await asyncio.sleep(0)

        monkeypatch.setattr(dial, "datetime", Clock)
        monkeypatch.setattr(dial, "asyncio", types.SimpleNamespace(sleep=sleep, run=asyncio.run))
        fake_time = types.SimpleNamespace(monotonic=lambda: morning.now, time=lambda: morning.now)
        monkeypatch.setattr(dial, "time", fake_time)
        monkeypatch.setattr(dial, "todays_calls", lambda: dial.__dict__["_real_todays_calls"](calls_dir))
        monkeypatch.setattr(dial.api, "LiveKitAPI", self._livekit)
        monkeypatch.setattr(dial, "read_outcome", self._read_outcome)
        monkeypatch.setattr(dial, "CALL_HOURS", "0-24")
        monkeypatch.delenv("CALLS_ENABLED", raising=False)
        monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)  # keep CI summaries clean

    # ---- the fake services
    def _state(self, room):
        started, script = self.rooms[room]
        elapsed = self.now - started
        return [step for step in script if step[0] <= elapsed][-1]

    def _livekit(self):
        morning = self

        class Sip:
            async def list_outbound_trunk(self, _req):
                trunk = types.SimpleNamespace(name=dial.TRUNK_NAME, sip_trunk_id="ST_test")
                return types.SimpleNamespace(items=[trunk])

        class Dispatch:
            async def create_dispatch(self, req):
                script = morning.scripts[min(len(morning.calls), len(morning.scripts) - 1)]
                morning.calls.append((morning.now / 60, json.loads(req.metadata)))
                morning.rooms[req.room] = (morning.now, script)

        class Room:
            async def list_participants(self, req):
                if morning._state(req.room)[1]:
                    return types.SimpleNamespace(participants=[types.SimpleNamespace(identity=dial.CALLER_IDENTITY)])
                raise RuntimeError("room not found")

        return types.SimpleNamespace(sip=Sip(), agent_dispatch=Dispatch(), room=Room(), aclose=_noop)

    async def _read_outcome(self, _http, room):
        step = self._state(room)
        if step[2] is None:
            return None
        return {"outcome": step[2], **(step[3] if len(step) > 3 else {})}

    # ---- results
    def run(self, **kwargs) -> int:
        return asyncio.run(dial.run(**kwargs))

    @property
    def minutes(self) -> list[int]:
        return [round(m) for m, _ in self.calls]


async def _noop():
    return None


dial._real_todays_calls = dial.todays_calls

AWAKE = [(0, True, None), (120, False, "awake")]
NO_ANSWER = [(0, True, None), (30, False, None), (35, False, "no_answer")]


@pytest.fixture
def morning(monkeypatch, tmp_path):
    def make(scripts, **kwargs):
        return FakeMorning(monkeypatch, tmp_path, scripts, **kwargs)

    return make


def test_awake_on_first_call_means_one_call(morning):
    m = morning([AWAKE])
    assert m.run() == 0
    assert m.minutes == [0]


def test_never_picks_up_stops_after_three_calls(morning):
    m = morning([NO_ANSWER])
    m.run()
    assert len(m.calls) == dial.CFG.max_calls_per_day == 3
    assert m.minutes == [0, 11, 22]  # retry_minutes apart, plus each call's ringing time
    assert [meta["attempt"] for _, meta in m.calls] == [1, 2, 3]


def test_call_me_back_waits_an_hour(morning):
    callback = [(0, True, None), (60, False, "callback", {"callback_minutes": 60})]
    m = morning([callback, AWAKE])
    m.run()
    assert len(m.calls) == 2
    assert 60 <= m.minutes[1] <= 62


@pytest.mark.parametrize("outcome", sorted(dial.DONE_FOR_DAY))
def test_done_outcomes_end_the_day(morning, outcome):
    m = morning([[(0, True, None), (20, False, outcome)]])
    m.run()
    assert len(m.calls) == 1


def test_mumbling_counts_as_asleep_and_retries(morning):
    m = morning([[(0, True, None), (200, False, "asleep")], AWAKE])
    m.run()
    assert len(m.calls) == 2


def test_stale_failed_file_mid_call_does_not_redial(morning):
    """Regression for the Dec 4 bug: a duplicate agent wrote "failed" while the
    real call was still going, and the dialer called again every few minutes."""
    script = [(0, True, None), (45, True, "failed"), (240, False, "failed"), (250, False, "awake")]
    m = morning([script])
    m.run()
    assert len(m.calls) == 1


def test_daily_cap_counts_earlier_runs(morning):
    m = morning([AWAKE], already=("no_answer", "voicemail", "asleep"))
    m.run()
    assert m.calls == []


def test_backup_skips_when_a_call_already_went_out(morning):
    m = morning([AWAKE], already=("awake",))
    m.run(backup=True)
    assert m.calls == []


def test_late_backup_does_not_call(morning):
    m = morning([AWAKE], start_hour=15)  # GitHub's scheduler ran hours late
    m.run(backup=True)
    assert m.calls == []


def test_agent_crash_is_a_failed_call_not_a_hang(morning):
    m = morning([[(0, False, None)]])
    assert m.run() == 0
    assert len(m.calls) == 3


def test_off_switch(morning, monkeypatch):
    m = morning([AWAKE])
    monkeypatch.setenv("CALLS_ENABLED", "false")
    m.run()
    assert m.calls == []


def test_test_call_never_retries(morning):
    m = morning([NO_ANSWER])
    m.run(test=True)
    assert len(m.calls) == 1
    assert m.calls[0][1]["test"] is True
