#!/usr/bin/env python3
"""Quick environment check for Instagram Reels Research Agent (macOS / Windows / Linux)."""

from __future__ import annotations

import importlib
import json
import platform
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def check_cmd(name: str) -> bool:
    return shutil.which(name) is not None


def check_chrome() -> bool:
    system = platform.system()
    if system == "Darwin":
        return Path("/Applications/Google Chrome.app").exists()
    if system == "Windows":
        for p in (
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        ):
            if Path(p).exists():
                return True
        return check_cmd("chrome")
    return any(check_cmd(x) for x in ("google-chrome", "google-chrome-stable", "chromium-browser", "chromium"))


def check_module(name: str) -> bool:
    try:
        importlib.import_module(name)
        return True
    except ImportError:
        return False


def main() -> None:
    system = platform.system()
    ig_bin = ROOT / "src" / "macos" / "ig_capture"
    report = {
        "os": f"{system} {platform.release()}",
        "python": platform.python_version(),
        "google_chrome_found": check_chrome(),
        "ffmpeg_found": check_cmd("ffmpeg"),
        "tesseract_found_optional": check_cmd("tesseract"),
        "config_yaml_exists": (ROOT / "config.yaml").exists(),
        "criteria_md_exists": (ROOT / "criteria.md").exists(),
        "python_packages": {
            "openpyxl": check_module("openpyxl"),
            "yaml": check_module("yaml"),
            "PIL": check_module("PIL"),
            "websocket": check_module("websocket"),
            "pytesseract_optional": check_module("pytesseract"),
        },
        "recommended_backend": "native" if system == "Darwin" and ig_bin.exists() else "cdp",
    }
    if system == "Darwin":
        report["macos_ig_capture_built"] = ig_bin.exists()
        if ig_bin.exists():
            res = subprocess.run([str(ig_bin), "list-windows"], capture_output=True, text=True, timeout=10)
            report["macos_screen_recording_ok"] = res.returncode == 0
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
