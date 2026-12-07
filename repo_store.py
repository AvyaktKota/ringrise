"""
Read and write files in this GitHub repo from anywhere.

On LiveKit Cloud the agent has no copy of the repo, so it reads brief.md and
saves transcripts through the GitHub API, using a fine-grained token
(REPO_TOKEN) that can only touch this one repo. Without a token (local runs),
it falls back to the files on disk.
"""

from __future__ import annotations

import base64
import logging
import os
from pathlib import Path

import aiohttp

log = logging.getLogger("ringrise")
ROOT = Path(__file__).resolve().parent
REPO = os.getenv("GITHUB_REPO") or ""  # owner/name; the Deploy agent workflow sets it
API = f"https://api.github.com/repos/{REPO}/contents"


def _token() -> str:
    return (os.getenv("REPO_TOKEN") or "") if REPO else ""


def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {_token()}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


async def read_text(path: str) -> str | None:
    """Return the file's text, or None if it doesn't exist or can't be read."""
    if not _token():
        p = ROOT / path
        return p.read_text(encoding="utf-8") if p.exists() else None
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as http:
            async with http.get(f"{API}/{path}", headers=_headers(), params={"ref": "main"}) as r:
                if r.status == 404:
                    return None
                r.raise_for_status()
                data = await r.json()
                return base64.b64decode(data["content"]).decode("utf-8")
    except Exception:
        log.exception("could not read %s from GitHub", path)
        return None


async def write_text(path: str, text: str, message: str) -> bool:
    """Create or replace a file on main. Returns True on success."""
    if not _token():
        p = ROOT / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return True
    body = {
        "message": message,
        "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
        "branch": "main",
        "committer": {"name": "ringrise", "email": "41898282+github-actions[bot]@users.noreply.github.com"},
    }
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as http:
            for _ in range(3):  # retry if someone else committed in between
                async with http.get(f"{API}/{path}", headers=_headers(), params={"ref": "main"}) as r:
                    if r.status == 200:
                        body["sha"] = (await r.json())["sha"]
                async with http.put(f"{API}/{path}", headers=_headers(), json=body) as r:
                    if r.status in (200, 201):
                        return True
                    if r.status not in (409, 422):
                        log.error("GitHub write %s failed: %s %s", path, r.status, (await r.text())[:200])
                        return False
    except Exception:
        log.exception("could not write %s to GitHub", path)
    return False
