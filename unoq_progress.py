"""Non-destructive progress tracking for UNO Q Recovery."""

import re
import time
from dataclasses import dataclass, field

TOTAL_BYTES = 31268536320
CHUNK_BYTES = 64 * 1024 * 1024
TOTAL_CHUNKS = 466
TOTAL_SECTORS = TOTAL_BYTES // 512

TRANSFER_PATTERN = re.compile(
    r"UNOQ_TRANSFER: sectors=([0-9]+) total=([0-9]+)"
)

CHUNK_PATTERN = re.compile(
    r"PASS: chunk ([0-9]+)/([0-9]+)"
    r"(?: (captured|matches))?"
)

ANSI_PATTERN = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"
)


OPERATION_LABELS = {
    "validate_image": "Validating backup image",
    "flash": "Preparing restoration",
    "backup": "Preparing backup",
    "verify_device": "Preparing device verification",
    "verify_only": "Preparing read-only verification",
    "detect": "Detecting device",
    "configure": "Configuring device",
    "serial": "Reading configured serial",
    "permissions": "Checking USB permissions",
    "dependencies": "Checking dependencies",
    "install": "Installing dependencies",
    "dry_run": "Checking restore plan",
    "dry_run_no_capacity": "Checking restore plan without capacity probe",
    "restore_preflight": "Checking restore prerequisites",
}


def operation_label(key):
    return OPERATION_LABELS.get(key, key.replace("_", " ").capitalize())


@dataclass
class ProgressTracker:
    operation: str
    phase: str = "Preparing operation"
    completed_bytes: int = 0
    total_bytes: int = 0
    completed_chunks: int = 0
    phase_started: float = field(
        default_factory=time.monotonic
    )
    write_completed: bool = False
    transferred_bytes: int = 0
    phase_completed_at: float | None = None
    all_chunks_observed: bool = False
    success_marker: bool = False
    finished: bool = False
    successful: bool = False
    _pending: str = ""

    def __post_init__(self):
        if self.phase == "Preparing operation":
            self.phase = operation_label(self.operation)

    def set_phase(self, phase, total=0):
        if phase == self.phase:
            return

        self.phase = phase
        self.completed_bytes = 0
        self.completed_chunks = 0
        self.total_bytes = total
        self.phase_started = time.monotonic()
        self.phase_completed_at = None

    @property
    def percentage(self):
        if not self.total_bytes:
            return None

        return min(
            100.0,
            self.completed_bytes * 100 / self.total_bytes
        )

    @property
    def speed(self):
        if self.finished:
            return None

        end = self.phase_completed_at
        if end is None:
            end = time.monotonic()
        elapsed = end - self.phase_started

        if elapsed <= 0 or not self.completed_bytes:
            return None

        return self.completed_bytes / elapsed

    @property
    def eta(self):
        speed = self.speed

        if self.finished or self.phase_completed_at is not None:
            return None

        if not speed or not self.total_bytes:
            return None

        return max(
            0,
            (self.total_bytes - self.completed_bytes) / speed
        )

    def feed(self, output):
        """Accept fragmented terminal output."""

        combined = self._pending + output
        lines = re.split(r"\r\n|\r|\n", combined)

        self._pending = lines.pop()

        for line in lines:
            self.process_line(line)

    def process_line(self, line):
        if self.finished:
            return

        line = ANSI_PATTERN.sub("", line).strip()

        if self.operation == "validate_image":
            match = re.fullmatch(r"UNOQ_HASH: bytes=([0-9]+) total=([0-9]+)", line)
            if match:
                done, total = map(int, match.groups())
                if total != TOTAL_BYTES or not 0 <= done <= total:
                    return
                if not self.total_bytes:
                    if done != 0:
                        return
                    self.total_bytes = total
                    self.phase_started = time.monotonic()
                if done > self.completed_bytes:
                    self.completed_bytes = done
                    if done == total:
                        self.phase_completed_at = time.monotonic()
                        self.phase = "Checking checksum and file identity"
            elif line == "PASS: Image checksum verified":
                self.success_marker = True
            return

        if self.operation == "flash":
            if line == "== Final raw-image checksum check ==":
                self.set_phase("Validating source image")

            elif line == (
                "== Creating verified independent "
                "flash source snapshot =="
            ):
                self.set_phase("Creating protected snapshot")

            elif line.startswith("== Final identity check"):
                self.set_phase("Checking device identity")

            elif line.startswith(
                "== Final direct QDL communication test"
            ):
                self.set_phase("Testing device communication")

            elif line.startswith("== DESTRUCTIVE WRITE:"):
                self.set_phase("Writing eMMC", TOTAL_BYTES)

            elif line.startswith("== Readback:"):
                self.write_completed = True
                self.set_phase(
                    "Verifying restored data",
                    TOTAL_BYTES
                )

            elif line == (
                "== Final flash snapshot checksum "
                "check after readback =="
            ):
                self.set_phase("Final snapshot validation")

            elif line == (
                "SUCCESS STATE: WRITE COMPLETED "
                "AND FULL READBACK PASSED."
            ):
                self.success_marker = True

        elif self.operation in (
            "backup", "verify_device"
        ):
            if re.fullmatch(
                r"Reading 61071360 sectors in 466 chunks[.;].*",
                line
            ):
                phase = (
                    "Capturing backup"
                    if self.operation == "backup"
                    else "Verifying device"
                )

                self.set_phase(phase, TOTAL_BYTES)

            elif (
                self.operation == "backup"
                and line == "PASS: EDL BACKUP COMPLETE."
            ):
                self.success_marker = True

            elif (
                self.operation == "verify_device"
                and line.startswith(
                    "PASS: FULL DEVICE VERIFICATION COMPLETE"
                )
            ):
                self.success_marker = True

        elif self.operation == "verify_only":
            if line.startswith("== Readback:"):
                self.set_phase(
                    "Verifying device",
                    TOTAL_BYTES
                )

            elif line == (
                "PASS: READ-ONLY VERIFICATION COMPLETE. "
                "No eMMC write requested."
            ):
                self.success_marker = True

        transfer = TRANSFER_PATTERN.fullmatch(line)

        if transfer:
            if (
                self.operation != "flash"
                or self.phase != "Writing eMMC"
            ):
                return

            sectors = int(transfer.group(1))
            total = int(transfer.group(2))

            if total != TOTAL_SECTORS:
                return

            if not 0 < sectors <= TOTAL_SECTORS:
                return

            transferred = sectors * 512

            if transferred <= self.transferred_bytes:
                return

            self.transferred_bytes = transferred
            self.completed_bytes = transferred

            if transferred == TOTAL_BYTES:
                self.phase_completed_at = time.monotonic()
                self.phase = "Awaiting write acknowledgement"

            return

        match = CHUNK_PATTERN.fullmatch(line)

        if not match:
            return

        number = int(match.group(1))
        total = int(match.group(2))
        kind = match.group(3)

        expected = {
            "Capturing backup": "captured",
            "Verifying restored data": None,
            "Verifying device": (
                "matches"
                if self.operation == "verify_device"
                else None
            ),
        }

        if self.phase not in expected:
            return

        if kind != expected[self.phase]:
            return

        if total != TOTAL_CHUNKS:
            return

        if number != self.completed_chunks + 1:
            return

        if not 1 <= number <= TOTAL_CHUNKS:
            return

        self.completed_chunks = number
        if number == TOTAL_CHUNKS:
            self.all_chunks_observed = True
        self.completed_bytes = min(
            number * CHUNK_BYTES,
            TOTAL_BYTES
        )
        if self.completed_bytes == TOTAL_BYTES:
            self.phase_completed_at = time.monotonic()

    def finish(self, exit_code):
        if self.finished:
            return

        if self._pending:
            self.process_line(self._pending)
            self._pending = ""

        if self.phase_completed_at is None:
            self.phase_completed_at = time.monotonic()
        self.finished = True

        tracked = self.operation in (
            "flash", "backup",
            "verify_device", "verify_only"
        )

        self.successful = (
            exit_code == 0
            and (
                not tracked or (
                    self.success_marker
                    and self.all_chunks_observed
                    and (
                        self.operation != "flash"
                        or self.write_completed
                    )
                )
            )
        )

        if self.operation == "validate_image":
            self.successful = (
                exit_code == 0 and self.success_marker
                and self.total_bytes == TOTAL_BYTES
                and self.completed_bytes == TOTAL_BYTES
            )

        if self.successful:
            self.phase = "Completed successfully"

            if tracked:
                self.total_bytes = TOTAL_BYTES
                self.completed_bytes = TOTAL_BYTES

        elif exit_code == 0:
            self.phase = "Completion not confirmed"

        else:
            self.phase = "Operation failed"
