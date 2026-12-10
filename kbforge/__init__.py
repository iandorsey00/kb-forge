"""Local tools for the KB Forge portable documentation standard."""

from functools import lru_cache
from pathlib import Path
import re


@lru_cache(maxsize=1)
def release_version():
    try:
        changelog = (Path(__file__).resolve().parent.parent / "CHANGELOG.md").read_text(encoding="utf-8")
    except OSError:
        return "Version unavailable"
    match = re.search(r"^## (v\d+\.\d+\.\d+(?:-[\w.-]+)?)(?=\s|$)", changelog, re.MULTILINE)
    return match[1] if match else "Version unavailable"
