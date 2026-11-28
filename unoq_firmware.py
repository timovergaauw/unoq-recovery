#!/usr/bin/env python3
"""Official Arduino UNO Q firmware acquisition."""

import argparse
import hashlib
import os
import pathlib
import tempfile
import urllib.request

VERSION = "20261109-806"

FILENAME = (
    f"arduino-unoq-debian-image-{VERSION}.tar.zst"
)

URL = (
    "https://downloads.arduino.cc/debian-im/"
    f"Stable/{VERSION}/{FILENAME}"
)

ARCHIVE_SHA256 = (
    "c2e5d7c889582215b329d35545e5b98ac"
    "df93491afb722bd38e17c1d87e2c083"
)

ARCHIVE_BYTES = 2800424443

CACHE = (
    pathlib.Path.home()
    / ".local/share/unoq-recovery/official-images"
    / VERSION
)


def verify(path):
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("Invalid archive file")

    if path.stat().st_size != ARCHIVE_BYTES:
        raise RuntimeError("Archive size mismatch")

    digest = hashlib.sha256()

    with path.open("rb") as source:
        for block in iter(
            lambda: source.read(8 * 1024 * 1024), b""
        ):
            digest.update(block)

    if digest.hexdigest() != ARCHIVE_SHA256:
        raise RuntimeError("Archive SHA-256 mismatch")

    print("PASS: Official archive size and SHA-256")
    return path


def download():
    CACHE.mkdir(parents=True, exist_ok=True, mode=0o700)

    if CACHE.is_symlink() or not CACHE.is_dir():
        raise RuntimeError("Invalid archive cache directory")

    st = CACHE.stat()

    if st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise RuntimeError("Unsafe archive cache directory")

    target = CACHE / FILENAME

    if target.exists() or target.is_symlink():
        print("Checking existing cached archive")
        return verify(target)

    temporary = None

    try:
        with tempfile.NamedTemporaryFile(
            dir=CACHE,
            prefix=".download-",
            delete=False,
        ) as output:

            temporary = pathlib.Path(output.name)

            print(f"Downloading: {URL}")

            received = 0

            with urllib.request.urlopen(
                URL, timeout=60
            ) as response:

                while True:
                    block = response.read(1024 * 1024)

                    if not block:
                        break

                    received += len(block)

                    if received > ARCHIVE_BYTES:
                        raise RuntimeError(
                            "Download exceeds expected size"
                        )

                    output.write(block)

                    print(
                        f"\rDownload: "
                        f"{received / ARCHIVE_BYTES:.1%}",
                        end="",
                        flush=True,
                    )

            output.flush()
            os.fsync(output.fileno())

        print()
        verify(temporary)

        try:
            os.link(temporary, target)
        except FileExistsError:
            return verify(target)

        fd = os.open(CACHE, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

        return target

    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main():
    os.umask(0o077)

    parser = argparse.ArgumentParser(
        description="Arduino UNO Q official firmware acquisition"
    )

    group = parser.add_mutually_exclusive_group(
        required=True
    )

    group.add_argument("--info", action="store_true")
    group.add_argument("--archive", type=pathlib.Path)
    group.add_argument("--download", action="store_true")

    args = parser.parse_args()

    if args.info:
        print("Board: Arduino UNO Q")
        print("Version:", VERSION)
        print("URL:", URL)
        print("Expected bytes:", ARCHIVE_BYTES)
        print("SHA-256:", ARCHIVE_SHA256)
        print("Cache:", CACHE)
        return

    if args.archive:
        archive = verify(args.archive.expanduser())
    else:
        archive = download()

    print("Verified archive:", archive)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError) as exc:
        raise SystemExit(f"ERROR: {exc}")
