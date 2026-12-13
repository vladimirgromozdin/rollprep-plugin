#!/usr/bin/env python3
"""Time Rust and Python engines on synthetic BMP fixtures.

Used to verify the optimization plan's impact concretely. Not part of
test_all.sh - run manually:

    python3 scripts/test_engine_benchmark_rust.py
"""
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY_ENGINE = ROOT / "RollPrep.lrplugin" / "engine_py" / "rollprep_engine.py"
RUST_ENGINE = ROOT / "engine" / "target" / "release" / "rollprep-engine"


def load_helpers():
    spec = importlib.util.spec_from_file_location(
        "_engine_helpers", ROOT / "scripts" / "test_engine_py.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def build_fixtures(helpers, tmp, repeat=5):
    cases = []

    def add_many(case_id, generator, copies):
        for index in range(copies):
            bmp_path = tmp / ("%s-%02d.bmp" % (case_id, index))
            generator(bmp_path)
            cases.append({"id": "%s-%02d" % (case_id, index), "path": str(bmp_path)})

    add_many("frame-ok", helpers.synthetic_negative, repeat)
    add_many("low-texture", helpers.synthetic_low_texture_frame, repeat)
    add_many("internal-decoy", helpers.synthetic_internal_rectangle_decoy, repeat)
    add_many("square", helpers.synthetic_square_negative, repeat)
    add_many("half-frame", helpers.synthetic_half_frame_negative, repeat)
    add_many("rotated", lambda path: helpers.synthetic_rotated_negative(path, 1.5), repeat)
    return cases


def write_manifest(tmp, cases):
    manifest = {
        "version": 1,
        "settings": {
            "format": "auto",
            "target": "inside_image",
            "insetPercent": 1.0,
            "minConfidence": 0.5,
            "maxRotationDegrees": 10.0,
            "saveCandidates": False,
            "stabilizeRoll": False,
        },
        "photos": cases,
    }
    manifest_path = tmp / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    return manifest_path


def time_engine(cmd, manifest_path):
    start = time.perf_counter()
    proc = subprocess.run(
        cmd + [str(manifest_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    elapsed = time.perf_counter() - start
    if proc.returncode != 0:
        raise SystemExit("Engine failed:\n%s\n%s" % (proc.stdout, proc.stderr))
    response = json.loads(proc.stdout)
    return elapsed, response


def main():
    helpers = load_helpers()
    with tempfile.TemporaryDirectory() as tmp_name:
        tmp = Path(tmp_name)
        cases = build_fixtures(helpers, tmp, repeat=6)
        manifest_path = write_manifest(tmp, cases)
        total = len(cases)

        print("Fixtures: %d images" % total)
        print()

        if shutil.which("cargo") and RUST_ENGINE.exists():
            rust_elapsed, _ = time_engine([str(RUST_ENGINE)], manifest_path)
            print(
                "Rust:   %6.3f s total | %6.1f ms/image | %5.1f images/sec"
                % (rust_elapsed, rust_elapsed * 1000 / total, total / rust_elapsed)
            )
        else:
            print("Rust:   (skipped, binary not built)")

        py_elapsed, _ = time_engine([sys.executable, str(PY_ENGINE)], manifest_path)
        print(
            "Python: %6.3f s total | %6.1f ms/image | %5.1f images/sec"
            % (py_elapsed, py_elapsed * 1000 / total, total / py_elapsed)
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
