"""Which code is this? A measured run is only evidence for the code that produced it."""
from __future__ import annotations

import subprocess
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]


def code_revision() -> str:
    """Short commit, with "-dirty" when tracked files changed or an application file was never committed."""
    def git(*args: str) -> str:
        try:
            return subprocess.run(["git", *args], cwd=BACKEND, capture_output=True, text=True, timeout=10).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""

    revision = git("describe", "--always", "--dirty")
    if not revision:
        return "unknown"
    untracked = git("status", "--porcelain", "--untracked-files=all", "--", "app", "scripts")
    return revision if revision.endswith("-dirty") or "??" not in untracked else f"{revision}-dirty"


# Read once at import: a server started before a later edit or commit must keep reporting what it runs.
RUNNING_REVISION = code_revision()
