"""Application version reported by health/readiness and used in image labels."""
from __future__ import annotations

import os
from pathlib import Path


def get_version() -> str:
    env = os.environ.get("APP_VERSION")
    if env and env.strip():
        return env.strip()
    candidates = [
        Path(__file__).with_name("VERSION"),
        Path(__file__).resolve().parent.parent / "VERSION",
        Path.cwd() / "VERSION",
    ]
    for path in candidates:
        try:
            if path.is_file():
                value = path.read_text(encoding="utf-8").strip()
                if value:
                    return value
        except OSError:
            continue
    return "0.0.0+unknown"