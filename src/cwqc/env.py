"""Load settings such as ANTHROPIC_API_KEY from a local .env file.

The first .env found in the current folder or any parent folder is read. Variables that are
already set in the environment win, so `$env:ANTHROPIC_API_KEY = ...` or `setx` still work
and a .env file never overrides them. .env is in .gitignore; copy .env.example to start.
"""
from __future__ import annotations

import os
from pathlib import Path


def find_env(start: Path | None = None) -> Path | None:
    here = (start or Path.cwd()).resolve()
    for d in (here, *here.parents):
        if (d / ".env").is_file():
            return d / ".env"
    return None


def load_env(path: Path | None = None) -> Path | None:
    """Set variables from .env that are not already set. Returns the file used, if any."""
    path = path or find_env()
    if path is None:
        return None
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        if key and key not in os.environ:
            os.environ[key] = value
    return path
