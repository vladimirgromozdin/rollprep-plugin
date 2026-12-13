#!/bin/sh
# Build both macOS release engines and package the release zip locally.
#
#   scripts/build_release_binaries.sh [extra package_release.py args]
#
# Example: scripts/build_release_binaries.sh --expect-tag v0.5.0-rc.1
# Output: dist/RollPrep-<version>-mac.zip and its .sha256. The binaries are
# unsigned unless you sign them yourself; see docs/release.md.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [ "$(uname -s)" != "Darwin" ]; then
  echo "build_release_binaries.sh must run on macOS (needs the Apple linker/SDK)" >&2
  exit 1
fi

if ! command -v cargo >/dev/null 2>&1; then
  echo "cargo not found. Install Rust from https://rustup.rs and retry." >&2
  exit 1
fi

: "${MACOSX_DEPLOYMENT_TARGET:=11.0}"
export MACOSX_DEPLOYMENT_TARGET

ARM64_TARGET=aarch64-apple-darwin
X64_TARGET=x86_64-apple-darwin

if command -v rustup >/dev/null 2>&1; then
  rustup target add "$ARM64_TARGET" "$X64_TARGET"
fi

cargo build --manifest-path engine/Cargo.toml --release --locked --target "$ARM64_TARGET"
cargo build --manifest-path engine/Cargo.toml --release --locked --target "$X64_TARGET"

python3 scripts/package_release.py \
  --arm64 "engine/target/$ARM64_TARGET/release/rollprep-engine" \
  --x64 "engine/target/$X64_TARGET/release/rollprep-engine" \
  "$@"
