#!/usr/bin/env python3
"""Passive Linux sysfs USB enumeration. No device communication or writes."""
import argparse
import hashlib
import os
import re
import shutil
import stat
import tempfile
import json
import pathlib
import time

SYSFS = pathlib.Path('/sys/bus/usb/devices')
EDL = ('05c6', '9008')

def read(path):
    try:
        return path.read_text(encoding='utf-8').strip()
    except (OSError, UnicodeError):
        return None

def scan(root=SYSFS):
    devices = []
    if not root.is_dir():
        raise RuntimeError(f'Linux USB sysfs not available: {root}')
    for node in sorted(root.iterdir()):
        vendor = read(node / 'idVendor')
        product = read(node / 'idProduct')
        if not vendor or not product:
            continue
        info = {
            'sysfs': node.name,
            'vendor_id': vendor.lower(),
            'product_id': product.lower(),
            'manufacturer': read(node / 'manufacturer'),
            'product': read(node / 'product'),
            'busnum': read(node / 'busnum'),
            'devnum': read(node / 'devnum'),
            'edl_candidate': (vendor.lower(), product.lower()) == EDL,
        }
        devices.append(info)
    return devices

BASE = pathlib.Path(__file__).resolve().parent

REQUIRED_COMMANDS = (
    "bash", "python3", "tar", "zstd", "sha256sum",
    "nbdkit", "nbdinfo", "flock", "cmp", "df",
)

FINGERPRINT_FILES = (
    'dependencies/SHA256SUMS',
    'dependencies/qdl-source.tar.gz',
    'dependencies/qdl-no-reset.patch',
    'dependencies/qdl-transfer-progress.patch',
    'vendor/qdl/build/qdl',
    'plugin-experiments/qdl-no-reset/build-no-reset/nbdkit-qdl-plugin.so',
)


def private_file(path):
    metadata = path.lstat()

    if (
        not stat.S_ISREG(metadata.st_mode)
        or metadata.st_uid != os.getuid()
        or metadata.st_mode & 0o077
    ):
        raise RuntimeError(f"Unsafe private file: {path}")


def load_serial():
    path = BASE / "unoq-device.conf"

    if not path.exists():
        raise RuntimeError(
            "Device configuration missing. "
            "Run python3 -B unoq_edl.py --configure"
        )

    private_file(path)

    match = re.fullmatch(
        r"SERIAL='([0-9a-fA-F]{8})'\n?",
        path.read_text(encoding="ascii")
    )

    if not match:
        raise RuntimeError("Invalid device configuration")

    return match.group(1)


def configure():
    path = BASE / "unoq-device.conf"

    if path.exists() or path.is_symlink():
        load_serial()
        print("PASS: Existing device configuration preserved")
        return

    candidates = [
        d for d in scan() if d["edl_candidate"]
    ]

    if len(candidates) != 1:
        raise RuntimeError(
            "Connect exactly one known Arduino UNO Q "
            "in EDL mode before configuration"
        )

    candidate = candidates[0]

    serial = read(
        SYSFS / candidate["sysfs"] / "serial"
    )

    if not serial:
        product = read(
            SYSFS / candidate["sysfs"] / "product"
        )

        match = re.fullmatch(
            r"QUSB_BULK_CID:[0-9a-fA-F]+_SN:([0-9a-fA-F]{8})",
            product or ""
        )

        if match:
            serial = match.group(1)
            print("Serial obtained from USB product descriptor.")

    if not serial or not re.fullmatch(
        r"[0-9a-fA-F]{8}", serial
    ):
        raise RuntimeError(
            "A valid EDL serial could not be read"
        )

    print("Detected EDL serial:", serial)
    print("USB ID alone does not authenticate an UNO Q.")
    print("Confirm that this is your original Arduino UNO Q.")

    with open("/dev/tty", "r") as terminal_in, \
         open("/dev/tty", "w") as terminal_out:

        terminal_out.write(
            "Type the displayed serial to confirm: "
        )
        terminal_out.flush()
        answer = terminal_in.readline().strip()

    if answer != serial:
        raise RuntimeError("Device configuration not confirmed")

    temporary = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="ascii",
            dir=BASE,
            prefix=".device-config-",
            delete=False
        ) as output:

            temporary = pathlib.Path(output.name)
            output.write(f"SERIAL='{serial}'\n")
            output.flush()
            os.fsync(output.fileno())

        os.link(temporary, path)

    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

    print("PASS: Private device configuration created")


def check_dependencies():
    missing = [
        cmd for cmd in REQUIRED_COMMANDS
        if shutil.which(cmd) is None
    ]

    if missing:
        raise RuntimeError(
            "Missing system commands: "
            + ", ".join(missing)
            + ". See Ubuntu dependencies in README.md"
        )

    state = BASE / ".dependency-install-state"

    if not state.exists():
        raise RuntimeError(
            "Dependency installation is not verified. "
            "Run bash install-dependencies.sh"
        )

    private_file(state)

    expected = []

    for relative in FINGERPRINT_FILES:
        path = BASE / relative

        for parent in path.parents:
            if parent == BASE:
                break
            if parent.is_symlink():
                raise RuntimeError(
                    f"Symlinked dependency parent: {parent}"
                )

        if path.is_symlink() or not path.is_file():
            raise RuntimeError(
                f"Missing or unsafe dependency: {relative}"
            )

        with path.open("rb") as source:
            digest = hashlib.file_digest(
                source, "sha256"
            ).hexdigest()

        expected.append(f"{digest}  {relative}\n")

    if state.read_text(encoding="ascii") != "".join(expected):
        raise RuntimeError(
            "Dependency fingerprint mismatch. "
            "Run bash install-dependencies.sh"
        )

    if not os.access(
        BASE / "vendor/qdl/build/qdl", os.X_OK
    ):
        raise RuntimeError("QDL is not executable")

    print("PASS: Current dependency fingerprints verified")


def usb_permissions():
    candidates = [
        d for d in scan() if d["edl_candidate"]
    ]

    if not candidates:
        print("No EDL candidate currently detected.")
        print("USB permissions cannot be verified offline.")
        return

    failed = False

    for device in candidates:
        bus = device["busnum"]
        number = device["devnum"]

        if not bus or not number:
            print("USB device address unavailable")
            failed = True
            continue

        node = pathlib.Path(
            f"/dev/bus/usb/{int(bus):03d}/{int(number):03d}"
        )

        if os.access(node, os.R_OK | os.W_OK):
            print(f"PASS: USB node access: {node}")
        else:
            print(f"FAIL: USB node access: {node}")
            failed = True

    if failed:
        raise RuntimeError(
            "USB permissions insufficient. "
            "See USB permission setup in README.md"
        )


def main():
    p = argparse.ArgumentParser(description='Passive Arduino UNO Q EDL candidate detector (Linux)')
    p.add_argument('--json', action='store_true', help='machine-readable USB listing')
    p.add_argument('--watch', action='store_true', help='poll for USB state changes (Ctrl+C to stop)')
    p.add_argument('--interval', type=float, default=1.0)
    actions = p.add_mutually_exclusive_group()
    actions.add_argument("--configure", action="store_true")
    actions.add_argument("--serial", action="store_true")
    actions.add_argument("--check-dependencies", action="store_true")
    actions.add_argument("--usb-permissions", action="store_true")

    args = p.parse_args()

    try:
        if args.configure:
            configure()
            return

        if args.serial:
            print(load_serial())
            return

        if args.check_dependencies:
            check_dependencies()
            return

        if args.usb_permissions:
            usb_permissions()
            return

    except (RuntimeError, OSError, ValueError) as exc:
        p.exit(2, f"Error: {exc}\n")
    if args.interval < 0.2:
        p.error('--interval must be >= 0.2 seconds')
    previous = None
    try:
        while True:
            devices = scan()
            state = json.dumps(devices, sort_keys=True)
            if state != previous:
                if args.json:
                    print(json.dumps({'edl_candidates': [d for d in devices if d['edl_candidate']], 'usb_devices': devices}, indent=2), flush=True)
                else:
                    candidates = [d for d in devices if d['edl_candidate']]
                    print(f'Qualcomm EDL candidates (05c6:9008): {len(candidates)}', flush=True)
                    for d in candidates:
                        print(f"  USB {d['busnum']}:{d['devnum']}  sysfs={d['sysfs']}  product={d['product'] or 'unknown'}", flush=True)
                    if not candidates:
                        print('  None detected. This does not establish that the board is disconnected.', flush=True)
                    print('Note: USB ID alone does not authenticate an Arduino UNO Q.', flush=True)
                previous = state
            if not args.watch:
                break
            time.sleep(args.interval)
    except (KeyboardInterrupt, BrokenPipeError):
        return
    except (RuntimeError, OSError) as exc:
        p.exit(2, f'Error: {exc}\n')

if __name__ == '__main__':
    main()
