"""Locate bundled data files whether running from source or from a frozen build."""
import sys
from pathlib import Path


def bundle_root() -> Path:
    if getattr(sys, "frozen", False):
        # PyInstaller unpacks data files under _MEIPASS (onedir: the _internal folder).
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def resource(*parts: str) -> Path:
    return bundle_root().joinpath(*parts)
