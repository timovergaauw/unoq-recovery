#!/usr/bin/env python3
"""Graphical frontend for Arduino UNO Q Recovery."""

import os
import sys
import queue
import threading
import subprocess
import shlex
import re
import stat
from datetime import datetime
import tkinter as tk
from tkinter import ttk, messagebox
from pathlib import Path

BASE = Path(__file__).resolve().parent
BACKUPS = BASE / "edl-backups"

SUPPORTED_BYTES = 31268536320
SUPPORTED_MODEL = "Arduino UNO Q — 4 GB RAM / 32 GB eMMC"
GUI_VERSION = "1.0.0-dev"

IMAGE_PATTERN = re.compile(
    r"uno-q-emmc-edl-[A-Za-z0-9._-]+\.img"
)


def discover_images(directory):
    """Collect eligible local images without reading image contents."""

    images = {}
    rejected = []

    try:
        directory_stat = directory.lstat()
    except FileNotFoundError:
        return images, rejected

    if not stat.S_ISDIR(directory_stat.st_mode):
        raise ValueError("Unsafe backup directory")

    for path in directory.iterdir():
        if not path.name.endswith(".img"):
            continue

        try:
            if not IMAGE_PATTERN.fullmatch(path.name):
                raise ValueError("Unsupported filename")

            info = path.lstat()

            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Not a regular file")

            if info.st_size != SUPPORTED_BYTES:
                raise ValueError("Unsupported image size")

            manifest = path.with_name(
                path.name + ".sha256"
            )

            manifest_info = manifest.lstat()

            if not stat.S_ISREG(manifest_info.st_mode):
                raise ValueError("Unsafe checksum manifest")

            images[path.name] = {
                "path": path,
                "size": info.st_size,
                "mtime": info.st_mtime,
                "manifest": manifest
            }

        except (OSError, ValueError) as exc:
            rejected.append((path.name, str(exc)))

    images = dict(
        sorted(
            images.items(),
            key=lambda item: (
                item[1]["mtime"], item[0]
            ),
            reverse=True
        )
    )

    return images, rejected



class RecoveryApp:

    def __init__(self, root):
        self.root = root

        root.title("Arduino UNO Q Recovery")
        root.geometry("1120x820")
        root.minsize(900, 700)

        self.style = ttk.Style(root)
        self.style.theme_use("clam")

        self.style.configure(
            "Heading.TLabel",
            font=("Sans", 19, "bold")
        )

        self.style.configure(
            "Subtitle.TLabel",
            font=("Sans", 10)
        )

        self.style.configure(
            "TLabelframe.Label",
            font=("Sans", 11, "bold")
        )

        self.style.configure(
            "TButton",
            padding=(10, 7)
        )

        self.style.configure(
            "Danger.TButton",
            foreground="#ffffff",
            background="#a52c2c"
        )

        self.style.map(
            "Danger.TButton",
            background=[
                ("disabled", "#888888"),
                ("active", "#c0392b")
            ]
        )

        self.device_status = tk.StringVar(
            value="Not checked"
        )

        self.serial = tk.StringVar(
            value="Not configured"
        )

        self.image = tk.StringVar()
        self.image_date = tk.StringVar(value="")

        self.image_size = tk.StringVar(
            value="No image selected"
        )

        self.image_checksum = tk.StringVar(
            value="Not checked"
        )

        self.operation = tk.StringVar(
            value="Ready"
        )

        self.progress = tk.DoubleVar(value=0)

        self.buttons = {}
        self.events = queue.Queue()
        self.monitor_process = None
        self.busy = False
        self.enabled_controls = set()


        self.build_interface()
        self.connect_diagnostics()
        self.images = {}
        self.connect_image_controls()
        self.refresh_images()
        self.connect_backup_controls()
        self.connect_restore_controls()

        self.root.protocol("WM_DELETE_WINDOW", self.request_close)
        self.root.after(100, self.process_events)


        self.log("Arduino UNO Q Recovery initialized.")
        self.log(f"Application directory: {BASE}")
        self.log(f"Supported model: {SUPPORTED_MODEL}")
        self.log("Graphical development mode.")
        self.log("Device diagnostics available.")

    def add_button(
        self, parent, key, label,
        row, column, command=None,
        span=1, style="TButton"
    ):
        button = ttk.Button(
            parent,
            text=label,
            command=command,
            style=style
        )

        button.grid(
            row=row,
            column=column,
            columnspan=span,
            sticky="ew",
            padx=5,
            pady=4
        )

        if command is None:
            button.state(["disabled"])

        self.buttons[key] = button

        return button

    def build_interface(self):
        main = ttk.Frame(self.root, padding=14)

        main.pack(fill="both", expand=True)

        main.columnconfigure(0, weight=1)
        main.rowconfigure(3, weight=1)

        # Application header

        header = ttk.Frame(main)
        header.grid(row=0, column=0, sticky="ew")

        ttk.Label(
            header,
            text="Arduino UNO Q Recovery",
            style="Heading.TLabel"
        ).pack(anchor="w")

        ttk.Label(
            header,
            text=SUPPORTED_MODEL,
            style="Subtitle.TLabel"
        ).pack(anchor="w")

        ttk.Label(
            header,
            text=f"Version {GUI_VERSION}"
        ).pack(anchor="w", pady=(0, 8))

        # Device summary

        summary = ttk.LabelFrame(
            main,
            text="Device status",
            padding=10
        )

        summary.grid(
            row=1, column=0,
            sticky="ew", pady=5
        )

        summary.columnconfigure(1, weight=1)
        summary.columnconfigure(3, weight=1)

        ttk.Label(
            summary, text="Connection:"
        ).grid(row=0, column=0, sticky="w")

        ttk.Label(
            summary,
            textvariable=self.device_status
        ).grid(row=0, column=1, sticky="w", padx=8)

        ttk.Label(
            summary, text="Serial:"
        ).grid(row=0, column=2, sticky="w")

        ttk.Label(
            summary,
            textvariable=self.serial
        ).grid(row=0, column=3, sticky="w", padx=8)

        ttk.Label(
            summary, text="Supported capacity:"
        ).grid(row=1, column=0, sticky="w")

        ttk.Label(
            summary,
            text=f"{SUPPORTED_BYTES:,} bytes"
        ).grid(row=1, column=1, sticky="w", padx=8)

        # Operation tabs

        notebook = ttk.Notebook(main)

        notebook.grid(
            row=2, column=0,
            sticky="ew", pady=8
        )

        self.build_setup_tab(notebook)
        self.build_firmware_tab(notebook)
        self.build_backup_tab(notebook)
        self.build_restore_tab(notebook)
        self.build_help_tab(notebook)

        # Shared operation console

        console = ttk.LabelFrame(
            main,
            text="Operation console",
            padding=10
        )

        console.grid(
            row=3, column=0,
            sticky="nsew", pady=5
        )

        console.columnconfigure(0, weight=1)
        console.rowconfigure(2, weight=1)

        ttk.Label(
            console,
            textvariable=self.operation
        ).grid(row=0, column=0, sticky="w")

        self.progressbar = ttk.Progressbar(
            console,
            variable=self.progress,
            maximum=100
        )

        self.progressbar.grid(
            row=1, column=0,
            columnspan=2,
            sticky="ew", pady=6
        )

        self.console = tk.Text(
            console,
            height=10,
            wrap="word",
            background="#18212b",
            foreground="#a7e8b5",
            insertbackground="#ffffff",
            font=("Monospace", 10),
            state="disabled"
        )

        self.console.grid(
            row=2, column=0, sticky="nsew"
        )

        scrollbar = ttk.Scrollbar(
            console,
            command=self.console.yview
        )

        scrollbar.grid(
            row=2, column=1, sticky="ns"
        )

        self.console.configure(
            yscrollcommand=scrollbar.set
        )

        # Footer

        footer = ttk.Frame(main)
        footer.grid(
            row=4, column=0,
            sticky="ew", pady=(8, 0)
        )

        ttk.Button(
            footer,
            text="Clear log",
            command=self.clear_log
        ).pack(side="left", padx=4)

        ttk.Button(
            footer,
            text="Save log",
            state="disabled"
        ).pack(side="left", padx=4)

        ttk.Button(
            footer,
            text="Exit",
            command=self.request_close
        ).pack(side="right", padx=4)

    def new_tab(self, notebook, title):
        tab = ttk.Frame(notebook, padding=12)

        notebook.add(tab, text=title)

        tab.columnconfigure(0, weight=1)
        tab.columnconfigure(1, weight=1)

        return tab

    def build_setup_tab(self, notebook):
        tab = self.new_tab(notebook, "Device and setup")

        self.add_button(
            tab, "detect",
            "Detect Arduino UNO Q", 0, 0
        )

        self.add_button(
            tab, "monitor",
            "Monitor USB connection", 0, 1
        )

        self.add_button(
            tab, "configure",
            "Configure device serial", 1, 0
        )

        self.add_button(
            tab, "serial",
            "Read configured serial", 1, 1
        )

        self.add_button(
            tab, "permissions",
            "Check USB permissions", 2, 0
        )

        self.add_button(
            tab, "dependencies",
            "Check dependencies", 2, 1
        )

        self.add_button(
            tab, "install",
            "Install dependencies", 3, 0
        )

        self.add_button(
            tab, "status",
            "Check system status", 3, 1
        )

    def build_firmware_tab(self, notebook):
        tab = self.new_tab(notebook, "Firmware")

        ttk.Label(
            tab,
            text="Official firmware version: 20261109-806"
        ).grid(
            row=0, column=0,
            columnspan=2, sticky="w", pady=8
        )

        self.add_button(
            tab, "download",
            "Acquire official firmware", 1, 0
        )

        self.add_button(
            tab, "archive",
            "Select local firmware archive", 1, 1
        )

        self.add_button(
            tab, "cache",
            "Check firmware cache", 2, 0
        )

        self.add_button(
            tab, "licence",
            "View firmware licence", 2, 1
        )

        ttk.Label(
            tab,
            text=(
                "Original firmware is acquired locally. "
                "Licence acceptance remains mandatory."
            ),
            wraplength=750
        ).grid(
            row=3, column=0,
            columnspan=2, sticky="w", pady=12
        )

    def build_backup_tab(self, notebook):
        tab = self.new_tab(notebook, "Backup")

        self.add_button(
            tab, "backup_preflight",
            "Backup preflight", 0, 0
        )

        self.add_button(
            tab, "backup",
            "Create full eMMC backup", 0, 1
        )

        self.add_button(
            tab, "backup_inventory",
            "Validate local backups", 1, 0
        )

        self.add_button(
            tab, "verify_device",
            "Verify device against selected image", 1, 1
        )

        ttk.Label(
            tab,
            text=f"Backup directory: {BACKUPS}",
            wraplength=800
        ).grid(
            row=2, column=0,
            columnspan=2, sticky="w", pady=12
        )

        ttk.Label(
            tab,
            text="Backup operations do not write to eMMC."
        ).grid(
            row=3, column=0,
            columnspan=2, sticky="w"
        )

    def build_restore_tab(self, notebook):
        tab = self.new_tab(notebook, "Restore")

        ttk.Label(
            tab,
            text="Select backup image:"
        ).grid(
            row=0, column=0,
            columnspan=2, sticky="w"
        )

        self.image_dropdown = ttk.Combobox(
            tab,
            textvariable=self.image,
            values=(),
            state="readonly"
        )

        self.image_dropdown.grid(
            row=1, column=0,
            columnspan=2,
            sticky="ew", pady=5
        )

        ttk.Label(
            tab,
            textvariable=self.image_size
        ).grid(row=2, column=0, sticky="w")

        ttk.Label(
            tab,
            textvariable=self.image_checksum
        ).grid(row=2, column=1, sticky="w")

        ttk.Label(
            tab,
            textvariable=self.image_date
        ).grid(
            row=9, column=0,
            columnspan=2, sticky="w"
        )

        self.add_button(
            tab, "refresh_images",
            "Refresh image list", 3, 0
        )

        self.add_button(
            tab, "validate_image",
            "Validate selected image", 3, 1
        )

        self.add_button(
            tab, "dry_run",
            "Restore dry run", 4, 0
        )

        self.add_button(
            tab, "dry_run_no_capacity",
            "Dry run without capacity", 4, 1
        )

        self.add_button(
            tab, "restore_preflight",
            "Live restore preflight", 5, 0
        )

        self.add_button(
            tab, "verify_only",
            "Verify only", 5, 1
        )

        self.add_button(
            tab, "restore_inventory",
            "Validate restore inventory", 6, 0
        )

        self.add_button(
            tab, "open_backups",
            "Open backup directory", 6, 1
        )

        self.add_button(
            tab, "flash",
            "RESTORE SELECTED IMAGE",
            7, 0, span=2,
            style="Danger.TButton"
        )

        ttk.Label(
            tab,
            text="WARNING: Restore overwrites the eMMC user area.",
            foreground="#a52c2c"
        ).grid(
            row=8, column=0,
            columnspan=2, sticky="w", pady=5
        )

    def build_help_tab(self, notebook):
        tab = self.new_tab(notebook, "Help and information")

        information = (
            "Arduino UNO Q Recovery\n\n"
            "Supported hardware:\n"
            "Arduino UNO Q 4 GB RAM / 32 GB eMMC\n\n"
            "The 2 GB / 16 GB version is unsupported.\n\n"
            "This graphical interface uses the existing "
            "backup and restore engines.\n\n"
            "Restore operations are destructive and retain "
            "the existing mandatory safety checks.\n\n"
            "Independent project — MIT licence."
        )

        ttk.Label(
            tab,
            text=information,
            justify="left",
            wraplength=800
        ).grid(
            row=0, column=0,
            columnspan=2, sticky="w"
        )

        self.add_button(
            tab, "backup_help",
            "Backup command help", 1, 0
        )

        self.add_button(
            tab, "restore_help",
            "Restore command help", 1, 1
        )

    def connect_diagnostics(self):
        python = [sys.executable, "-B"]

        commands = {
            "detect": python + ["unoq_edl.py"],
            "configure": [
                "gnome-terminal", "--wait",
                "--working-directory=" + str(BASE),
                "--"
            ] + python + ["unoq_edl.py", "--configure"],
            "serial": python + ["unoq_edl.py", "--serial"],
            "permissions": python + [
                "unoq_edl.py", "--usb-permissions"
            ],
            "dependencies": python + [
                "unoq_edl.py", "--check-dependencies"
            ],
            "status": ["bash", "unoq_backup.sh", "--status"],
            "backup_help": ["bash", "unoq_backup.sh", "--help"],
            "restore_help": ["bash", "unoq_restore.sh", "--help"]
        }

        for key, argv in commands.items():
            self.buttons[key].configure(
                command=lambda k=key, a=argv: self.run_command(k, a)
            )
            self.enabled_controls.add(key)
            self.buttons[key].state(["!disabled"])

        self.buttons["monitor"].configure(
            command=self.start_monitor
        )
        self.enabled_controls.add("monitor")
        self.buttons["monitor"].state(["!disabled"])

    def start_monitor(self):
        if self.busy:
            return

        if (
            self.monitor_process is not None
            and self.monitor_process.poll() is None
        ):
            self.log("USB monitoring is already running.")
            return

        argv = [
            "gnome-terminal", "--wait",
            "--working-directory=" + str(BASE),
            "--", sys.executable, "-B",
            "unoq_edl.py", "--watch"
        ]

        try:
            self.monitor_process = subprocess.Popen(
                argv,
                cwd=BASE,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=False
            )

            self.log("USB monitoring opened in a separate terminal.")
            self.log("Close that terminal to stop monitoring.")

        except OSError as exc:
            self.log("Monitoring error: " + str(exc))

    def connect_image_controls(self):
        self.buttons["refresh_images"].configure(
            command=self.refresh_images
        )

        self.buttons["open_backups"].configure(
            command=self.open_backup_directory
        )

        for key in ("refresh_images", "open_backups"):
            self.enabled_controls.add(key)
            self.buttons[key].state(["!disabled"])

        self.image_dropdown.bind(
            "<<ComboboxSelected>>",
            self.update_image_details
        )

    def refresh_images(self):
        if self.busy:
            return

        previous = self.image.get()

        try:
            self.images, rejected = discover_images(BACKUPS)
        except (OSError, ValueError) as exc:
            self.images = {}
            rejected = []
            self.log("Backup discovery error: " + str(exc))

        names = tuple(self.images)
        self.image_dropdown.configure(values=names)

        if previous in self.images:
            self.image.set(previous)
        elif names:
            self.image.set(names[0])
        else:
            self.image.set("")

        self.update_image_details()

        self.log(f"Eligible backup images found: {len(names)}")

        for name, reason in rejected:
            self.log(f"Excluded image: {name}: {reason}")

    def update_image_details(self, event=None):
        item = self.images.get(self.image.get())

        if item is None:
            self.image_size.set("No image selected")
            self.image_checksum.set("Not checked")
            self.image_date.set("")
            return

        self.image_size.set(
            f"Size: {item['size']:,} bytes"
        )

        self.image_checksum.set(
            "SHA-256 manifest present — not verified"
        )

        modified = datetime.fromtimestamp(
            item["mtime"]
        ).strftime("%Y-%m-%d %H:%M:%S")

        self.image_date.set("Modified: " + modified)

    def open_backup_directory(self):
        if self.busy:
            return

        try:
            info = BACKUPS.lstat()

            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("Unsafe backup directory")

            subprocess.Popen(
                ["xdg-open", str(BACKUPS)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=False
            )

        except (OSError, ValueError) as exc:
            self.log("Cannot open backup directory: " + str(exc))

    def connect_backup_controls(self):
        commands = {
            "backup_preflight": [
                "bash", "unoq_backup.sh", "--preflight"
            ],
            "backup_inventory": [
                "bash", "unoq_backup.sh", "--list-backups"
            ]
        }

        for key, argv in commands.items():
            self.buttons[key].configure(
                command=lambda k=key, a=argv:
                    self.run_interactive(k, a)
            )

        self.buttons["backup"].configure(
            command=self.start_backup
        )

        self.buttons["verify_device"].configure(
            command=self.verify_selected_backup
        )

        for key in (
            "backup_preflight", "backup_inventory",
            "backup", "verify_device"
        ):
            self.enabled_controls.add(key)
            self.buttons[key].state(["!disabled"])

    def run_interactive(self, key, argv):
        terminal = [
            "gnome-terminal", "--wait",
            "--working-directory=" + str(BASE),
            "--"
        ]

        self.run_command(key, terminal + argv)

    def start_backup(self):
        if self.busy:
            return

        confirmed = messagebox.askyesno(
            "Create full backup",
            "Create a full 32 GB eMMC backup?\\n\\n"
            "Ensure sufficient free disk space.\\n"
            "Do not disconnect the device during backup.",
            parent=self.root
        )

        if not confirmed:
            return

        self.run_interactive(
            "backup",
            ["bash", "unoq_backup.sh", "--backup"]
        )

    def verify_selected_backup(self):
        if self.busy:
            return

        selected = self.image.get()

        try:
            images, _ = discover_images(BACKUPS)
        except (OSError, ValueError) as exc:
            self.log("Image discovery error: " + str(exc))
            return

        if selected not in images:
            messagebox.showwarning(
                "No eligible image",
                "Select an eligible backup in the Restore tab.",
                parent=self.root
            )
            return

        image_path = str(images[selected]["path"])

        self.run_interactive(
            "verify_device",
            [
                "bash", "unoq_backup.sh",
                "--verify-device",
                "--image", image_path
            ]
        )

    def connect_restore_controls(self):
        commands = {
            "dry_run": "--dry-run",
            "dry_run_no_capacity": "--dry-run-no-capacity",
            "restore_preflight": "--preflight-live",
            "verify_only": "--verify-only"
        }

        for key, option in commands.items():
            self.buttons[key].configure(
                command=lambda k=key, o=option:
                    self.run_selected_restore(k, o)
            )
            self.enabled_controls.add(key)
            self.buttons[key].state(["!disabled"])

        self.buttons["restore_inventory"].configure(
            command=lambda: self.run_interactive(
                "restore_inventory",
                ["bash", "unoq_restore.sh", "--list-backups"]
            )
        )
        self.enabled_controls.add("restore_inventory")
        self.buttons["restore_inventory"].state(["!disabled"])

        self.buttons["validate_image"].configure(
            command=self.validate_selected_image
        )
        self.enabled_controls.add("validate_image")
        self.buttons["validate_image"].state(["!disabled"])

        self.buttons["flash"].configure(
            command=self.start_flash
        )
        self.enabled_controls.add("flash")
        self.buttons["flash"].state(["!disabled"])

    def start_flash(self):
        selected = self.get_selected_image()

        if selected is None:
            return

        confirmed = messagebox.askyesno(
            "WARNING: Destructive eMMC restore",
            "Selected backup:\n"
            + selected
            + "\n\n"
            "Target: Arduino UNO Q, 4 GB RAM / 32 GB eMMC.\n\n"
            "This operation overwrites the entire eMMC user area.\n"
            "Existing data on the target will be lost.\n\n"
            "The restore engine will perform its own safety checks "
            "and require additional terminal confirmation.\n\n"
            "Continue to the restore engine?",
            icon="warning",
            default="no",
            parent=self.root
        )

        if not confirmed:
            self.log("Restore cancelled by user.")
            return

        self.run_interactive(
            "flash",
            [
                "bash", "unoq_restore.sh",
                "--flash", "--image", selected
            ]
        )

    def validate_selected_image(self):
        selected = self.get_selected_image()

        if selected is None:
            return

        self.image_checksum.set("Verification running")

        self.run_command(
            "validate_image",
            [
                sys.executable, "-B",
                str(BASE / "unoq_gui.py"),
                "--validate-image", selected
            ]
        )

    def get_selected_image(self):
        if self.busy:
            return None

        selected = self.image.get()

        try:
            images, _ = discover_images(BACKUPS)
        except (OSError, ValueError) as exc:
            self.log("Image discovery error: " + str(exc))
            return None

        if selected not in images:
            messagebox.showwarning(
                "No eligible image",
                "Select an eligible backup image first.",
                parent=self.root
            )
            return None

        return selected

    def run_selected_restore(self, key, option):
        selected = self.get_selected_image()

        if selected is None:
            return

        if option not in (
            "--dry-run",
            "--dry-run-no-capacity",
            "--preflight-live",
            "--verify-only"
        ):
            self.log("Unsupported restore operation")
            return

        if option == "--dry-run-no-capacity":
            confirmed = messagebox.askyesno(
                "Capacity check omitted",
                "Run without checking device capacity?\n\n"
                "This does not authorize an actual restore.",
                parent=self.root
            )

            if not confirmed:
                return

        self.run_interactive(
            key,
            ["bash", "unoq_restore.sh",
             option, "--image", selected]
        )

    def run_command(self, key, argv):
        if self.busy:
            return

        self.busy = True

        for button in self.buttons.values():
            button.state(["disabled"])

        self.image_dropdown.state(["disabled"])

        self.operation.set("Running: " + key)
        self.progressbar.configure(mode="indeterminate")
        self.progressbar.start(15)

        self.log("")
        self.log("$ " + shlex.join(argv))

        worker = threading.Thread(
            target=self.command_worker,
            args=(key, tuple(argv)),
            daemon=True
        )

        try:
            worker.start()
        except Exception as exc:
            self.events.put(("output", str(exc)))
            self.events.put(("finished", (key, 1, "")))

    def command_worker(self, key, argv):
        result = 1
        captured = []

        try:
            with subprocess.Popen(
                argv,
                cwd=BASE,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                shell=False
            ) as process:

                for line in process.stdout:
                    line = line.rstrip("\\r\\n")

                    if key == "serial":
                        captured.append(line)

                    self.events.put(("output", line))

                result = process.wait()

        except Exception as exc:
            self.events.put(("output", "ERROR: " + str(exc)))

        finally:
            self.events.put(
                ("finished", (key, result, "\\n".join(captured)))
            )

    def process_events(self):
        for _ in range(200):
            try:
                event, payload = self.events.get_nowait()
            except queue.Empty:
                break

            if event == "output":
                self.log(payload)

            elif event == "finished":
                key, result, output = payload
                self.finish_command(key, result, output)

        self.root.after(100, self.process_events)

    def finish_command(self, key, result, output):
        import re

        self.progressbar.stop()
        self.progressbar.configure(mode="determinate")
        self.progress.set(0)

        self.busy = False

        self.image_dropdown.state(
            ["!disabled", "readonly"]
        )

        for name in self.enabled_controls:
            self.buttons[name].state(["!disabled"])

        if result == 0:
            self.operation.set("Completed: " + key)
            self.log("PASS: Command completed successfully")
        else:
            self.operation.set("Failed: " + key)
            self.log(f"Command exit status: {result}")

        if key == "validate_image":
            self.image_checksum.set(
                "SHA-256 verified" if result == 0
                else "Validation failed"
            )

        if key == "backup":
            self.refresh_images()

        if key == "detect":
            self.device_status.set(
                "Detection completed — see console"
                if result == 0
                else "Detection failed — see console"
            )

        if key == "serial":
            value = output.strip()

            if result == 0 and re.fullmatch(
                r"[0-9a-fA-F]{8}", value
            ):
                self.serial.set(value)
            else:
                self.serial.set("See console")

    def request_close(self):
        if self.busy:
            messagebox.showwarning(
                "Operation running",
                "Wait for the current operation to finish.",
                parent=self.root
            )
            return

        if (
            self.monitor_process is not None
            and self.monitor_process.poll() is None
        ):
            messagebox.showwarning(
                "USB monitoring running",
                "Close the USB monitoring terminal before exiting.",
                parent=self.root
            )
            return

        self.root.destroy()

    def log(self, message):
        self.console.configure(state="normal")
        self.console.insert("end", str(message) + "\n")
        self.console.see("end")
        self.console.configure(state="disabled")

    def clear_log(self):
        self.console.configure(state="normal")
        self.console.delete("1.0", "end")
        self.console.configure(state="disabled")


def validate_local_image(name):
    import hashlib
    import hmac

    try:
        images, _ = discover_images(BACKUPS)

        if name not in images:
            raise ValueError("Image is not eligible")

        item = images[name]
        flags = os.O_RDONLY | os.O_NOFOLLOW

        with os.fdopen(
            os.open(item["manifest"], flags), "rb"
        ) as handle:
            record = handle.read(4097)

        if len(record) > 4096:
            raise ValueError("Unexpected manifest size")

        match = re.fullmatch(
            r"([0-9a-fA-F]{64}) [ *](.+)",
            record.decode("ascii").rstrip("\n")
        )

        if match is None or match.group(2) != name:
            raise ValueError("Invalid checksum manifest")

        expected = match.group(1).lower()

        print("Validating:", name, flush=True)
        print("Reading full image; please wait.", flush=True)

        def identity(info):
            return (
                info.st_dev, info.st_ino,
                info.st_size, info.st_mtime_ns,
                info.st_ctime_ns
            )

        with os.fdopen(
            os.open(item["path"], flags), "rb"
        ) as handle:

            before = os.fstat(handle.fileno())

            if not stat.S_ISREG(before.st_mode):
                raise ValueError("Unsafe image file")

            if before.st_size != SUPPORTED_BYTES:
                raise ValueError("Incorrect image size")

            digest = hashlib.file_digest(
                handle, "sha256"
            ).hexdigest()

            after = os.fstat(handle.fileno())

        current = item["path"].lstat()

        if not (
            identity(before)
            == identity(after)
            == identity(current)
        ):
            raise ValueError("Image changed during validation")

        if not hmac.compare_digest(digest, expected):
            raise ValueError("SHA-256 mismatch")

        print("SHA-256:", digest)
        print("PASS: Image checksum verified")
        return 0

    except (OSError, ValueError) as exc:
        print("ERROR:", exc, file=sys.stderr)
        return 1


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--validate-image":
        raise SystemExit(validate_local_image(sys.argv[2]))

    if len(sys.argv) != 1:
        raise SystemExit("Unsupported GUI arguments")


    if os.getuid() == 0:
        raise SystemExit(
            "Do not run Arduino UNO Q Recovery as root."
        )

    root = tk.Tk()
    RecoveryApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
