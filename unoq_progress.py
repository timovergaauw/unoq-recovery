"""Non-destructive progress tracking for UNO Q Recovery."""

import re
import time
from dataclasses import dataclass, field

TOTAL_BYTES = 31268536320
CHUNK_BYTES = 64 * 1024 * 1024
TOTAL_CHUNKS = 466

CHUNK_PATTERN = re.compile(
    r"PASS: chunk ([0-9]+)/([0-9]+)"
    r"(?: (captured|matches))?"
)

ANSI_PATTERN = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"
)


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
    all_chunks_observed: bool = False
    success_marker: bool = False
    finished: bool = False
    successful: bool = False
    _pending: str = ""

    def set_phase(self, phase, total=0):
        if phase == self.phase:
            return

        self.phase = phase
        self.completed_bytes = 0
        self.completed_chunks = 0
        self.total_bytes = total
        self.phase_started = time.monotonic()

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
        elapsed = time.monotonic() - self.phase_started

        if elapsed <= 0 or not self.completed_bytes:
            return None

        return self.completed_bytes / elapsed

    @property
    def eta(self):
        speed = self.speed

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
                self.set_phase("Writing eMMC")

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

    def finish(self, exit_code):
        if self.finished:
            return

        if self._pending:
            self.process_line(self._pending)
            self._pending = ""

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

        if self.successful:
            self.phase = "Completed successfully"

            if tracked:
                self.total_bytes = TOTAL_BYTES
                self.completed_bytes = TOTAL_BYTES

        elif exit_code == 0:
            self.phase = "Completion not confirmed"

        else:
            self.phase = "Operation failed"
