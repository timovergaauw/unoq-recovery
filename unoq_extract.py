#!/usr/bin/env python3
"""Extract verified UNO Q firmware into a private local cache."""

import argparse
import hashlib
import os
import pathlib
import shutil
import subprocess
import tempfile

from unoq_firmware import VERSION, verify

CACHE = (
    pathlib.Path.home()
    / ".local/share/unoq-recovery/firmware-cache"
)

PREFIX = f"arduino-unoq-debian-image-{VERSION}/flash"

COMPONENTS = {
    "prog_firehose_ddr.elf": (
        601524,
        "18e7dff91606df48c7fccb436eb42b5df880cd14956995ef06da73eabfc3959f",
    ),
    "LICENSE": (
        14167,
        "7ee95495ffbbe82e2e1dfa87d3ffeff676479e7b4bb75cc605885a421bba9be4",
    ),
    "contents.xml": (
        6972,
        "c839dc896d7b3dd871ba66ca778c08e9796089c73ccf2ce0a4187a954c6284fe",
    ),
}


def check_component(path, name):
    size, expected = COMPONENTS[name]

    if path.is_symlink() or not path.is_file():
        raise RuntimeError(f"Invalid component: {name}")

    if path.stat().st_size != size:
        raise RuntimeError(f"Size mismatch: {name}")

    actual = hashlib.sha256(path.read_bytes()).hexdigest()

    if actual != expected:
        raise RuntimeError(f"SHA-256 mismatch: {name}")

    print(f"PASS: {name} ({size} bytes)")


def check_cache(directory):
    if directory.is_symlink() or not directory.is_dir():
        raise RuntimeError("Invalid firmware cache directory")

    if directory.stat().st_uid != os.getuid():
        raise RuntimeError("Incorrect cache ownership")

    if directory.stat().st_mode & 0o077:
        raise RuntimeError("Cache directory is not private")

    if {p.name for p in directory.iterdir()} != set(COMPONENTS):
        raise RuntimeError("Unexpected cache contents")

    for name in COMPONENTS:
        path = directory / name
        check_component(path, name)

        if path.stat().st_uid != os.getuid():
            raise RuntimeError(f"Incorrect ownership: {name}")

        if path.stat().st_mode & 0o077:
            raise RuntimeError(f"Non-private file: {name}")



def recover_incomplete_cache(directory):
    if not directory.exists() and not directory.is_symlink():
        return False

    if directory.is_symlink() or not directory.is_dir():
        raise RuntimeError("Invalid firmware cache directory")

    st = directory.stat()

    if st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise RuntimeError("Unsafe firmware cache directory")

    names = {p.name for p in directory.iterdir()}

    if not names.issubset(COMPONENTS):
        raise RuntimeError("Unexpected cache contents")

    if names == set(COMPONENTS):
        check_cache(directory)
        return False

    for name in names:
        path = directory / name
        check_component(path, name)

        st = path.stat()

        if st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise RuntimeError(f"Unsafe cached component: {name}")

    quarantine = pathlib.Path(
        tempfile.mkdtemp(
            prefix=".incomplete-cache-",
            dir=directory.parent,
        )
    )

    # Preserve incomplete material instead of deleting it.
    directory.rename(quarantine / directory.name)

    print(f"Preserved incomplete cache: {quarantine}")

    return True


def extract(archive):
    archive = verify(archive)

    CACHE.mkdir(parents=True, exist_ok=True, mode=0o700)

    if CACHE.is_symlink():
        raise RuntimeError("Symlinked cache refused")

    if CACHE.stat().st_uid != os.getuid():
        raise RuntimeError("Incorrect cache ownership")

    if CACHE.stat().st_mode & 0o077:
        raise RuntimeError("Cache is not private")

    target = CACHE / VERSION

    if target.exists() or target.is_symlink():
        print("Checking existing firmware cache")
        check_cache(target)
        return target

    staging = pathlib.Path(
        tempfile.mkdtemp(prefix=".extract-", dir=CACHE)
    )

    try:
        for name in COMPONENTS:
            path = staging / name

            print(f"Extracting: {name}", flush=True)

            with path.open("xb") as output:
                subprocess.run(
                    [
                        "tar", "--zstd", "-xOf",
                        str(archive),
                        f"{PREFIX}/{name}",
                    ],
                    stdout=output,
                    check=True,
                )

                output.flush()
                os.fsync(output.fileno())

            check_component(path, name)

        check_cache(staging)

        # Publish only after every component is verified.
        # Staging and target reside on the same filesystem.
        if target.exists() or target.is_symlink():
            check_cache(target)
            return target

        staging.rename(target)

        # Persist the directory publication.
        fd = os.open(CACHE, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

        check_cache(target)
        return target

    finally:
        if staging.exists():
            shutil.rmtree(staging)


def main():
    os.umask(0o077)

    parser = argparse.ArgumentParser(
        description="Verified UNO Q firmware extraction"
    )

    parser.add_argument(
        "--archive",
        required=True,
        type=pathlib.Path,
    )

    args = parser.parse_args()

    directory = extract(args.archive.expanduser())

    print()
    print("Verified firmware cache:", directory)
    print("Programmer:", directory / "prog_firehose_ddr.elf")
    print("Licence:", directory / "LICENSE")
    print("No programmer execution or hardware access.")


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        RuntimeError,
        subprocess.CalledProcessError,
    ) as exc:
        raise SystemExit(f"ERROR: {exc}")
