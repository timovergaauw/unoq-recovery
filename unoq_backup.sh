#!/usr/bin/env bash
# Arduino UNO Q backup-only tool: EDL backup and verification.
# No eMMC write or restore commands are implemented.
set -Eeuo pipefail
umask 077

SERIAL=""
EXPECTED_BYTES=0
SECTOR_SIZE=512
CHUNK_SECTORS=131072

supported_geometry() {
  case "${1:-}" in
    31268536320) return 0 ;;
    *) return 1 ;;
  esac
}

TOTAL_SECTORS=$((EXPECTED_BYTES / SECTOR_SIZE))
TOTAL_CHUNKS=$(((TOTAL_SECTORS + CHUNK_SECTORS - 1) / CHUNK_SECTORS))
# Discover the installation directory from the script's own location.
# This works for any Linux username and does not depend on $HOME or $PWD.
BASE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
QDL="$BASE/vendor/qdl/build/qdl"
PLUGIN="$BASE/plugin-experiments/qdl-no-reset/build-no-reset/nbdkit-qdl-plugin.so"
PROGRAMMER=""
DEST="$BASE/edl-backups"
MODE="${1:---help}"
# Backup-only edition: reject all restore commands before any device access.
case "$MODE" in
  --restore-raw|--restore-raw-dry-run|--restore-preflight)
    printf 'ERROR: Restore functionality disabled in this tool.\n' >&2
    exit 2 ;;
esac
VERIFY_IMAGE=""
LOG=''
WORK=''
LOCK_FD=9

fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
cleanup() {
  local status=$?
  trap - EXIT INT TERM
  if [[ -n "$WORK" && -d "$WORK" ]]; then rm -rf -- "$WORK"; fi
  if ((status != 0)); then
    printf '\nSTOPPED: No Arduino eMMC write was requested.\n' >&2
    [[ -z "$LOG" ]] || printf 'Log: %s\n' "$LOG" >&2
    printf 'An incomplete laptop backup, if created, is retained as *.partial.\n' >&2
  fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

usage() {
  cat <<'HELP'
Arduino UNO Q — Backup Only
===========================
  ./unoq_backup.sh --help
  ./unoq_backup.sh --status
  ./unoq_backup.sh --list-backups
  ./unoq_backup.sh --preflight
  ./unoq_backup.sh --backup
  ./unoq_backup.sh --verify-device --image /absolute/path/backup.img

--status         Offline configuration and dependency checks
--list-backups   Verify local image sizes and SHA-256 checksums
--preflight      Device identity and 1 KiB eMMC read
--backup         Full eMMC user-area backup
--verify-device  Compare device eMMC against an existing image

No restore, erase, flash or eMMC write commands.
HELP
}

case "$MODE" in
  --help|-h)
    [[ $# -le 1 ]] || fail 'Exactly one option required'
    usage; exit 0 ;;
  --status|--list-backups|--preflight|--backup)
    [[ $# -eq 1 ]] || fail 'Exactly one option required' ;;
  --verify-device)
    [[ $# -eq 3 && "${2:-}" == "--image" && -n "${3:-}" ]] ||
      fail 'Usage: --verify-device --image /absolute/path/image.img'
    VERIFY_IMAGE="$3" ;;
  *) fail "Unsupported command: $MODE" ;;
esac

# These reporting modes do not touch the device, and never create or modify
# backups. Checksum verification reads entire images from laptop storage.
file_check() {
  local label="$1" path="$2" kind="${3:-file}"
  if [[ "$kind" == executable && -x "$path" && -f "$path" ]] || \
     [[ "$kind" == file && -f "$path" && -r "$path" && ! -L "$path" ]]; then
    printf 'PASS: %-24s %s\n' "$label" "$path"
    return 0
  fi
  printf 'MISSING: %-21s %s\n' "$label" "$path"
  return 1
}
check_image_offline() {
  local img="$1" manifest="${1}.sha256" name size stored actual
  name="$(basename -- "$img")"
  [[ -f "$img" && -r "$img" && ! -L "$img" ]] || { printf 'FAIL: unreadable or symlinked image: %s\n' "$img"; return 1; }
  size=$(stat -c %s -- "$img") || return 1
  printf 'Image: %s\nBytes: %s\n' "$img" "$size"
  supported_geometry "$size" || { printf 'FAIL: unsupported image capacity: %s\n' "$size"; return 1; }
  [[ -f "$manifest" && -r "$manifest" && ! -L "$manifest" ]] || { printf 'FAIL: missing/read-protected checksum: %s\n' "$manifest"; return 1; }
  [[ $(wc -l < "$manifest") -eq 1 ]] || { printf 'FAIL: checksum must have one line\n'; return 1; }
  stored=$(cat -- "$manifest")
  [[ "$stored" =~ ^[[:xdigit:]]{64}\ \ \*?[^/]+$ ]] || { printf 'FAIL: checksum format\n'; return 1; }
  [[ "${stored:66}" == "$name" ]] || { printf 'FAIL: checksum filename mismatch\n'; return 1; }
  actual=$(sha256sum -- "$img") || return 1
  [[ "${actual:0:64}" == "${stored:0:64}" ]] || { printf 'FAIL: SHA-256 mismatch\n'; return 1; }
  printf 'PASS: exact image size and SHA-256\n'
}
if [[ "$MODE" == '--list-backups' ]]; then
  printf 'UNO Q backup inventory: %s\n' "$DEST"
  [[ -d "$DEST" ]] || fail "Backup directory missing: $DEST"
  shopt -s nullglob
  images=("$DEST"/uno-q-emmc-edl-*.img)
  ((${#images[@]})) || fail 'No .img backups found'
  failed=0
  for img in "${images[@]}"; do
    check_image_offline "$img" || failed=1
  done
  ((failed==0)) || fail 'One or more backup images failed verification'
  exit 0
fi

if [[ "$MODE" == '--status' ]]; then
  printf 'UNO Q backup-only offline status\n'
  failed=0
  python3 -B "$BASE/unoq_edl.py" --check-dependencies ||
    failed=1

  if python3 -B "$BASE/unoq_edl.py" --serial >/dev/null; then
    printf 'PASS: Device configuration\n'
  else
    failed=1
  fi
  file_check 'Acquisition module' "$BASE/unoq_acquire.py" || failed=1
  printf 'Firmware is acquired and verified when required.\n'
  for cmd in bash sha256sum flock cmp df; do
    command -v "$cmd" >/dev/null 2>&1 ||
      { printf 'MISSING dependency: %s\n' "$cmd"; failed=1; }
  done
  ((failed==0)) || fail 'Offline checks failed'
  printf 'PASS: Offline status. No device accessed.\n'
  exit 0
fi

for cmd in nbdkit nbdinfo bash date mkdir mktemp stat sha256sum awk wc df flock tee rm dd mv sync sleep cmp readlink basename cat; do
  command -v "$cmd" >/dev/null 2>&1 || fail "Missing command: $cmd"
done
[[ -x "$QDL" ]] || fail "QDL not executable: $QDL"
[[ -f "$PLUGIN" && -r "$PLUGIN" && ! -L "$PLUGIN" ]] ||
  fail "Missing or invalid NBD capacity plugin: $PLUGIN"
# Shared exclusive backup/restore operation lock.
LOCK_FILE="$BASE/.uno-q-edl-exclusive.lock"
[[ ! -L "$LOCK_FILE" ]] || fail "Refusing symlinked operation lock"
if [[ -e "$LOCK_FILE" ]]; then
  [[ -f "$LOCK_FILE" && -O "$LOCK_FILE" ]] ||
    fail "Invalid operation lock file"
fi
exec 9>>"$LOCK_FILE" || fail "Could not open operation lock"
flock -n 9 || fail "Another UNO Q backup or restore operation is running"

[[ "$EUID" -ne 0 ]] ||
  fail 'Run as normal user, not root'

SERIAL="$(python3 -B "$BASE/unoq_edl.py" --serial)" ||
  fail 'Device configuration required'

python3 -B "$BASE/unoq_edl.py" --check-dependencies ||
  fail 'Dependency installation not ready'

python3 -B "$BASE/unoq_edl.py" --usb-permissions ||
  fail 'USB permission check failed'

PROGRAMMER="$(python3 -B "$BASE/unoq_acquire.py")" ||
  fail 'Local firmware acquisition failed'
[[ -f "$PROGRAMMER" && -r "$PROGRAMMER" && ! -L "$PROGRAMMER" ]] ||
  fail "Invalid locally acquired programmer: $PROGRAMMER"
[[ -d "$BASE" ]] || fail "Recovery directory missing: $BASE"
mkdir -p -- "$DEST"
[[ -d "$DEST" && -w "$DEST" ]] || fail "Destination not writable: $DEST"
# Backup and restore share the operation lock within this installation.
# Do not run external QDL or nbdkit commands concurrently.
STAMP="$(date -u +%Y%m%dT%H%M%SZ)-$$"
LOG="$DEST/uno-q-edl-$MODE-$STAMP.log"
exec > >(tee -a -- "$LOG") 2>&1
printf 'UNO Q Recovery v1.5.2 | %s | UTC %s\n' "$MODE" "$(date -u +%FT%TZ)"
printf 'Destination: %s\nLog: %s\n' "$DEST" "$LOG"
printf 'SAFETY: READ ONLY toward UNO Q; eMMC user area 0 only.\n'

check_identity() {
  local attempt out line count serial
  for ((attempt=1; attempt<=24; attempt++)); do
    out=$("$QDL" list 2>&1) || out=''
    count=0; serial=''
    while IFS= read -r line; do
      if [[ "$line" =~ ^05c6:9008[[:space:]]+([^[:space:]]+)$ ]]; then
        ((count+=1)); serial="${BASH_REMATCH[1]}"
      fi
    done <<< "$out"
    if ((count==1)) && [[ "$serial" == "$SERIAL" ]]; then
      printf 'PASS: EDL serial %s (attempt %d/24)\n' "$SERIAL" "$attempt"
      return 0
    fi
    printf 'EDL identity not ready (attempt %d/24): %s\n' "$attempt" "${out:-no device}"
    ((attempt==24)) || sleep 5
  done
  fail 'Expected exactly one EDL device with matching serial; not confirmed'
}

printf '\n== Identity check ==\n'
check_identity


printf '\n== Read-only hardware capacity query ==\n'

EXPECTED_BYTES=$(nbdkit -r -U - "$PLUGIN" \
  "programmer=$PROGRAMMER" "serial=$SERIAL" storage=emmc lun=0 \
  --run 'nbdinfo --size "$uri"') ||
  fail 'Read-only hardware capacity query failed'

supported_geometry "$EXPECTED_BYTES" ||
  fail "Unsupported eMMC capacity: $EXPECTED_BYTES"

TOTAL_SECTORS=$((EXPECTED_BYTES / SECTOR_SIZE))
TOTAL_CHUNKS=$(((TOTAL_SECTORS + CHUNK_SECTORS - 1) / CHUNK_SECTORS))

printf 'PASS: eMMC capacity %s bytes\n' "$EXPECTED_BYTES"
printf 'PASS: %s sectors in %s chunks\n' "$TOTAL_SECTORS" "$TOTAL_CHUNKS"

printf '\n== Waiting for EDL after capacity query ==\n'
check_identity


printf '\n== Read-only QDL probe ==\n'
WORK=$(mktemp -d "$DEST/.edl-temp.XXXXXXXX") || fail 'Cannot create temporary directory'
"$QDL" --storage=emmc --serial="$SERIAL" --skip-reset \
  "$PROGRAMMER" read 0/0+2 "$WORK/probe.bin" \
  || fail 'QDL 1 KiB read failed'
[[ $(stat -c %s -- "$WORK/probe.bin") -eq 1024 ]] || fail 'QDL probe length incorrect'
printf 'PASS: 1024 bytes read from eMMC user area\n'
check_identity

if [[ "$MODE" == '--verify-device' ]]; then
  printf '\n== Checking reference image and its checksum ==\n'
  [[ "$VERIFY_IMAGE" == /* ]] || fail 'Image path must be absolute'
  [[ -f "$VERIFY_IMAGE" && -r "$VERIFY_IMAGE" && ! -L "$VERIFY_IMAGE" ]] || fail 'Reference image must be a readable regular file (not symlink)'
  VERIFY_IMAGE=$(readlink -f -- "$VERIFY_IMAGE") || fail 'Cannot resolve image path'
  [[ $(stat -c %s -- "$VERIFY_IMAGE") -eq "$EXPECTED_BYTES" ]] || fail 'Reference image length differs from expected eMMC capacity'
  MANIFEST="$VERIFY_IMAGE.sha256"
  [[ -f "$MANIFEST" && -r "$MANIFEST" && ! -L "$MANIFEST" ]] || fail 'Matching .img.sha256 manifest is required'
  # Require an exact manifest entry for this image, not arbitrary other files.
  EXPECTED_LINE=$(sha256sum -- "$VERIFY_IMAGE" | awk '{print $1}') || fail 'Cannot hash reference image'
  [[ $(wc -l < "$MANIFEST") -eq 1 ]] || fail 'Expected a single-line checksum manifest'
  STORED_ENTRY=$(cat -- "$MANIFEST")
  [[ "$STORED_ENTRY" == "$EXPECTED_LINE  $(basename -- "$VERIFY_IMAGE")" ]] || fail 'Image name or SHA-256 differs from stored checksum'
  printf 'PASS: image size and SHA-256 verified locally\n'
  printf 'Reference: %s\n' "$VERIFY_IMAGE"
  printf '\n== Independent read-only physical eMMC comparison ==\n'
  printf 'Reading %d sectors in %d chunks. Keep device in EDL; do not run other QDL tools.\n' "$TOTAL_SECTORS" "$TOTAL_CHUNKS"
  start=0; chunk=0
  while ((start < TOTAL_SECTORS)); do
    count=$CHUNK_SECTORS
    if ((TOTAL_SECTORS-start < count)); then count=$((TOTAL_SECTORS-start)); fi
    bytes=$((count * SECTOR_SIZE))
    offset=$((start * SECTOR_SIZE))
    ((chunk+=1))
    printf '\n[%d/%d] Verify sector %d, %d sectors (%d bytes)\n' "$chunk" "$TOTAL_CHUNKS" "$start" "$count" "$bytes"
    rm -f -- "$WORK/chunk.bin"
    "$QDL" --storage=emmc --serial="$SERIAL" --skip-reset \
      "$PROGRAMMER" read "0/$start+$count" "$WORK/chunk.bin" \
      || fail "QDL read failed at chunk $chunk; verification INCOMPLETE"
    [[ -f "$WORK/chunk.bin" && $(stat -c %s -- "$WORK/chunk.bin") -eq "$bytes" ]] \
      || fail "Read size mismatch at chunk $chunk; verification INCOMPLETE"
    if ! cmp -s -n "$bytes" -i "$offset":0 -- "$VERIFY_IMAGE" "$WORK/chunk.bin"; then
      printf 'MISMATCH: chunk %d; reference byte offset %d; sector %d\n' "$chunk" "$offset" "$start" >&2
      cmp -n "$bytes" -i "$offset":0 -- "$VERIFY_IMAGE" "$WORK/chunk.bin" >&2 || true
      fail 'Physical eMMC differs from image; stopped at first mismatching chunk'
    fi
    printf 'PASS: chunk %d/%d matches\n' "$chunk" "$TOTAL_CHUNKS"
    start=$((start+count))
  done
  check_identity
  printf '\nPASS: FULL DEVICE VERIFICATION COMPLETE — all %d chunks matched.\n' "$TOTAL_CHUNKS"
  printf 'Reference image: %s\nLog: %s\n' "$VERIFY_IMAGE" "$LOG"
  printf 'NO PHYSICAL EMMC WRITES WERE REQUESTED.\n'
  exit 0
fi

if [[ "$MODE" == '--preflight' ]]; then
  printf '\nPASS: PREFLIGHT COMPLETE. No backup created; no eMMC writes.\n'
  exit 0
fi

printf '\n== Laptop storage check ==\n'
FREE=$(df -PB1 -- "$DEST" | awk 'NR==2 {print $4}')
[[ "$FREE" =~ ^[0-9]+$ ]] || fail 'Could not determine free disk space'
# Require enough for full output plus a 64 MiB temporary chunk and 1 GiB margin.
REQUIRED=$((EXPECTED_BYTES + CHUNK_SECTORS*SECTOR_SIZE + 1073741824))
((FREE >= REQUIRED)) || fail "Insufficient free space: $FREE bytes; need at least $REQUIRED"
printf 'PASS: %s bytes free; %s required\n' "$FREE" "$REQUIRED"

IMAGE="$DEST/uno-q-emmc-edl-$STAMP.img"
PARTIAL="$IMAGE.partial"
MANIFEST="$IMAGE.sha256"
[[ ! -e "$IMAGE" && ! -e "$PARTIAL" && ! -e "$MANIFEST" ]] || fail 'Output file collision'
printf '\nOutput image: %s\n' "$IMAGE"
printf 'Reading %d sectors in %d chunks; do not run other QDL tools concurrently.\n' "$TOTAL_SECTORS" "$TOTAL_CHUNKS"
printf 'This may take a considerable time. If interrupted, the .partial file is NOT a verified backup.\n'

# Create a brand-new output, never truncate or overwrite any earlier backup.
( set -o noclobber; : > "$PARTIAL" ) || fail 'Cannot create new partial image'
start=0; chunk=0
while ((start < TOTAL_SECTORS)); do
  count=$CHUNK_SECTORS
  if ((TOTAL_SECTORS-start < count)); then count=$((TOTAL_SECTORS-start)); fi
  bytes=$((count * SECTOR_SIZE))
  ((chunk+=1))
  printf '\n[%d/%d] Read sector %d, %d sectors (%d bytes)\n' "$chunk" "$TOTAL_CHUNKS" "$start" "$count" "$bytes"
  rm -f -- "$WORK/chunk.bin"
  "$QDL" --storage=emmc --serial="$SERIAL" --skip-reset \
    "$PROGRAMMER" read "0/$start+$count" "$WORK/chunk.bin" \
    || fail "QDL read failed at chunk $chunk; partial image retained"
  [[ -f "$WORK/chunk.bin" ]] || fail "Missing read result at chunk $chunk"
  [[ $(stat -c %s -- "$WORK/chunk.bin") -eq "$bytes" ]] \
    || fail "Incorrect chunk length at chunk $chunk"
  # Seek/write ONLY to laptop output file; no device write is performed.
  dd if="$WORK/chunk.bin" of="$PARTIAL" bs=512 seek="$start" \
    conv=notrunc,fsync status=none \
    || fail "Laptop disk write failed at chunk $chunk"
  actual=$(stat -c %s -- "$PARTIAL")
  [[ "$actual" -eq $(((start+count)*SECTOR_SIZE)) ]] \
    || fail "Partial image length mismatch at chunk $chunk"
  printf 'PASS: chunk %d/%d captured\n' "$chunk" "$TOTAL_CHUNKS"
  start=$((start+count))
done

[[ $(stat -c %s -- "$PARTIAL") -eq "$EXPECTED_BYTES" ]] || fail 'Final image length mismatch'
printf '\n== Calculating SHA-256 of completed image ==\n'
( cd -- "$DEST" && sha256sum -- "$(basename -- "$PARTIAL")" ) > "$WORK/checksum.partial"
# Verify before publishing: checksum file references the .partial name.
( cd -- "$DEST" && sha256sum -c -- "$WORK/checksum.partial" ) || fail 'Final image checksum verification failed'
mv -n -- "$PARTIAL" "$IMAGE" || fail 'Could not publish final image'
[[ -f "$IMAGE" && ! -e "$PARTIAL" ]] || fail 'Final image publication failed'
( cd -- "$DEST" && sha256sum -- "$(basename -- "$IMAGE")" ) > "$MANIFEST"
( cd -- "$DEST" && sha256sum -c -- "$(basename -- "$MANIFEST")" ) || fail 'Published image checksum failed'
printf '\nPASS: EDL BACKUP COMPLETE.\nImage: %s\nChecksum: %s\nLog: %s\n' "$IMAGE" "$MANIFEST" "$LOG"
printf 'NOTE: This verifies local file integrity, NOT a second independent physical eMMC read.\n'
printf 'NOTE: eMMC boot0/boot1/RPMB are NOT included in this user-area image.\n'
printf 'NO PHYSICAL EMMC WRITES WERE REQUESTED.\n'
