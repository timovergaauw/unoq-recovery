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
from tkinter import ttk, messagebox, filedialog
from pathlib import Path
from unoq_progress import ProgressTracker, operation_label

BASE = Path(__file__).resolve().parent
BACKUPS = BASE / "edl-backups"

SUPPORTED_BYTES = 31268536320
SUPPORTED_MODEL = "Arduino UNO Q — 4 GB RAM / 32 GB eMMC"
GUI_VERSION = "0.3.2-beta"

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




class RecoveryProgressBar(tk.Canvas):
    """Theme-independent graphical progress indicator."""

    def __init__(self, master, **kwargs):
        self._mode = kwargs.pop("mode", "determinate")
        self._maximum = float(kwargs.pop("maximum", 100))
        self._value = float(kwargs.pop("value", 0))
        self._job = None
        self._position = 0
        self._interval = 15

        kwargs.pop("orient", None)
        kwargs.pop("length", None)
        kwargs.pop("style", None)
        kwargs.pop("variable", None)

        super().__init__(
            master,
            height=18,
            background="#d0d0d0",
            highlightthickness=1,
            highlightbackground="#909090",
            borderwidth=0,
            **kwargs
        )

        self.bind("<Configure>", self._redraw)

    def _redraw(self, event=None):
        self.delete("progress")

        width = max(1, self.winfo_width() - 2)
        height = max(1, self.winfo_height() - 2)

        if self._mode == "indeterminate":
            segment = width * 0.25
            start = self._position % max(
                1, width + segment
            ) - segment

            left = max(0, start)
            right = min(width, start + segment)

        else:
            fraction = min(
                1.0,
                max(0.0, self._value / self._maximum)
            )
            left = 0
            right = width * fraction

        if right > left:
            self.create_rectangle(
                left + 1, 1,
                right + 1, height + 1,
                fill="#1683d8",
                outline="",
                tags="progress"
            )

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            kwargs = {**cnf, **kwargs}
            cnf = None

        if "mode" in kwargs:
            self._mode = kwargs.pop("mode")

        if "maximum" in kwargs:
            self._maximum = max(
                1.0, float(kwargs.pop("maximum"))
            )

        if "value" in kwargs:
            self._value = float(kwargs.pop("value"))

        kwargs.pop("style", None)
        kwargs.pop("variable", None)

        result = None

        if cnf is not None or kwargs:
            result = super().configure(cnf, **kwargs)

        self._redraw()
        return result

    config = configure

    def cget(self, key):
        if key == "mode":
            return self._mode
        if key == "maximum":
            return self._maximum
        if key == "value":
            return self._value
        return super().cget(key)

    def __setitem__(self, key, value):
        self.configure(**{key: value})

    def __getitem__(self, key):
        return self.cget(key)

    def start(self, interval=15):
        self.stop()
        self._interval = max(10, int(interval))
        self._animate()

    def _animate(self):
        self._position += 5
        self._redraw()
        self._job = self.after(
            self._interval, self._animate
        )

    def stop(self):
        if self._job is not None:
            self.after_cancel(self._job)
            self._job = None

    def destroy(self):
        self.stop()
        super().destroy()


class RecoveryApp:

    def __init__(self, root):
        self.root = root

        root.title("Arduino UNO Q Recovery")
        root.geometry("1120x800")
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
        self.connect_firmware_controls()
        self.buttons["install"].configure(
            command=self.install_dependencies
        )
        self.enabled_controls.add("install")
        self.buttons["install"].state(["!disabled"])


        self.root.after(1000, self.update_operation_timer)
        self.root.protocol("WM_DELETE_WINDOW", self.request_close)
        self.root.after(100, self.process_events)


        self.log("Arduino UNO Q Recovery initialized.")
        self.log(f"Application directory: {BASE}")
        self.log(f"Supported model: {SUPPORTED_MODEL}")
        self.log("Graphical development mode.")
        self.log("Device diagnostics available.")
        self.refresh_serial_status()

    def refresh_serial_status(self):
        try:
            result = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(BASE / "unoq_edl.py"),
                    "--serial"
                ],
                cwd=BASE,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=3,
                shell=False
            )

            value = result.stdout.strip()

            if result.returncode == 0 and re.fullmatch(
                r"[0-9a-fA-F]{8}", value
            ):
                self.serial.set(value)
            else:
                self.serial.set("Unavailable / not configured")

        except (OSError, subprocess.TimeoutExpired):
            self.serial.set("Status unavailable")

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
        main.rowconfigure(3, weight=1, minsize=220)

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

        def resize_notebook(event=None):
            notebook.update_idletasks()
            selected = notebook.select()
            if selected:
                tab = notebook.nametowidget(selected)
                notebook.configure(
                    height=tab.winfo_reqheight()
                )

        notebook.bind(
            "<<NotebookTabChanged>>",
            resize_notebook
        )

        notebook.after_idle(resize_notebook)

        def toggle_console():
            if notebook.winfo_manager():
                notebook.grid_remove()
                expand_button.configure(text="Show operation tabs")
            else:
                notebook.grid()
                expand_button.configure(text="Expand console")
                resize_notebook()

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

        self.progressbar = RecoveryProgressBar(
            console,
            maximum=100
        )

        self.progressbar.grid(
            row=1, column=0,
            columnspan=2,
            sticky="ew", pady=6
        )

        self.console = tk.Text(
            console,
            height=6,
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
            command=self.save_log
        ).pack(side="left", padx=4)

        expand_button = ttk.Button(
            footer, text="Expand console", command=toggle_console
        )
        expand_button.pack(side="left", padx=4)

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

    def connect_firmware_controls(self):
        self.buttons["download"].configure(
            command=self.acquire_firmware
        )

        self.buttons["archive"].configure(
            command=self.select_firmware_archive
        )

        for key in ("download", "archive"):
            self.enabled_controls.add(key)
            self.buttons[key].state(["!disabled"])

        self.buttons["cache"].configure(
            command=self.inspect_firmware_cache
        )

        self.buttons["licence"].configure(
            command=self.show_firmware_licence
        )

        for key in ("cache", "licence"):
            self.enabled_controls.add(key)
            self.buttons[key].state(["!disabled"])

    def inspect_firmware_cache(self):
        if self.busy:
            return

        self.run_command(
            "cache",
            [
                sys.executable, "-B",
                str(BASE / "unoq_gui.py"),
                "--inspect-cache"
            ]
        )

    def show_firmware_licence(self):
        if self.busy:
            return

        self.run_command(
            "licence",
            [
                sys.executable, "-B",
                str(BASE / "unoq_gui.py"),
                "--show-licence"
            ]
        )

    def install_dependencies(self):
        if self.busy:
            return

        confirmed = messagebox.askyesno(
            "Install recovery dependencies",
            "Install or verify the required recovery dependencies?\n\n"
            "Existing valid builds will be reused.\n"
            "Installation may require several minutes.",
            default="no",
            parent=self.root
        )

        if not confirmed:
            self.log("Dependency installation cancelled.")
            return

        self.run_interactive(
            "install",
            ["bash", "install-dependencies.sh"]
        )

    def acquire_firmware(self):
        if self.busy:
            return

        self.run_interactive(
            "download",
            [
                sys.executable, "-B",
                "unoq_acquire.py"
            ]
        )

    def select_firmware_archive(self):
        if self.busy:
            return

        selected = filedialog.askopenfilename(
            title="Select official Arduino UNO Q firmware archive",
            filetypes=[
                ("Arduino firmware archive", "*.tar.zst"),
                ("All files", "*")
            ],
            parent=self.root
        )

        if not selected:
            return

        archive = Path(selected)

        try:
            info = archive.lstat()

            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Not a regular archive file")

        except (OSError, ValueError) as exc:
            messagebox.showerror(
                "Invalid archive",
                str(exc),
                parent=self.root
            )
            return

        self.run_interactive(
            "archive",
            [
                sys.executable, "-B",
                "unoq_acquire.py",
                "--archive", str(archive)
            ]
        )


    def render_operation_progress(self):
        """Render the current phase on the GUI thread."""

        tracker = getattr(self, "progress_tracker", None)

        if tracker is None:
            return

        import time

        elapsed = max(
            0, int(time.monotonic() - self.operation_started)
        )

        def duration(seconds):
            seconds = max(0, int(seconds))
            hours, remainder = divmod(seconds, 3600)
            minutes, seconds = divmod(remainder, 60)

            if hours:
                return f"{hours}h {minutes:02d}m {seconds:02d}s"

            return f"{minutes}m {seconds:02d}s"

        bar = self.progressbar
        percentage = tracker.percentage

        details = [
            tracker.phase,
            f"Elapsed: {duration(elapsed)}"
        ]

        if percentage is None:
            if str(bar.cget("mode")) != "indeterminate":
                bar.stop()
                bar.configure(mode="indeterminate")
                bar.start(15)

        else:
            if str(bar.cget("mode")) != "determinate":
                bar.stop()
                bar.configure(mode="determinate", maximum=100)

            bar["value"] = percentage

            details.append(f"{percentage:.2f}%")

            details.append(
                f"{tracker.completed_bytes / 1073741824:.2f}"
                f"/{tracker.total_bytes / 1073741824:.2f} GiB"
            )

        if tracker.completed_chunks:
            details.append(
                f"{tracker.completed_chunks}/466 chunks"
            )

        if tracker.speed is not None:
            details.append(
                f"Avg: {tracker.speed / 1048576:.1f} MiB/s"
            )

        if tracker.eta is not None:
            details.append(
                f"Phase ETA: {duration(tracker.eta)}"
            )

        self.operation.set(" | ".join(details))

    def update_operation_timer(self):
        import time

        if self.busy:
            started = getattr(self, "operation_started", None)

            if started is not None:
                elapsed = int(time.monotonic() - started)
                hours, remainder = divmod(elapsed, 3600)
                minutes, seconds = divmod(remainder, 60)

                duration = f"{hours:02d}:{minutes:02d}:{seconds:02d}"

                self.operation.set(
                    f"Running: {self.active_operation} | {duration}"
                )

        if self.busy:
            self.render_operation_progress()
        self.root.after(1000, self.update_operation_timer)

    def run_command(self, key, argv):
        if self.busy:
            return

        import time

        self.busy = True
        self.operation_started = time.monotonic()
        self.active_operation = key
        self.progress_tracker = ProgressTracker(key)

        for button in self.buttons.values():
            button.state(["disabled"])

        self.image_dropdown.state(["disabled"])

        self.operation.set(operation_label(key))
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

    def recorded_terminal_worker(self, argv):
        import tempfile
        import time
        import codecs

        separator = argv.index("--")
        terminal = list(argv[:separator + 1])
        command = list(argv[separator + 1:])

        if not command:
            raise ValueError("Missing interactive command")

        with tempfile.TemporaryDirectory(
            prefix="unoq-gui-terminal-"
        ) as directory:

            recording = Path(directory) / "output.log"

            fd = os.open(
                recording,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600
            )
            os.close(fd)

            wrapped = terminal + [
                "/usr/bin/script",
                "--quiet",
                "--return",
                "--flush",
                "--command", "exec " + shlex.join(command),
                "--log-out", str(recording)
            ]

            decoder = codecs.getincrementaldecoder(
                "utf-8"
            )(errors="replace")

            with recording.open("rb") as reader:
                with subprocess.Popen(
                    wrapped,
                    cwd=BASE,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    shell=False
                ) as process:

                    while True:
                        data = reader.read(65536)

                        if data:
                            output = decoder.decode(data)
                            self.events.put(
                                ("terminal_output", output)
                            )
                            continue

                        if process.poll() is not None:
                            remaining = reader.read()

                            output = decoder.decode(
                                remaining, final=True
                            )

                            if output:
                                self.events.put(
                                    ("terminal_output", output)
                                )

                            return process.returncode

                        time.sleep(0.1)

    def command_worker(self, key, argv):
        result = 1
        captured = []

        try:
            if argv[0] == "gnome-terminal" and "--" in argv:
                result = self.recorded_terminal_worker(argv)
                return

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
                    line = line.rstrip("\r\n")

                    if key == "serial":
                        captured.append(line)

                    self.events.put(("output", line))

                result = process.wait()

        except Exception as exc:
            self.events.put(("output", "ERROR: " + str(exc)))

        finally:
            self.events.put(
                ("finished", (key, result, "\n".join(captured)))
            )

    def process_events(self):
        for _ in range(200):
            try:
                event, payload = self.events.get_nowait()
            except queue.Empty:
                break

            if event == "terminal_output":
                self.append_terminal_output(payload)

            elif event == "output":
                tracker = getattr(self, "progress_tracker", None)
                if tracker is not None and tracker.operation == "validate_image":
                    tracker.process_line(payload)
                    if payload.startswith("UNOQ_HASH: "):
                        continue
                self.log(payload)

            elif event == "finished":
                key, result, output = payload
                self.finish_command(key, result, output)

        self.root.after(100, self.process_events)

    def finish_command(self, key, result, output):
        import re

        self.progressbar.stop()
        self.progressbar.configure(mode="determinate")
        self.progressbar["value"] = 0

        self.busy = False

        self.image_dropdown.state(
            ["!disabled", "readonly"]
        )

        for name in self.enabled_controls:
            self.buttons[name].state(["!disabled"])

        tracker = getattr(self, "progress_tracker", None)

        if tracker is not None:
            tracker.finish(result)

        if result == 0:
            if tracker is None or tracker.successful:
                self.operation.set("Completed: " + key)
                self.log("PASS: Command completed successfully")
            else:
                self.operation.set(
                    "Process completed — progress confirmation incomplete"
                )
                self.log(
                    "WARNING: Process exited successfully, "
                    "but progress confirmation is incomplete"
                )
        else:
            self.operation.set("Failed: " + key)
            self.log(f"Command exit status: {result}")

        if key == "validate_image":
            self.image_checksum.set(
                "SHA-256 verified" if result == 0 and (tracker is None or tracker.successful)
                else "Validation not confirmed" if result == 0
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

        if key == "configure" and result == 0:
            self.refresh_serial_status()

        if key == "serial":
            value = output.strip()

            if result == 0 and re.fullmatch(
                r"[0-9a-fA-F]{8}", value
            ):
                self.serial.set(value)
            else:
                self.serial.set("See console")

        import time
        elapsed = max(0, int(time.monotonic() - self.operation_started))
        hours, remainder = divmod(elapsed, 3600)
        minutes, seconds = divmod(remainder, 60)
        elapsed_text = f" | Elapsed: {hours:02d}:{minutes:02d}:{seconds:02d}"

        if tracker is not None:
            self.progressbar.stop()
            self.progressbar.configure(
                mode="determinate", maximum=100
            )

            percentage = tracker.percentage

            if tracker.successful:
                self.progressbar["value"] = 100
                self.operation.set(
                    f"Completed successfully: {operation_label(key)}" + elapsed_text
                )

            elif result == 0:
                self.progressbar["value"] = (
                    percentage if percentage is not None else 0
                )
                self.operation.set(
                    "Process completed — "
                    "progress confirmation incomplete" + elapsed_text
                )

            else:
                self.progressbar["value"] = (
                    percentage if percentage is not None else 0
                )
                self.operation.set(
                    f"Failed: {operation_label(key)} (exit code {result})" + elapsed_text
                )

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

    def append_terminal_output(self, output):
        tracker = getattr(self, "progress_tracker", None)
        if tracker is not None:
            tracker.feed(output)
        output = re.sub(
            r"\x1b\[[0-?]*[ -/]*[@-~]",
            "",
            output
        )

        output = output.replace("\r\n", "\n")
        output = output.replace("\r", "\n")

        self.console.configure(state="normal")
        self.console.insert("end", output)
        self.console.see("end")
        self.console.configure(state="disabled")

    def save_log(self):
        selected = filedialog.asksaveasfilename(
            title="Save recovery operation log",
            defaultextension=".log",
            initialfile=datetime.now().strftime(
                "unoq-recovery-%Y%m%d-%H%M%S.log"
            ),
            filetypes=[
                ("Log files", "*.log"),
                ("Text files", "*.txt")
            ],
            parent=self.root
        )

        if not selected:
            return

        try:
            content = self.console.get("1.0", "end-1c")

            fd = os.open(
                selected,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600
            )

            with os.fdopen(fd, "w", encoding="utf-8") as output:
                output.write(content + "\n")

            self.log("Log saved: " + selected)

        except (OSError, ValueError) as exc:
            messagebox.showerror(
                "Cannot save log",
                str(exc),
                parent=self.root
            )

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

            hasher = hashlib.sha256()
            processed = 0
            interval = 64 * 1024 * 1024
            next_report = interval
            print(f"UNOQ_HASH: bytes=0 total={before.st_size}", flush=True)
            while True:
                block = handle.read(4 * 1024 * 1024)
                if not block:
                    break
                processed += len(block)
                if processed > before.st_size:
                    raise ValueError("Image grew during validation")
                hasher.update(block)
                if processed >= next_report or processed == before.st_size:
                    print(f"UNOQ_HASH: bytes={processed} total={before.st_size}", flush=True)
                    next_report = processed + interval
            if processed != before.st_size:
                raise ValueError("Image truncated during validation")
            digest = hasher.hexdigest()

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


def firmware_information(show_licence=False):
    import unoq_extract
    import unoq_acquire
    import json

    try:
        cache = Path(unoq_extract.CACHE)

        print("Firmware cache:", cache)
        print("Licence records:", unoq_acquire.RECORDS)

        if cache.is_symlink():
            raise ValueError("Unsafe firmware cache symlink")

        if cache.exists():
            info = cache.lstat()

            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("Invalid firmware cache directory")

            if info.st_uid != os.getuid():
                raise ValueError("Unexpected firmware cache owner")

        if not cache.exists():
            print("Firmware cache has not been created.")
            print("Use automatic firmware acquisition first.")
            return 0

        for directory in sorted(cache.iterdir()):
            if directory.name.startswith("."):
                continue

            if directory.is_symlink() or not directory.is_dir():
                print("Excluded unsafe entry:", directory.name)
                continue

            print("\nCache entry:", directory.name)

            for item in sorted(directory.iterdir()):
                info = item.lstat()

                if not stat.S_ISREG(info.st_mode):
                    print("Excluded unsafe file:", item.name)
                    continue

                print(f"  {item.name}: {info.st_size:,} bytes")

                if show_licence and item.name == "LICENSE":
                    if info.st_size > 1000000:
                        raise ValueError("Unexpected licence size")

                    print("\n=== Original firmware licence ===")
                    print(item.read_text(encoding="ascii"))

        records = Path(unoq_acquire.RECORDS)

        if records.is_dir() and not records.is_symlink():
            for record in sorted(records.glob("*.json")):
                if not stat.S_ISREG(record.lstat().st_mode):
                    continue

                if record.stat().st_size > 65536:
                    continue

                data = json.loads(
                    record.read_text(encoding="utf-8")
                )

                matches = all(
                    data.get(key) == value
                    for key, value in unoq_acquire.EXPECTED.items()
                )

                timestamp = data.get("accepted_utc")

                acceptance_valid = (
                    matches
                    and data.get("accepted") is True
                    and isinstance(timestamp, str)
                    and bool(timestamp.strip())
                )

                print(
                    "Acceptance record fields valid:",
                    acceptance_valid
                )

                print("\nLicence record:", record.name)
                print("Expected fields match:", matches)
                print("Recorded timestamp:", timestamp)

        print("\nInspection complete.")
        print("Acquisition engine remains authoritative.")
        return 0

    except (OSError, ValueError, TypeError) as exc:
        print("ERROR:", exc, file=sys.stderr)
        return 1


def main():
    if sys.argv[1:] == ["--inspect-cache"]:
        raise SystemExit(firmware_information())

    if sys.argv[1:] == ["--show-licence"]:
        raise SystemExit(firmware_information(True))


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
