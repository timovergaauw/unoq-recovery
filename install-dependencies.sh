#!/usr/bin/env bash
set -euo pipefail
umask 077

BASE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
DEP="$BASE/dependencies"

fail() {
    printf 'ERROR: %s\n' "$*" >&2
    exit 1
}

[[ "$EUID" -ne 0 ]] ||
    fail "Run as normal user, not root"

echo "=== UNO Q recovery dependency installer ==="

for cmd in python3 meson ninja pkg-config git tar zstd \
           sha256sum cc nbdkit nbdinfo flock stat cmp
do
    command -v "$cmd" >/dev/null 2>&1 ||
        fail "Missing dependency: $cmd"
done

(
    cd "$DEP"
    sha256sum --strict -c SHA256SUMS
)

LOCK="$BASE/.uno-q-edl-exclusive.lock"

[[ ! -L "$LOCK" ]] ||
    fail "Refusing symlinked operation lock"

if [[ -e "$LOCK" ]]; then
    [[ -f "$LOCK" && -O "$LOCK" ]] ||
        fail "Unsafe operation lock"
fi

exec 9>>"$LOCK"

flock -n 9 ||
    fail "Another recovery or installation operation is running"

QDL="$BASE/vendor/qdl"
PLUGIN="$BASE/plugin-experiments/qdl-no-reset"

STATE="$BASE/.dependency-install-state"
QDL_BIN="$QDL/build/qdl"
PLUGIN_BIN="$PLUGIN/build-no-reset/nbdkit-qdl-plugin.so"

for parent in "$BASE/vendor" "$BASE/plugin-experiments"
do
    [[ ! -L "$parent" ]] ||
        fail "Symlinked dependency parent: $parent"

    if [[ -e "$parent" ]]; then
        [[ -d "$parent" && -O "$parent" ]] ||
            fail "Unsafe dependency parent: $parent"
    fi
done

for target in "$QDL" "$PLUGIN"
do
    [[ ! -L "$target" ]] ||
        fail "Symlinked dependency directory: $target"

    if [[ -e "$target" ]]; then
        [[ -d "$target" && -O "$target" ]] ||
            fail "Unsafe dependency directory: $target"
    fi
done

[[ ! -L "$STATE" ]] ||
    fail "Symlinked installation state"

if [[ -e "$STATE" ]]; then
    [[ -f "$STATE" && -O "$STATE" ]] ||
        fail "Unsafe installation state"
fi

fingerprint() {
    (
        cd "$BASE"

        sha256sum --             dependencies/SHA256SUMS             dependencies/qdl-source.tar.gz             dependencies/qdl-no-reset.patch dependencies/qdl-transfer-progress.patch             vendor/qdl/build/qdl             plugin-experiments/qdl-no-reset/build-no-reset/nbdkit-qdl-plugin.so
    )
}

validate_binaries() {
    [[ ! -L "$QDL/build" &&
       ! -L "$PLUGIN/build-no-reset" ]] || return 1

    [[ -f "$QDL_BIN" && -x "$QDL_BIN" &&
       ! -L "$QDL_BIN" ]] || return 1

    [[ -f "$PLUGIN_BIN" && -r "$PLUGIN_BIN" &&
       ! -L "$PLUGIN_BIN" ]] || return 1

    "$QDL_BIN" --help >/dev/null 2>&1 || return 1

    LC_ALL=C grep -aFq 'UNOQ_TRANSFER: sectors=' "$QDL_BIN" ||
        return 1

    nbdkit --dump-plugin "$PLUGIN_BIN"         >/dev/null 2>&1 || return 1

    local output

    if output=$(nbdkit -f -r -U - "$PLUGIN_BIN"         programmer=/nonexistent.elf         --run true 2>&1); then
        return 1
    fi

    [[ "$output" == *"the 'serial' parameter is required"* ]]
}

if [[ "${1:-}" == "--verify-existing" ]]; then
    [[ "$#" -eq 1 ]] ||
        fail "Unexpected arguments"

    echo "=== Verify existing dependency installation ==="

    (
        cd "$QDL"

        export GIT_CEILING_DIRECTORIES="$BASE/vendor"

        git apply --reverse --check "$DEP/qdl-transfer-progress.patch"
    ) || fail "Installed transfer progress patch verification failed"


    (
        cd "$PLUGIN"

        export GIT_CEILING_DIRECTORIES="$BASE/plugin-experiments"

        git apply --reverse --check "$DEP/qdl-no-reset.patch"
    ) || fail "Installed source patch verification failed"

    validate_binaries ||
        fail "Existing binary validation failed"

    TEMP_STATE=$(mktemp "$BASE/.dependency-state-XXXXXXXX")

    trap 'rm -f -- "$TEMP_STATE"' EXIT

    fingerprint > "$TEMP_STATE"
    chmod 600 "$TEMP_STATE"

    mv -- "$TEMP_STATE" "$STATE"

    echo "PASS: Existing dependencies verified and registered"
    echo "No rebuild required."
    exit 0
fi

[[ "$#" -eq 0 ]] ||
    fail "Unknown installer arguments"

if [[ -f "$STATE" ]]; then
    if current=$(fingerprint) &&
       [[ "$current" == "$(cat -- "$STATE")" ]] &&
       validate_binaries; then

        echo "PASS: Existing dependency installation verified"
        echo "No rebuild required."
        exit 0
    fi
fi

# Preserve previous or incomplete installations.
# Never recursively delete an existing dependency tree.

if [[ -e "$QDL" || -e "$PLUGIN" || -e "$STATE" ]]; then
    SAVED=$(mktemp -d "$BASE/.dependency-preserved-XXXXXXXX")

    echo "Preserving previous installation: $SAVED"

    if [[ -e "$STATE" ]]; then
        mv -- "$STATE" "$SAVED/install-state"
    fi

    if [[ -e "$QDL" ]]; then
        mv -- "$QDL" "$SAVED/qdl"
    fi

    if [[ -e "$PLUGIN" ]]; then
        mv -- "$PLUGIN" "$SAVED/qdl-no-reset"
    fi
fi

WORK="$(mktemp -d "$BASE/.dependency-build-XXXXXXXX")"

cleanup() {
    rm -rf -- "$WORK"
}

trap cleanup EXIT

mkdir "$WORK/original" "$WORK/modified"

echo "=== Extract original QDL source ==="

tar -xzf "$DEP/qdl-source.tar.gz" \
    -C "$WORK/original"

echo "=== Extract modified plugin source ==="

tar -xzf "$DEP/qdl-source.tar.gz" \
    -C "$WORK/modified"

(
    cd "$WORK/original/qdl"

    export GIT_CEILING_DIRECTORIES="$WORK/original"

    git apply --check "$DEP/qdl-transfer-progress.patch"
    git apply --verbose "$DEP/qdl-transfer-progress.patch"

    grep -Fq 'UNOQ_TRANSFER: sectors=' src/firehose.c ||
        fail "Native transfer reporting missing"

    git apply --reverse --check "$DEP/qdl-transfer-progress.patch" ||
        fail "Transfer progress patch verification failed"

    echo "PASS: Native transfer reporting patch verified"
)

(
    cd "$WORK/modified/qdl"

    export GIT_CEILING_DIRECTORIES="$WORK/modified"

    git apply --check "$DEP/qdl-no-reset.patch"
    git apply --verbose "$DEP/qdl-no-reset.patch"

    PATCHED="src/nbdkit-qdl-plugin.c"

    grep -Fq "the 'serial' parameter is required" "$PATCHED" ||
        fail "Mandatory serial protection missing after patch"

    grep -Fq 'qdl_open(d, config_serial)' "$PATCHED" ||
        fail "Serial-specific device selection missing"

    grep -Fq 'config_serial = value;' "$PATCHED" ||
        fail "Serial configuration missing"

    grep -Fq 'sector_size != 512' "$PATCHED" ||
        fail "Sector size protection missing"

    git apply --reverse --check "$DEP/qdl-no-reset.patch" ||
        fail "Complete patch application could not be verified"

    echo "PASS: Complete no-reset safety patch verified"
)

mkdir -p "$BASE/vendor"
mkdir -p "$BASE/plugin-experiments"

mv -- "$WORK/original/qdl" "$QDL"
mv -- "$WORK/modified/qdl" "$PLUGIN"

echo "=== Build original QDL ==="

meson setup "$QDL/build" "$QDL"

meson compile -C "$QDL/build"

echo "=== Build modified no-reset plugin ==="

meson setup "$PLUGIN/build-no-reset" "$PLUGIN"

meson compile -C "$PLUGIN/build-no-reset"

test -x "$QDL/build/qdl" ||
    fail "QDL executable not produced"

test -f "$PLUGIN/build-no-reset/nbdkit-qdl-plugin.so" ||
    fail "Modified plugin not produced"

echo "=== Validate installed dependencies ==="

validate_binaries ||
    fail "Installed dependency validation failed"

fingerprint > "$WORK/install-state"

chmod 600 "$WORK/install-state"

mv -- "$WORK/install-state" "$STATE"

echo "=== Installed dependency fingerprints ==="

cat -- "$STATE"

echo "PASS: Dependency installation complete"
echo "No firmware downloaded."
echo "No hardware accessed."
