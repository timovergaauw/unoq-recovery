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
           sha256sum cc nbdkit nbdinfo
do
    command -v "$cmd" >/dev/null 2>&1 ||
        fail "Missing dependency: $cmd"
done

(
    cd "$DEP"
    sha256sum --strict -c SHA256SUMS
)

QDL="$BASE/vendor/qdl"
PLUGIN="$BASE/plugin-experiments/qdl-no-reset"

for target in "$QDL" "$PLUGIN"
do
    [[ ! -e "$target" && ! -L "$target" ]] ||
        fail "Destination already exists: $target"
done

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
    cd "$WORK/modified/qdl"

    git apply --check "$DEP/qdl-no-reset.patch"
    git apply "$DEP/qdl-no-reset.patch"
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

echo "=== Installed dependency fingerprints ==="

sha256sum \
    "$QDL/build/qdl" \
    "$PLUGIN/build-no-reset/nbdkit-qdl-plugin.so"

echo "PASS: Dependency installation complete"
echo "No firmware downloaded."
echo "No hardware accessed."
