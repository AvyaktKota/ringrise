"""Loads config.toml (personal, non-secret settings) for the agent and the dialer."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

CONFIG_PATH = Path(__file__).resolve().parent / "config.toml"


@dataclass(frozen=True)
class Settings:
    name: str = "there"
    pronouns: str = "they/them"
    about: str = "a busy person"
    timezone: str = "America/Los_Angeles"
    max_calls_per_day: int = 3
    retry_minutes: int = 10
    callback_minutes: int = 60
    backup_latest_hour: int = 10
    keyterms: list[str] = field(default_factory=list)
    hints: str = ""
    assistant_name: str = "Claude"
    ai_intro: bool = True

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


def load(path: Path = CONFIG_PATH) -> Settings:
    if not path.exists():
        return Settings()
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    you, wake, speech = raw.get("you", {}), raw.get("wake_call", {}), raw.get("speech", {})
    assistant = raw.get("assistant", {})
    return Settings(
        name=str(you.get("name") or "there"),
        pronouns=str(you.get("pronouns") or "they/them"),
        about=str(you.get("about") or "a busy person"),
        timezone=str(you.get("timezone") or "America/Los_Angeles"),
        max_calls_per_day=max(1, min(int(wake.get("max_calls_per_day", 3)), 6)),
        retry_minutes=max(2, int(wake.get("retry_minutes", 10))),
        callback_minutes=max(5, int(wake.get("callback_minutes", 60))),
        backup_latest_hour=int(wake.get("backup_latest_hour", 10)),
        keyterms=[str(k) for k in speech.get("keyterms", [])][:100],
        hints=str(speech.get("hints") or "").strip(),
        assistant_name=str(assistant.get("name") or "Claude").strip(),
        ai_intro=bool(assistant.get("introduce_as_ai", True)),
    )


SETTINGS = load()
