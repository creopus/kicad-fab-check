"""Where KiCad 10's programs are, on Windows, macOS and Linux.

kicad-fab-check needs KiCad 10's kicad-cli to export a board's fabrication files and, for the review folder, KiCad's
Gerber viewer, GerbView. Each can be named with an environment variable; otherwise the usual install places are
tried, then the PATH.

  KICAD_CLI   KiCad 10's kicad-cli
  GERBVIEW    KiCad 10's GerbView

Usage: python -I lib/kicad_paths.py   (prints what it finds)
"""
import os
import shutil
import sys

WINDOWS = sys.platform.startswith("win")
MACOS = sys.platform == "darwin"


def _first(*paths):
    for p in paths:
        if p and os.path.exists(p):
            return p
    return None


def kicad_cli():
    """KiCad 10's kicad-cli (a bare name, left to the PATH, when no install is found)"""
    return (os.environ.get("KICAD_CLI")
            or _first(r"C:\Program Files\KiCad\10.0\bin\kicad-cli.exe" if WINDOWS else None,
                      "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli" if MACOS else None)
            or shutil.which("kicad-cli") or "kicad-cli")


def gerbview():
    """KiCad 10's GerbView"""
    return (os.environ.get("GERBVIEW")
            or _first(os.path.join(os.path.dirname(kicad_cli()), "gerbview.exe") if WINDOWS else None,
                      "/Applications/KiCad/GerbView.app/Contents/MacOS/gerbview" if MACOS else None)
            or shutil.which("gerbview") or "gerbview")


if __name__ == "__main__":
    for name, fn in (("KiCad 10 kicad-cli", kicad_cli), ("GerbView", gerbview)):
        print(f"{name:20} {fn()}")
