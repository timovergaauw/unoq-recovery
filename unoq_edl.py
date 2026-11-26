#!/usr/bin/env python3
"""Passive Linux sysfs USB enumeration. No device communication or writes."""
import argparse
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

def main():
    p = argparse.ArgumentParser(description='Passive Arduino UNO Q EDL candidate detector (Linux)')
    p.add_argument('--json', action='store_true', help='machine-readable USB listing')
    p.add_argument('--watch', action='store_true', help='poll for USB state changes (Ctrl+C to stop)')
    p.add_argument('--interval', type=float, default=1.0)
    args = p.parse_args()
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
