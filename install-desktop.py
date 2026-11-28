#!/usr/bin/env python3

import os
import shutil
import sys
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent


def main():
    if os.getuid() == 0:
        sys.exit("Run this installer as a normal user, not root.")

    required = (
        BASE / "unoq_gui.py",
        BASE / "assets/unoq-recovery.svg",
        BASE / "assets/unoq-recovery.desktop.in",
    )

    for path in required:
        if not path.is_file():
            sys.exit(f"Missing application file: {path}")

    try:
        import tkinter
    except ImportError:
        sys.exit("Missing dependency: python3-tk")

    for command in (
        "gnome-terminal",
        "script",
        "xdg-open",
    ):
        if shutil.which(command) is None:
            sys.exit(f"Missing dependency: {command}")

    directory = str(BASE)

    if any(c in directory for c in '\n\r\t"\\`$%'):
        sys.exit("Unsupported characters in application path.")

    data_home = Path(
        os.environ.get("XDG_DATA_HOME")
        or Path.home() / ".local/share"
    )

    if not data_home.is_absolute():
        sys.exit("XDG_DATA_HOME must be an absolute path.")

    applications = data_home / "applications"
    applications.mkdir(parents=True, exist_ok=True)

    destination = applications / "unoq-recovery.desktop"

    template = required[2].read_text(encoding="utf-8")
    content = template.replace("@APP_DIR@", directory)

    if "@APP_DIR@" in content:
        sys.exit("Unresolved launcher placeholder.")

    temporary = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=applications,
            suffix=".desktop",
            delete=False
        ) as output:
            temporary = Path(output.name)
            output.write(content)

        temporary.chmod(0o644)
        os.replace(temporary, destination)

    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

    print("PASS: Graphical dependencies available")
    print("PASS: Application directory configured")
    print("PASS: Desktop launcher installed")
    print("PASS: No root privileges required")
    print("Launcher:", destination)
    print("Search for UNO Q Recovery in Ubuntu Applications.")


if __name__ == "__main__":
    main()
