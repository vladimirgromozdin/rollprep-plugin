#!/bin/sh
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ARCH="$(uname -m)"

case "$ARCH" in
  arm64|aarch64)
    TARGET_SUBDIR="mac-arm64"
    ;;
  x86_64|amd64)
    TARGET_SUBDIR="mac-x64"
    ;;
  *)
    echo "Unsupported macOS architecture: $ARCH" >&2
    exit 2
    ;;
esac

cd "$ROOT/engine"
cargo build --release --locked

TARGET_DIR="$ROOT/RollPrep.lrplugin/bin/$TARGET_SUBDIR"
mkdir -p "$TARGET_DIR"

# The Lua plugin invokes `rollprep-engine`, a shell stub that prefers a
# sibling native binary at `rollprep-engine-native` and otherwise falls
# back to the Python engine. Install the Rust binary under the -native
# suffix so the stub keeps its fallback behavior.
cp "$ROOT/engine/target/release/rollprep-engine" "$TARGET_DIR/rollprep-engine-native"
chmod +x "$TARGET_DIR/rollprep-engine-native"

echo "Installed Rust engine at RollPrep.lrplugin/bin/$TARGET_SUBDIR/rollprep-engine-native"
