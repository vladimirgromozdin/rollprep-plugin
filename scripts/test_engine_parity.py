#!/usr/bin/env python3
"""Real Python vs Rust engine parity test.

Generates synthetic BMP fixtures (both engines decode BMP directly without
needing /usr/bin/sips) and asserts that the Rust engine returns
substantively the same crop and status as the Python development engine.
"""
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY_ENGINE = ROOT / "RollPrep.lrplugin" / "engine_py" / "rollprep_engine.py"
RUST_ENGINE = ROOT / "engine" / "target" / "release" / "rollprep-engine"


# Degrees. The engines step the angle by a quarter of a degree at the finest.
ANGLE_TOLERANCE = 0.25
# The "rotated" fixture is tilted by 1.5 degrees; turning the preview by -1.5
# makes its frame level.
EXPECTED_ANGLES = {"rotated": -1.5}


def load_helpers():
    spec = importlib.util.spec_from_file_location(
        "_engine_helpers", ROOT / "scripts" / "test_engine_py.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def run_engine(engine_cmd, manifest_path):
    proc = subprocess.run(
        engine_cmd + [str(manifest_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(
            "Engine failed: %s\nstdout: %s\nstderr: %s"
            % (" ".join(engine_cmd), proc.stdout, proc.stderr)
        )
    return json.loads(proc.stdout)


def fixture_cases(helpers, tmp):
    cases = []

    def add(case_id, generator):
        bmp_path = tmp / ("%s.bmp" % case_id)
        generator(bmp_path)
        cases.append({"id": case_id, "path": str(bmp_path)})

    add("frame-ok", helpers.synthetic_negative)
    add("low-texture", helpers.synthetic_low_texture_frame)
    add("internal-decoy", helpers.synthetic_internal_rectangle_decoy)
    add("square", helpers.synthetic_square_negative)
    add("half-frame", helpers.synthetic_half_frame_negative)
    add("blank", helpers.synthetic_blank)
    add("rotated", lambda path: helpers.synthetic_rotated_negative(path, 1.5))
    return cases


def write_manifest(tmp, cases, settings_overrides=None):
    settings = {
        "format": "auto",
        "target": "inside_image",
        "insetPercent": 1.0,
        "minConfidence": 0.5,
        "maxRotationDegrees": 10.0,
        "saveCandidates": True,
        "stabilizeRoll": False,
    }
    if settings_overrides:
        settings.update(settings_overrides)
    manifest = {
        "version": 1,
        "settings": settings,
        "photos": cases,
    }
    manifest_path = tmp / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    return manifest_path


ROLL_SIZE = 5  # stabilize_roll needs at least 5 OK crops in both engines.


def check_roll_setups():
    """Mirror the Rust roll_tests directly, without rendering extra full rolls."""
    sys.path.insert(0, str(PY_ENGINE.parent))
    from rollprep.batch import stabilize_roll

    def roll(*insets):
        return [
            {"id": str(i), "status": "ok", "confidence": 0.92,
             "crop": {"left": x, "top": x, "right": 1 - x, "bottom": 1 - x, "angleDegrees": i}}
            for i, x in enumerate(insets)
        ]

    settings = {"stabilizeRoll": True}
    mixed = roll(.10, .30, .095, .305, .105, .295, .20)
    original = json.loads(json.dumps(mixed))
    stabilize_roll(mixed, {"stabilizeRoll": False})
    assert mixed == original
    stabilize_roll(mixed, settings)
    assert mixed[:6] == original[:6], mixed
    assert mixed[6].get("reason") == "Roll outlier: crop could not be verified against either setup"
    assert mixed[6].get("reasonCode") == "roll_outlier" and "crop" not in mixed[6], mixed

    scattered = roll(.04, .07, .10, .10, .10, .13, .16, .24, .27, .30, .30, .30, .33, .36)
    stabilize_roll(scattered, settings)
    assert scattered[2]["status"] == "skipped" and scattered[6]["status"] == "ok"

    for mode in ("pair", "weak", "different-edge", "duplicate-id", "verified"):
        results = roll(.1, .1, .1, .1, .1, .3, .305, .295)
        if mode == "pair":
            results.pop()
        if mode == "weak":
            results[7]["confidence"] = .72
        if mode == "different-edge":
            results[7]["crop"]["bottom"] = .8
        if mode == "duplicate-id":
            results[7]["id"] = results[6]["id"]
        ignored = [{"id": "cut", "status": "skipped", "reasonCode": "boundary_unverified"},
                   {"id": "broken", "status": "failed", "reasonCode": "engine_error"}]
        results.extend(dict(r) for r in ignored)
        stabilize_roll(results, settings)
        assert results[-2:] == ignored
        assert all(r["status"] == "ok" for r in results[:5])
        for r in results[5:-2]:
            if mode == "verified":
                assert r["status"] == "ok" and r["confidence"] == .92, results
            else:
                assert r.get("reasonCode") == "roll_outlier" and "crop" not in r, results


def roll_cases(helpers, tmp):
    bmp_path = tmp / "roll-frame.bmp"
    helpers.synthetic_negative(bmp_path)
    return [{"id": "roll-%d" % index, "path": str(bmp_path)} for index in range(ROLL_SIZE)]


def check_roll_diagnostics(py_cmd, rs_cmd, helpers, tmp):
    """Lock the agreed contract: diagnostics.roll is emitted only when
    diagnostics are requested (saveCandidates), in both engines."""
    errors = []
    cases = roll_cases(helpers, tmp)
    for save_candidates in (False, True):
        run_dir = tmp / ("roll-save-%s" % str(save_candidates).lower())
        run_dir.mkdir()
        manifest_path = write_manifest(
            run_dir,
            cases,
            # No rotation search keeps the Python engine fast (~1.5s/photo).
            {"stabilizeRoll": True, "saveCandidates": save_candidates, "maxRotationDegrees": 0.0},
        )
        responses = {
            "Python": run_engine(py_cmd, manifest_path),
            "Rust": run_engine(rs_cmd, manifest_path),
        }
        distances = {}
        for engine_name, response in responses.items():
            for result in response["results"]:
                label = "%s %s saveCandidates=%s" % (result["id"], engine_name, save_candidates)
                if result["status"] != "ok":
                    errors.append("%s: roll fixture should be ok, got %s" % (label, result["status"]))
                    continue
                diagnostics = result.get("diagnostics")
                if not save_candidates:
                    if diagnostics is not None:
                        errors.append("%s: diagnostics must be omitted, got %r" % (label, diagnostics))
                    continue
                roll = (diagnostics or {}).get("roll") or {}
                if "distanceFromMedian" not in roll:
                    errors.append("%s: diagnostics.roll.distanceFromMedian missing" % label)
                    continue
                distances.setdefault(result["id"], {})[engine_name] = roll["distanceFromMedian"]
        for case_id, by_engine in distances.items():
            if len(by_engine) == 2 and abs(by_engine["Python"] - by_engine["Rust"]) > 0.01:
                errors.append("%s: roll distance mismatch %r" % (case_id, by_engine))
    return errors


def check_failed_entry_shape(py_cmd, rs_cmd, tmp):
    """Per-photo failures keep the same entry shape in both engines and do
    not abort the batch."""
    errors = []
    run_dir = tmp / "failures"
    run_dir.mkdir()
    corrupt = run_dir / "corrupt.bmp"
    corrupt.write_bytes(b"BM this is not a bitmap")
    cases = [
        {"id": "corrupt", "path": str(corrupt)},
        {"id": "missing", "path": str(run_dir / "missing.bmp")},
    ]
    manifest_path = write_manifest(run_dir, cases)
    expected_codes = {"corrupt": "engine_error", "missing": "preview_missing"}
    for engine_name, cmd in (("Python", py_cmd), ("Rust", rs_cmd)):
        results = {result["id"]: result for result in run_engine(cmd, manifest_path)["results"]}
        for case_id, reason_code in expected_codes.items():
            result = results.get(case_id)
            if result is None:
                errors.append("%s %s: missing result" % (case_id, engine_name))
                continue
            if sorted(result) != ["id", "reason", "reasonCode", "status"]:
                errors.append("%s %s: unexpected keys %s" % (case_id, engine_name, sorted(result)))
            if result.get("status") != "failed" or result.get("reasonCode") != reason_code:
                errors.append(
                    "%s %s: expected failed/%s, got %s/%s"
                    % (case_id, engine_name, reason_code, result.get("status"), result.get("reasonCode"))
                )
    return errors


BORDER_TARGETS = ("inside_image", "thin_border", "rebate")


def check_border_targets(py_cmd, rs_cmd, helpers, tmp):
    """The border options add a margin outside the detected frame.

    The plugin sends insetPercent (its "inside crop" setting) on every run. It
    belongs to the tight target only: with a border target it must not turn
    the outward margin into an inward one. Both engines must agree."""
    errors = []
    bmp_path = tmp / "border-frame.bmp"
    helpers.synthetic_negative(bmp_path)
    cases = [{"id": "border", "path": str(bmp_path)}]
    crops = {}
    for target in BORDER_TARGETS:
        run_dir = tmp / ("border-%s" % target)
        run_dir.mkdir()
        manifest_path = write_manifest(
            run_dir,
            cases,
            # What the plugin sends: the inside-crop settings ride along with
            # every target. No rotation search keeps the Python engine fast.
            {
                "format": "35mm",
                "target": target,
                "insetMode": "percent",
                "insetPercent": 2.0,
                "insetPixels": 30,
                "maskSafety": "minimal",
                "maxRotationDegrees": 0.0,
            },
        )
        for engine_name, cmd in (("Python", py_cmd), ("Rust", rs_cmd)):
            result = run_engine(cmd, manifest_path)["results"][0]
            if result["status"] != "ok":
                errors.append("border %s %s: expected ok, got %s" % (target, engine_name, result["status"]))
                continue
            crops[(engine_name, target)] = result["crop"]

    def size(crop_box):
        return (crop_box["right"] - crop_box["left"], crop_box["bottom"] - crop_box["top"])

    for engine_name in ("Python", "Rust"):
        sizes = [size(crops[(engine_name, target)]) for target in BORDER_TARGETS if (engine_name, target) in crops]
        if len(sizes) != len(BORDER_TARGETS):
            continue
        for axis, name in ((0, "width"), (1, "height")):
            tight, thin, rebate = (item[axis] for item in sizes)
            if not (tight < thin < rebate):
                errors.append(
                    "border %s %s: expected tight < thin border < rebate, got %.4f %.4f %.4f"
                    % (engine_name, name, tight, thin, rebate)
                )
    for target in BORDER_TARGETS:
        py_crop = crops.get(("Python", target))
        rs_crop = crops.get(("Rust", target))
        if not py_crop or not rs_crop:
            continue
        for key in ("left", "top", "right", "bottom"):
            if abs(py_crop[key] - rs_crop[key]) > 0.01:
                errors.append(
                    "border %s: crop.%s py=%.4f rs=%.4f" % (target, key, py_crop[key], rs_crop[key])
                )
    return errors


def compare_results(py_results, rs_results):
    assert len(py_results) == len(rs_results), (
        "result count mismatch: py=%d rs=%d" % (len(py_results), len(rs_results))
    )
    py_by_id = {result["id"]: result for result in py_results}
    rs_by_id = {result["id"]: result for result in rs_results}

    errors = []
    for case_id in py_by_id:
        py_result = py_by_id[case_id]
        rs_result = rs_by_id.get(case_id)
        if rs_result is None:
            errors.append("%s: missing from Rust output" % case_id)
            continue

        if py_result["status"] != rs_result["status"]:
            errors.append(
                "%s: status mismatch py=%s rs=%s"
                % (case_id, py_result["status"], rs_result["status"])
            )
            continue

        if py_result["status"] != "ok":
            if py_result.get("reasonCode") != rs_result.get("reasonCode"):
                errors.append(
                    "%s: reasonCode mismatch py=%s rs=%s"
                    % (case_id, py_result.get("reasonCode"), rs_result.get("reasonCode"))
                )
            continue

        for engine_name, result in (("Python", py_result), ("Rust", rs_result)):
            diagnostics = result.get("diagnostics") or {}
            if diagnostics.get("candidateCount", 0) <= 1:
                errors.append("%s %s: candidateCount should report real evaluated candidates" % (case_id, engine_name))
            if diagnostics.get("evaluatedAngleCount", 0) <= 0:
                errors.append("%s %s: evaluatedAngleCount should be positive" % (case_id, engine_name))
            candidates = result.get("candidates") or []
            if not (1 <= len(candidates) <= 5):
                errors.append("%s %s: expected 1-5 diagnostic candidates" % (case_id, engine_name))
            elif abs(candidates[0].get("confidence", 0.0) - result.get("confidence", 0.0)) > 0.0001:
                errors.append("%s %s: first candidate should be the winner" % (case_id, engine_name))

        py_crop = py_result["crop"]
        rs_crop = rs_result["crop"]
        for key in ("left", "top", "right", "bottom"):
            delta = abs(py_crop[key] - rs_crop[key])
            if delta > 0.01:
                errors.append(
                    "%s: crop.%s delta %.4f exceeds tolerance (py=%.4f rs=%.4f)"
                    % (case_id, key, delta, py_crop[key], rs_crop[key])
                )

        py_angle = float(py_crop.get("angleDegrees", 0.0))
        rs_angle = float(rs_crop.get("angleDegrees", 0.0))
        if abs(py_angle - rs_angle) > ANGLE_TOLERANCE:
            errors.append(
                "%s: crop.angleDegrees differs (py=%.2f rs=%.2f)" % (case_id, py_angle, rs_angle)
            )
        expected_angle = EXPECTED_ANGLES.get(case_id)
        if expected_angle is not None:
            for engine_name, angle in (("Python", py_angle), ("Rust", rs_angle)):
                if abs(angle - expected_angle) > ANGLE_TOLERANCE:
                    errors.append(
                        "%s %s: crop.angleDegrees %.2f, expected %.2f"
                        % (case_id, engine_name, angle, expected_angle)
                    )

        py_confidence = py_result.get("confidence", 0.0)
        rs_confidence = rs_result.get("confidence", 0.0)
        if abs(py_confidence - rs_confidence) > 0.05:
            errors.append(
                "%s: confidence delta %.3f exceeds tolerance (py=%.3f rs=%.3f)"
                % (case_id, abs(py_confidence - rs_confidence), py_confidence, rs_confidence)
            )

    return errors


def main():
    check_roll_setups()
    if not shutil.which("cargo"):
        print("Cargo not available; Rust parity skipped")
        return 0
    subprocess.run(
        ["cargo", "build", "--release", "--locked"],
        cwd=str(ROOT / "engine"),
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if not RUST_ENGINE.exists():
        raise AssertionError("Rust engine did not build at %s" % RUST_ENGINE)

    helpers = load_helpers()
    with tempfile.TemporaryDirectory() as tmp_name:
        tmp = Path(tmp_name)
        cases = fixture_cases(helpers, tmp)
        manifest_path = write_manifest(tmp, cases)

        py_cmd = [sys.executable, str(PY_ENGINE)]
        rs_cmd = [str(RUST_ENGINE)]

        py_response = run_engine(py_cmd, manifest_path)
        rs_response = run_engine(rs_cmd, manifest_path)

        assert py_response["version"] == 1, py_response
        assert rs_response["version"] == 1, rs_response

        errors = compare_results(py_response["results"], rs_response["results"])
        errors += check_roll_diagnostics(py_cmd, rs_cmd, helpers, tmp)
        errors += check_failed_entry_shape(py_cmd, rs_cmd, tmp)
        errors += check_border_targets(py_cmd, rs_cmd, helpers, tmp)
        if errors:
            for err in errors:
                print("PARITY MISMATCH:", err)
            raise AssertionError("Python vs Rust parity failed")

    print(
        "Python vs Rust parity passed (%d fixtures, roll diagnostics, failure entries, border targets)"
        % len(cases)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
