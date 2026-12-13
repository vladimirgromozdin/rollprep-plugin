#!/bin/sh
# A full run needs Rust, Python 3 and a Lua 5.1 interpreter.
set -eu
cd "$(dirname "$0")/.."
if ! command -v lua5.1 >/dev/null && ! command -v luajit >/dev/null && ! command -v lua >/dev/null; then
  echo "Install Lua 5.1 or LuaJIT before running the Lightroom tests." >&2
  exit 1
fi

cargo test --manifest-path engine/Cargo.toml --locked
python3 scripts/check_lua_static.py
python3 scripts/test_lua_workflow_static.py
python3 scripts/test_update_check.py
python3 scripts/test_lua_plugin_units.py
python3 scripts/test_engine_runner.py
python3 scripts/test_preview_pipeline.py
python3 scripts/test_crop_geometry.py
python3 scripts/test_engine_py.py
# The parity test builds the native engine in release mode for the following checks.
python3 scripts/test_engine_parity.py
python3 scripts/test_tight_crops.py --native
python3 scripts/test_tilted_mask_cleanup.py
python3 scripts/test_boundary_polarity.py
python3 scripts/test_rounded_corners.py
python3 scripts/test_curved_boundaries.py
python3 scripts/test_release_version.py
python3 scripts/test_third_party_licenses.py
python3 scripts/test_package_release.py
python3 scripts/test_distribution.py
