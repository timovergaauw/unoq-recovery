#!/usr/bin/env python3
"""Acquire and authorize locally stored UNO Q firmware."""

import argparse
import contextlib
import datetime
import fcntl
import json
import os
import pathlib
import stat
import shutil
import subprocess
import sys
import tempfile

from unoq_firmware import (
    VERSION,
    ARCHIVE_SHA256,
    URL,
    download,
)

from unoq_extract import (
    CACHE,
    COMPONENTS,
    check_cache,
    extract,
)

RECORDS = CACHE.parent / "licence-records"
LICENCE_SHA256 = COMPONENTS["LICENSE"][1]
PROGRAMMER_SHA256 = COMPONENTS["prog_firehose_ddr.elf"][1]

EXPECTED = {
    "board": "Arduino UNO Q",
    "version": VERSION,
    "archive_sha256": ARCHIVE_SHA256,
    "licence_sha256": LICENCE_SHA256,
    "programmer_sha256": PROGRAMMER_SHA256,
    "official_source": URL,
    "accepted": True,
}


class LicenceDeclined(RuntimeError):
    """The user explicitly declined licence acceptance."""


def private_directory(path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)

    st = path.lstat()

    if (
        not stat.S_ISDIR(st.st_mode)
        or st.st_uid != os.getuid()
        or st.st_mode & 0o077
    ):
        raise RuntimeError(
            f"Unsafe private directory: {path}"
        )


def acceptance(directory):
    record = RECORDS / f"{VERSION}.json"

    if record.exists() or record.is_symlink():
        st = record.lstat()

        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_uid != os.getuid()
            or st.st_mode & 0o077
        ):
            raise RuntimeError(
                "Unsafe licence acceptance record"
            )

        data = json.loads(record.read_text())

        if not isinstance(data, dict):
            raise RuntimeError("Invalid licence record")

        if all(
            data.get(key) == value
            for key, value in EXPECTED.items()
        ) and data.get("accepted") is True and isinstance(
            data.get("accepted_utc"), str
        ) and data["accepted_utc"].strip():
            print("PASS: Existing licence acceptance")
            return

        raise RuntimeError(
            "Licence acceptance record mismatch"
        )

    print("\n=== Original Qualcomm licence ===\n")

    print(
        (directory / "LICENSE").read_text(
            encoding="ascii"
        )
    )

    print("\n=== Licence acceptance ===")
    print("Board: Arduino UNO Q")
    print("Firmware version:", VERSION)
    print("Source:", URL)
    print("Licence SHA-256:", LICENCE_SHA256)
    print("Original firmware is not distributed with this tool.")
    print("If you decline, the active extracted cache is removed.")
    print("The verified archive is retained to avoid another download.")
    print("Previously preserved incomplete caches are not removed.")
    print("Accept only if you agree to the original terms.")

    try:
        with open("/dev/tty", "r") as terminal_in, \
             open("/dev/tty", "w") as terminal_out:
            terminal_out.write(
                "\nType ACCEPT to accept or DECLINE to refuse: "
            )
            terminal_out.flush()
            answer = terminal_in.readline().strip()
    except OSError as exc:
        raise RuntimeError(
            "Interactive licence acceptance required"
        ) from exc

    if answer == "DECLINE":
        raise LicenceDeclined("Licence explicitly declined")

    if answer != "ACCEPT":
        raise RuntimeError(
            "Licence not accepted; no programmer authorized"
        )

    data = dict(EXPECTED)

    data["accepted_utc"] = (
        datetime.datetime.now(
            datetime.timezone.utc
        ).isoformat()
    )

    temporary = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=RECORDS,
            prefix=".acceptance-",
            delete=False,
        ) as output:

            temporary = pathlib.Path(output.name)

            json.dump(data, output, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())

        os.link(temporary, record)

        fd = os.open(RECORDS, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

    print("PASS: Licence acceptance recorded locally")


def acquire(archive=None):
    private_directory(CACHE.parent)
    private_directory(CACHE)
    private_directory(RECORDS)

    lock = CACHE.parent / ".firmware-acquisition.lock"

    fd = os.open(
        lock,
        os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
        0o600,
    )

    with os.fdopen(fd, "r+") as handle:
        st = os.fstat(handle.fileno())

        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_uid != os.getuid()
            or st.st_mode & 0o077
        ):
            raise RuntimeError("Unsafe acquisition lock")

        fcntl.flock(handle, fcntl.LOCK_EX)

        directory = CACHE / VERSION

        from unoq_extract import recover_incomplete_cache

        recover_incomplete_cache(directory)

        if directory.exists() or directory.is_symlink():
            print("Checking existing local firmware")
            check_cache(directory)
        else:
            if archive is None:
                archive = download()
            else:
                archive = pathlib.Path(archive).expanduser()

            directory = extract(archive)

        try:
            acceptance(directory)
        except LicenceDeclined:
            if directory != CACHE / VERSION:
                raise RuntimeError(
                    "Unexpected firmware cache location"
                )

            check_cache(directory)
            shutil.rmtree(directory)

            fd = os.open(CACHE, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

            print("Active extracted firmware cache removed.")
            print("Verified archive retained.")
            raise

        check_cache(directory)

        return directory / "prog_firehose_ddr.elf"


def main():
    os.umask(0o077)

    if os.geteuid() == 0:
        raise RuntimeError(
            "Run as the normal user, not root"
        )

    parser = argparse.ArgumentParser(
        description="Automatic UNO Q firmware acquisition"
    )

    parser.add_argument(
        "--archive",
        type=pathlib.Path,
        help="Optional existing official archive",
    )

    args = parser.parse_args()

    # Keep stdout exclusively for the programmer path.
    # All progress and licence text goes to stderr.
    with contextlib.redirect_stdout(sys.stderr):
        programmer = acquire(args.archive)

    print(programmer)


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        RuntimeError,
        ValueError,
        subprocess.CalledProcessError,
    ) as exc:
        raise SystemExit(f"ERROR: {exc}")
