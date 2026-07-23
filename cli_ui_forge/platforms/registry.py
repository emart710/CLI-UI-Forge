from __future__ import annotations

import sys
from pathlib import Path

from .android_companion import AndroidCompanionAdapter
from .base import PlatformAdapter
from .ios_companion import IOSCompanionAdapter
from .linux import LinuxPlatformAdapter
from .macos import MacOSPlatformAdapter
from .windows import WindowsPlatformAdapter


def platform_adapters() -> dict[str, PlatformAdapter]:
    return {
        "macos": MacOSPlatformAdapter(),
        "windows": WindowsPlatformAdapter(),
        "linux": LinuxPlatformAdapter(),
        "ios": IOSCompanionAdapter(),
        "ipados": IOSCompanionAdapter(),
        "android": AndroidCompanionAdapter(),
        "android_local_lite": AndroidCompanionAdapter(),
    }


def current_platform_adapter() -> PlatformAdapter:
    if sys.platform == "darwin":
        return MacOSPlatformAdapter()
    if sys.platform.startswith("linux"):
        return LinuxPlatformAdapter()
    if sys.platform.startswith("win"):
        return WindowsPlatformAdapter()
    return PlatformAdapter()


def current_platform_report(current_data_dir: str | Path) -> dict[str, object]:
    return current_platform_adapter().report(current_data_dir=Path(current_data_dir)).to_dict()
