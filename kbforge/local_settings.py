"""Locate per-user settings independently of application and collection files."""

import os
from pathlib import Path
import sys


def user_config_directory():
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        return (Path(local) if local else Path.home() / "AppData" / "Local") / "KBForge"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "KBForge"
    config = os.environ.get("XDG_CONFIG_HOME")
    return (Path(config) if config else Path.home() / ".config") / "kbforge"
