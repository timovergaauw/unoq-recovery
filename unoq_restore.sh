#!/usr/bin/env bash
# UNO Q raw EDL restore helper v1.4. Default: NO WRITES. --flash is destructive.
set -Eeuo pipefail
umask 077

SERIAL=""
EXPECTED_BYTES=0
SECTOR_SIZE=512
TOTAL_SECTORS=0
CHUNK_SECTORS=131072

supported_geometry() {
  case "${1:-}" in
    31268536320) return 0 ;;
    *) return 1 ;;
  esac
}

# Resolve paths from the installed helper location; the launcher passes its
# installation directory explicitly. Neither mode assumes a username.
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
RECOVERY_DIR="${RECOVERY_DIR:-$SCRIPT_DIR}"
RECOVERY_DIR="$(cd -- "$RECOVERY_DIR" && pwd -P)"

[[ "$RECOVERY_DIR" == "$SCRIPT_DIR" ]] || {
  printf 'ERROR: External recovery directory override is not supported.\n' >&2
  exit 1
}
BACKUP_DIR="$RECOVERY_DIR/edl-backups"
IMAGE_NAME=""
MODE="${1:---dry-run}"

if [[ "$MODE" == "--help" || "$MODE" == "-h" ]]; then
  cat <<'HELP'
Arduino UNO Q raw eMMC restore

  --help
  --list-backups
  --dry-run --image BACKUP_FILENAME
  --dry-run-no-capacity --image BACKUP_FILENAME
  --preflight-live --image BACKUP_FILENAME
  --verify-only --image BACKUP_FILENAME
  --flash --image BACKUP_FILENAME

WARNING: --flash overwrites the eMMC user area.
All hardware operations require a verified installation
and explicit device configuration.
HELP
  exit 0
fi

if [[ "$MODE" == "--list-backups" ]]; then
  printf 'Available backups in %s:\n' "$BACKUP_DIR"
  find "$BACKUP_DIR" -maxdepth 1 -type f -name 'uno-q-emmc-edl-*.img' -printf '%f\n' | sort
  exit 0
fi

if [[ $# -eq 3 && "$2" == "--image" ]]; then
  IMAGE_NAME="$3"
elif [[ $# -gt 1 ]]; then
  printf 'ERROR: Usage: %s MODE [--image BACKUP_FILENAME]\n' "$0" >&2
  exit 2
fi

# Never automatically select a backup for restoration.
if [[ -z "$IMAGE_NAME" ]]; then
  printf 'ERROR: Select a backup explicitly using --image BACKUP_FILENAME\\n' >&2
  printf 'Use --list-backups to display available backups.\\n' >&2
  exit 2
fi

# Accept filenames only, never external paths or traversal.
if [[ ! "$IMAGE_NAME" =~ ^uno-q-emmc-edl-[A-Za-z0-9._-]+\.img$ ]]; then
  printf 'ERROR: Invalid backup filename: %s\n' "$IMAGE_NAME" >&2
  exit 2
fi

IMAGE="$BACKUP_DIR/$IMAGE_NAME"
CHECKSUM="$IMAGE.sha256"
QDL="$RECOVERY_DIR/vendor/qdl/build/qdl"
PLUGIN="$RECOVERY_DIR/plugin-experiments/qdl-no-reset/build-no-reset/nbdkit-qdl-plugin.so"
PROGRAMMER=""
PHASE=preflight
LOG_FILE=''
TMPDIR_VERIFY=''
SNAPSHOT_DIR=''
SOURCE_IMAGE=''
SOURCE_SHA=''
VERIFIED_IMAGE_SHA=''
FLASH_STARTED=0
WRITE_COMPLETED=0
READBACK_COMPLETED=0
LOG_PID=''
LOG_PIPE=''
LOG_PIPE_DIR=''
IDENTITY_ATTEMPTS=24
IDENTITY_RETRY_SECONDS=5

fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
info() { printf '\n== %s ==\n' "$*"; }
cleanup() {
  local status=$? log_status=0
  trap - EXIT INT TERM
  if (( status != 0 )); then
    if (( FLASH_STARTED == 0 )); then
      printf '\nFAILURE STATE: No destructive write was started by this script.\n' >&2
    elif (( WRITE_COMPLETED == 0 )); then
      printf '\nCRITICAL: WRITE FAILED OR WAS INTERRUPTED. eMMC may be PARTIALLY overwritten.\n' >&2
      printf 'Do not boot or automatically retry flashing; assess the device first.\n' >&2
    elif (( READBACK_COMPLETED == 0 )); then
      printf '\nCRITICAL: WRITE COMPLETED, BUT FULL READBACK DID NOT PASS.\n' >&2
      printf 'The eMMC contents are UNVERIFIED. Do not assume restoration succeeded.\n' >&2
    else
      printf '\nWARNING: Write and readback passed, but final postcheck failed.\n' >&2
    fi
  elif (( FLASH_STARTED == 1 )); then
    printf '\nSUCCESS STATE: WRITE COMPLETED AND FULL READBACK PASSED.\n'
  fi
  if [[ -n "$SNAPSHOT_DIR" && -d "$SNAPSHOT_DIR" ]]; then
    if (( FLASH_STARTED == 0 )); then
      rm -rf -- "$SNAPSHOT_DIR" || true
    else
      printf 'Preserving flash source snapshot: %s\n' "$SNAPSHOT_DIR" >&2
    fi
  fi
  if [[ -n "$TMPDIR_VERIFY" && -d "$TMPDIR_VERIFY" ]]; then
    rm -rf -- "$TMPDIR_VERIFY" || true
  fi
  [[ -z "$LOG_FILE" ]] || printf 'Log: %s\n' "$LOG_FILE"
  # Close the FIFO writer, then wait for tee to finish flushing the log.
  if [[ -n "$LOG_PID" ]]; then
    exec 1>&3 2>&4
    exec 3>&- 4>&-
    wait "$LOG_PID" || log_status=$?
    if (( log_status != 0 )); then
      printf 'ERROR: Log writer exited with status %d; log may be incomplete.\n' "$log_status" >&2
      (( status != 0 )) || status=1
    fi
  fi
  [[ -z "$LOG_PIPE" ]] || rm -f -- "$LOG_PIPE"
  [[ -z "$LOG_PIPE_DIR" ]] || rmdir -- "$LOG_PIPE_DIR" 2>/dev/null || true
  exit "$status"
}
trap cleanup EXIT
trap 'printf "\nInterrupted (SIGINT).\n" >&2; exit 130' INT
trap 'printf "\nTerminated (SIGTERM).\n" >&2; exit 143' TERM

case "$MODE" in --dry-run|--dry-run-no-capacity|--flash|--verify-only|--preflight-live) ;; *) fail 'Usage: script [--dry-run|--dry-run-no-capacity|--verify-only|--flash]' ;; esac
[[ $# -eq 1 || $# -eq 0 || $# -eq 3 ]] || fail 'Invalid arguments'
for cmd in sha256sum stat grep awk wc nbdkit nbdinfo cmp mktemp flock tee mkfifo date readlink sleep cp chmod df mkdir rm basename; do
  command -v "$cmd" >/dev/null || fail "Missing program: $cmd"
done
for f in "$IMAGE" "$CHECKSUM" "$QDL" "$PLUGIN"; do
  [[ -f "$f" ]] || fail "Missing file: $f"
done
[[ -x "$QDL" ]] || fail 'QDL executable missing or not executable'
[[ -r "$IMAGE" && -r "$CHECKSUM" ]] || fail 'Image/checksum not readable'
EXPECTED_BYTES=$(stat -c %s -- "$IMAGE") ||
  fail 'Could not determine image size'

supported_geometry "$EXPECTED_BYTES" ||
  fail "Unsupported backup image capacity: $EXPECTED_BYTES"

TOTAL_SECTORS=$((EXPECTED_BYTES / SECTOR_SIZE))
[[ ! -L "$IMAGE" && ! -L "$CHECKSUM" ]] || fail 'Refusing symlinked raw image or checksum'

# Shared exclusive backup/restore operation lock.
LOCK_FILE="$RECOVERY_DIR/.uno-q-edl-exclusive.lock"
[[ ! -L "$LOCK_FILE" ]] || fail "Refusing symlinked operation lock"
if [[ -e "$LOCK_FILE" ]]; then
  [[ -f "$LOCK_FILE" && -O "$LOCK_FILE" ]] ||
    fail "Invalid operation lock file"
fi
exec 9>>"$LOCK_FILE" || fail "Could not open operation lock"
flock -n 9 || fail "Another UNO Q backup or restore operation is running"

[[ "$EUID" -ne 0 ]] ||
  fail 'Run as normal user, not root'

SERIAL="$(python3 -B "$RECOVERY_DIR/unoq_edl.py" --serial)" ||
  fail 'Device configuration required'

python3 -B "$RECOVERY_DIR/unoq_edl.py" --check-dependencies ||
  fail 'Dependency installation not ready'

python3 -B "$RECOVERY_DIR/unoq_edl.py" --usb-permissions ||
  fail 'USB permission check failed'

PROGRAMMER="$(python3 -B "$RECOVERY_DIR/unoq_acquire.py")" ||
  fail 'Local firmware acquisition failed'
[[ -f "$PROGRAMMER" && -r "$PROGRAMMER" && ! -L "$PROGRAMMER" ]] ||
  fail "Invalid locally acquired programmer: $PROGRAMMER"

mkdir -p -- "$RECOVERY_DIR"
LOG_DIR="$RECOVERY_DIR/restore-logs"
mkdir -p -- "$LOG_DIR"
LOG_FILE="$LOG_DIR/uno-q-raw-v1.4-$(date -u +%Y%m%dT%H%M%SZ)-$$.log"
# Dedicated FIFO lets us wait for tee before reporting process completion.
LOG_PIPE_DIR=$(mktemp -d "$LOG_DIR/.uno-q-log.XXXXXXXX") || fail 'Could not create log directory'
LOG_PIPE="$LOG_PIPE_DIR/pipe"
mkfifo -m 600 -- "$LOG_PIPE" || fail 'Could not create log pipe'
exec 3>&1 4>&2
tee -a -- "$LOG_FILE" < "$LOG_PIPE" >&3 &
LOG_PID=$!
exec > "$LOG_PIPE" 2>&1
rm -f -- "$LOG_PIPE"
LOG_PIPE=''
rmdir -- "$LOG_PIPE_DIR"
LOG_PIPE_DIR=''
printf 'UNO Q raw EDL restore v1.4 | mode=%s | UTC=%s\n' "$MODE" "$(date -u +%FT%TZ)"
printf 'Image: %s\nLog: %s\n' "$IMAGE" "$LOG_FILE"

# Check that the SHA-256 manifest names precisely the raw EDL image.
check_backup() {
  [[ -f "$IMAGE" && -f "$CHECKSUM" &&
     ! -L "$IMAGE" && ! -L "$CHECKSUM" ]] ||
    fail 'Invalid image or checksum file'

  [[ $(stat -c %s -- "$IMAGE") == "$EXPECTED_BYTES" ]] ||
    fail 'Raw EDL image size changed'

  local expected_hash observed_hash

  expected_hash=$(awk -v name="$IMAGE_NAME" '
    NR == 1 &&
    NF == 2 &&
    length($1) == 64 &&
    $1 ~ /^[[:xdigit:]]+$/ &&
    ($2 == name || $2 == ("*" name)) {
      hash = tolower($1)
    }
    END {
      if (NR != 1 || hash == "") exit 1
      print hash
    }
  ' "$CHECKSUM") || fail 'Checksum format/name mismatch'

  observed_hash=$(sha256sum -- "$IMAGE") ||
    fail 'Could not calculate image SHA-256'

  observed_hash="${observed_hash%% *}"

  [[ "$observed_hash" == "$expected_hash" ]] ||
    fail 'Raw EDL image checksum mismatch'

  if [[ -n "$VERIFIED_IMAGE_SHA" ]]; then
    [[ "$expected_hash" == "$VERIFIED_IMAGE_SHA" ]] ||
      fail 'Backup checksum changed during this operation'
  fi

  VERIFIED_IMAGE_SHA="$expected_hash"
  printf 'PASS: Selected raw EDL image SHA-256 verified\n'
}
# Only transient missing USB descriptors may be retried. A different readable
# serial, multiple EDL devices, or any unexpected enumeration is a hard stop.
check_device() {
  local devices matches attempt observed
  for ((attempt=1; attempt<=IDENTITY_ATTEMPTS; attempt++)); do
    # USB may disappear briefly after nbdkit exits. Treat ONLY an empty
    # enumeration or the literal '(none)' serial as transient.
    if ! devices=$("$QDL" list); then
      fail 'QDL device enumeration command failed'
    fi
    printf '%s\n' "$devices"
    matches=$(printf '%s\n' "$devices" | grep -c '^05c6:9008' || true)
    if (( matches > 1 )); then
      fail "Multiple EDL devices found ($matches)"
    fi
    # Any unexpected nonempty output must fail closed.
    if (( matches == 1 )); then
      observed=$(printf '%s\n' "$devices" | grep '^05c6:9008')
      [[ "$devices" == "$observed" ]] || fail "Unexpected device enumeration: $devices"
      if [[ "$observed" == $'05c6:9008\t'"$SERIAL" ]]; then
        printf 'PASS: Confirmed UNO Q serial %s (attempt %d/%d)\n' "$SERIAL" "$attempt" "$IDENTITY_ATTEMPTS"
        return 0
      fi
      [[ "$observed" == $'05c6:9008\t(none)' ]] || fail "Unexpected EDL serial: $observed"
    else
      [[ "$devices" == 'No devices found' || -z "$devices" ]] || fail "Unexpected device enumeration: $devices"
    fi
    if (( attempt < IDENTITY_ATTEMPTS )); then
      printf 'WARN: EDL device/serial temporarily unavailable; waiting %d seconds (next attempt %d/%d)\n' \
        "$IDENTITY_RETRY_SECONDS" "$((attempt+1))" "$IDENTITY_ATTEMPTS"
      sleep "$IDENTITY_RETRY_SECONDS"
    fi
  done
  fail "UNO Q serial $SERIAL not confirmed after $IDENTITY_ATTEMPTS attempts"
}
probe_qdl_read() {
  local probe_dir probe_file
  probe_dir=$(mktemp -d) || fail 'Could not create temporary probe directory'
  probe_file="$probe_dir/probe-2-sectors.bin"
  # This reads 1 KiB only. Never compare against the raw EDL image here:
  # before flashing, the on-device sectors may legitimately differ.
  if ! "$QDL" --storage=emmc --serial="$SERIAL" --skip-reset \
      "$PROGRAMMER" read 0/0+2 "$probe_file"; then
    rm -rf -- "$probe_dir"
    fail 'Direct QDL 1 KiB communication test failed'
  fi
  if [[ ! -f "$probe_file" || $(stat -c %s -- "$probe_file") -ne 1024 ]]; then
    rm -rf -- "$probe_dir"
    fail 'Direct QDL test returned unexpected byte count'
  fi
  rm -rf -- "$probe_dir"
  printf 'PASS: Direct QDL read of 1024 bytes\n'
}
check_capacity() {
  local capacity
  # The plugin has no proven serial-selection setting. Only query after
  # check_device has established exactly one EDL target.
  capacity=$(nbdkit -r -U - "$PLUGIN" "programmer=$PROGRAMMER" "serial=$SERIAL" storage=emmc lun=0 \
    --run 'nbdinfo --size "$uri"') || fail 'Read-only hardware capacity query failed'
  [[ "$capacity" == "$EXPECTED_BYTES" ]] || fail "eMMC capacity mismatch: $capacity"
  printf 'PASS: eMMC capacity %s bytes\n' "$capacity"
}

# The actual restore uses a separate non-reflink, private, read-only snapshot.
# This protects the stream against accidental edits to the working image.
# It does not protect against deliberate modification by the same user/root.
prepare_snapshot() {
  local available
  available=$(LC_ALL=C df -B1 --output=avail "$RECOVERY_DIR" | awk 'NR==2 {print $1}') ||
    fail 'Free disk space query failed'
  [[ "$available" =~ ^[0-9]+$ ]] || fail 'Could not determine free disk space'
  (( available >= EXPECTED_BYTES + 1073741824 )) || fail 'Insufficient free space for private full-size flash snapshot (requires image size + 1 GiB)'
  SNAPSHOT_DIR=$(mktemp -d "$RECOVERY_DIR/.uno-q-flash-snapshot.XXXXXXXX") || fail 'Could not create private snapshot directory'
  chmod 700 -- "$SNAPSHOT_DIR"
  SOURCE_IMAGE="$SNAPSHOT_DIR/$IMAGE_NAME"
  printf 'Copying raw EDL image to independent flash snapshot (%s bytes); please wait...\n' "$EXPECTED_BYTES"
  cp --reflink=never --sparse=never -- "$IMAGE" "$SOURCE_IMAGE" || fail 'Snapshot copy failed'
  [[ $(stat -c %s -- "$SOURCE_IMAGE") == "$EXPECTED_BYTES" ]] || fail 'Snapshot size mismatch'
  SOURCE_SHA=$(sha256sum -- "$SOURCE_IMAGE" | awk '{print $1}')
  [[ "$SOURCE_SHA" == "$VERIFIED_IMAGE_SHA" ]] || fail 'Snapshot SHA-256 mismatch'
  chmod 400 -- "$SOURCE_IMAGE"
  printf 'PASS: Independent raw EDL flash snapshot SHA-256 verified\n'
}
check_source_snapshot() {
  [[ -n "$SOURCE_IMAGE" && -f "$SOURCE_IMAGE" ]] || fail 'Missing flash source snapshot'
  [[ $(stat -c %s -- "$SOURCE_IMAGE") == "$EXPECTED_BYTES" ]] || fail 'Flash snapshot size changed'
  local observed
  observed=$(sha256sum -- "$SOURCE_IMAGE" | awk '{print $1}')
  [[ "$observed" == "$SOURCE_SHA" ]] || fail 'Flash snapshot checksum changed'
}

info 'Checking raw EDL image SHA-256'
check_backup
info 'Checking UNO Q identity'
check_device
if [[ "$MODE" == --dry-run-no-capacity ]]; then
  info 'Skipping live hardware capacity query (dry run only)'
  printf 'NOTICE: Expected capacity %s bytes is derived from the selected image, NOT checked against hardware now.\n' "$EXPECTED_BYTES"
  printf 'A dry run without live capacity verification does NOT establish readiness for flashing.\n'
else
  info 'Checking hardware capacity (read-only)'
  check_capacity
  info 'Waiting for EDL to recover after capacity query (bounded retry)'
  check_device
fi
info 'Testing direct QDL communication (read-only)'
probe_qdl_read
info 'Confirming identity after direct QDL read'
check_device

run_readback() {
info 'Readback: compare entire user area in 64 MiB chunks'
TMPDIR_VERIFY=$(mktemp -d)
READBACK="$TMPDIR_VERIFY/readback.bin"
TOTAL_CHUNKS=$(((TOTAL_SECTORS + CHUNK_SECTORS - 1) / CHUNK_SECTORS))
for ((start=0, chunk=1; start<TOTAL_SECTORS; start+=CHUNK_SECTORS, chunk++)); do
  count=$((TOTAL_SECTORS - start))
  if (( count > CHUNK_SECTORS )); then count=$CHUNK_SECTORS; fi
  bytes=$((count * SECTOR_SIZE))
  printf '\n[%d/%d] Read sectors %d..%d\n' "$chunk" "$TOTAL_CHUNKS" "$start" "$((start+count-1))"
  rm -f -- "$READBACK"
  "$QDL" --storage=emmc --serial="$SERIAL" --skip-reset \
    "$PROGRAMMER" read "0/$start+$count" "$READBACK" || fail "Readback failed at sector $start"
  [[ -f "$READBACK" && $(stat -c %s -- "$READBACK") -eq "$bytes" ]] || fail "Readback size mismatch at sector $start"
  cmp -s -n "$bytes" -i "$((start * SECTOR_SIZE)):0" -- "$SOURCE_IMAGE" "$READBACK" || fail "Readback BYTE MISMATCH at sector $start"
  printf 'PASS: chunk %d/%d\n' "$chunk" "$TOTAL_CHUNKS"
done
}

if [[ "$MODE" == --preflight-live ]]; then
  printf '\nPASS: LIVE RESTORE PREFLIGHT COMPLETE. No eMMC write requested.\n'
  exit 0
fi

if [[ "$MODE" == --verify-only ]]; then
  info 'READ-ONLY VERIFICATION: comparing eMMC against raw EDL image'
  printf 'This does not write eMMC. Differences may occur if the device changed since backup.\n'
  SOURCE_IMAGE="$IMAGE"
  run_readback
  printf '\nPASS: READ-ONLY VERIFICATION COMPLETE. No eMMC write requested.\n'
  exit 0
fi

if [[ "$MODE" == --dry-run || "$MODE" == --dry-run-no-capacity ]]; then
  info 'QDL dry run: no device writes'
  "$QDL" --dry-run --storage=emmc "$PROGRAMMER" write 0/0 "$IMAGE" || fail 'QDL dry run failed'
  printf '\nPASS: DRY RUN COMPLETE. No eMMC write requested.\n'
  exit 0
fi

[[ -t 0 && -t 3 ]] || fail 'Flashing requires an interactive terminal'
printf '\nDANGER: THIS OVERWRITES ALL %s BYTES OF THE UNO Q eMMC USER AREA.\n' "$EXPECTED_BYTES"
printf 'The selected image SHA-256 was verified. Filesystem cleanliness, device provenance and bootability are not established by this checksum.\n'
printf 'boot0, boot1 and RPMB are NOT restored. A failed write can leave the board unbootable.\n'
printf 'Capacity was checked earlier in this run, before the recovery wait.\n'
printf 'Readback will compare every sector; this may take considerable time.\n\n'
read -r -p "Type board serial $SERIAL: " typed_serial
[[ "$typed_serial" == "$SERIAL" ]] || fail 'Serial confirmation mismatch'
read -r -p 'Type ERASE-AND-RESTORE-RAW: ' typed_phrase
[[ "$typed_phrase" == ERASE-AND-RESTORE-RAW ]] || fail 'Destructive confirmation mismatch'

info 'Final raw-image checksum check'
check_backup
info 'Creating verified independent flash source snapshot'
prepare_snapshot
check_source_snapshot
info 'Final identity check'
check_device
# The capacity was verified earlier in this same run. Do not repeat nbdkit
# immediately before a destructive write: it destabilizes USB enumeration.
info 'Final direct QDL communication test (read-only)'
probe_qdl_read
info 'Final identity check after direct QDL read'
check_device

PHASE=flashing
FLASH_STARTED=1
info 'DESTRUCTIVE WRITE: eMMC user area / physical partition 0 / sector 0'
"$QDL" --storage=emmc --serial="$SERIAL" --skip-reset \
  "$PROGRAMMER" write 0/0 "$SOURCE_IMAGE" || fail 'QDL write failed'
WRITE_COMPLETED=1

PHASE=verifying


run_readback
READBACK_COMPLETED=1

PHASE=postcheck
info 'Final flash snapshot checksum check after readback'
check_source_snapshot
PHASE=complete
printf '\nPASS: ALL %d CHUNKS MATCHED THE RAW EDL IMAGE.\n' "$TOTAL_CHUNKS"
printf 'Log: %s\n' "$LOG_FILE"
