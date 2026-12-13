#!/usr/bin/env python3
"""Smoke-test a packaged RollPrep release zip on macOS.

    python3 scripts/smoke_release_zip.py dist/RollPrep-0.4.0-mac.zip

Extracts the zip, writes a synthetic negative and a version-1 manifest, then
runs each architecture's launcher stub from the extracted plugin:

- bin/mac-arm64/rollprep-engine directly (Apple Silicon hosts), and
- `arch -x86_64 /bin/sh bin/mac-x64/rollprep-engine` (skipped with a warning
  when Rosetta is not installed; run directly on Intel hosts).

Each run must return status "ok" with diagnostics.engineVersion equal to
"rust-v<Info.lua version>". The release zip ships no Python engine, so a
matching Rust version proves the bundled native binary ran.

On non-macOS hosts it prints `SKIP: ...` and exits 0. For the packaging tests,
ROLLPREP_SMOKE_ALLOW_NON_MAC=1 runs both stubs with /bin/sh on any POSIX host
and skips the Mach-O header checks.
"""
import importlib.util
import json
import os
import platform
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


SCRIPTS_DIR = Path(__file__).resolve().parent
PLUGIN_DIR_NAME = "RollPrep.lrplugin"
ENGINE_TIMEOUT_SECONDS = 300
SMOKE_SETTINGS = {
    "format": "35mm",
    "target": "inside_image",
    "insetMode": "percent",
    "insetPercent": 1.0,
    "minConfidence": 0.65,
    "maxRotationDegrees": 10.0,
    "saveCandidates": True,
}


class SmokeError(Exception):
    pass


def load_script(name):
    path = SCRIPTS_DIR / ("%s.py" % name)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return module


def extract_zip(zip_path, destination):
    """Extract with POSIX permissions preserved (zipfile drops them by default)."""
    destination = Path(destination).resolve()
    with zipfile.ZipFile(str(zip_path)) as archive:
        names = archive.namelist()
        engine_py = [name for name in names if name.startswith(PLUGIN_DIR_NAME + "/engine_py/")]
        if engine_py:
            raise SmokeError("release zip must not ship engine_py/ (found %s)" % engine_py[0])
        for info in archive.infolist():
            target = (destination / info.filename).resolve()
            if destination not in target.parents:
                raise SmokeError("unsafe path in zip: %s" % info.filename)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(info))
            mode = stat.S_IMODE(info.external_attr >> 16)
            if mode:
                target.chmod(mode)
    return destination


def write_sample(work_dir):
    helpers = load_script("test_engine_py")
    bmp_path = work_dir / "smoke.bmp"
    helpers.synthetic_negative(bmp_path)
    if Path(helpers.SIPS).exists():
        jpeg_path = work_dir / "smoke.jpg"
        helpers.convert_to_jpeg(bmp_path, jpeg_path)
        return jpeg_path
    return bmp_path


def write_manifest(work_dir, image_path):
    manifest_path = work_dir / "manifest.json"
    manifest = {
        "version": 1,
        "settings": dict(SMOKE_SETTINGS),
        "photos": [{"id": "smoke", "path": str(image_path)}],
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest_path


def check_response(stdout, expected_engine_version):
    try:
        response = json.loads(stdout)
    except ValueError:
        raise SmokeError("engine output is not JSON: %r" % stdout[:300])
    if response.get("version") != 1:
        raise SmokeError("unexpected response version: %r" % response.get("version"))
    results = response.get("results") or []
    if len(results) != 1:
        raise SmokeError("expected exactly one result, got %d" % len(results))
    result = results[0]
    if result.get("status") != "ok":
        raise SmokeError("expected status ok, got %r (%s)" % (result.get("status"), result.get("reason", "")))
    actual = (result.get("diagnostics") or {}).get("engineVersion")
    if actual != expected_engine_version:
        raise SmokeError("engineVersion %r does not match %r" % (actual, expected_engine_version))
    return actual


def run_engine(label, command, expected_engine_version):
    try:
        proc = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
            timeout=ENGINE_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        raise SmokeError("%s: engine timed out after %ds" % (label, ENGINE_TIMEOUT_SECONDS))
    if proc.returncode != 0:
        raise SmokeError("%s: engine exited %d: %s" % (label, proc.returncode, proc.stderr.strip()))
    try:
        version = check_response(proc.stdout, expected_engine_version)
    except SmokeError as exc:
        raise SmokeError("%s: %s" % (label, exc))
    print("PASS %s: status ok, engineVersion %s" % (label, version))


def _succeeds(command):
    try:
        return subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False).returncode == 0
    except OSError:
        return False


def apple_silicon_host():
    if platform.machine() == "arm64":
        return True
    # An x86_64 Python may be running under Rosetta.
    try:
        out = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, check=False)
    except OSError:
        return False
    return out.stdout.strip() == "1"


def plan_runs(plugin_dir, manifest_path, on_mac):
    arm64_stub = plugin_dir / "bin" / "mac-arm64" / "rollprep-engine"
    x64_stub = plugin_dir / "bin" / "mac-x64" / "rollprep-engine"
    if not on_mac:
        return [
            ("arm64", ["/bin/sh", str(arm64_stub), str(manifest_path)]),
            ("x86_64", ["/bin/sh", str(x64_stub), str(manifest_path)]),
        ]
    runs = []
    if apple_silicon_host():
        runs.append(("arm64", [str(arm64_stub), str(manifest_path)]))
        if _succeeds(["/usr/bin/arch", "-x86_64", "/usr/bin/true"]):
            runs.append(("x86_64", ["/usr/bin/arch", "-x86_64", "/bin/sh", str(x64_stub), str(manifest_path)]))
        else:
            print("WARNING: Rosetta 2 is not available; skipping the x86_64 engine run", file=sys.stderr)
    else:
        print("WARNING: Intel host cannot run the arm64 engine; skipping it", file=sys.stderr)
        runs.append(("x86_64", [str(x64_stub), str(manifest_path)]))
    return runs


def smoke(zip_path, on_mac):
    release_version = load_script("release_version")
    with tempfile.TemporaryDirectory(prefix="rollprep-smoke-") as tmp:
        tmp = Path(tmp)
        root = extract_zip(zip_path, tmp / "unzipped")
        plugin_dir = root / PLUGIN_DIR_NAME
        version = release_version.plugin_version(root)
        expected = "rust-v%s" % version
        print("release zip %s: plugin version %s" % (Path(zip_path).name, version))

        for arch_dir in ("mac-arm64", "mac-x64"):
            for name in ("rollprep-engine", "rollprep-engine-native"):
                path = plugin_dir / "bin" / arch_dir / name
                if not path.is_file():
                    raise SmokeError("missing %s" % path.relative_to(root))
                if not os.access(str(path), os.X_OK):
                    raise SmokeError("%s is not executable after extraction" % path.relative_to(root))
        if on_mac:
            package_release = load_script("package_release")
            try:
                package_release.validate_macho(plugin_dir / "bin" / "mac-arm64" / "rollprep-engine-native", "arm64")
                package_release.validate_macho(plugin_dir / "bin" / "mac-x64" / "rollprep-engine-native", "x64")
            except package_release.PackageError as exc:
                raise SmokeError(str(exc))

        work_dir = tmp / "work"
        work_dir.mkdir()
        manifest_path = write_manifest(work_dir, write_sample(work_dir))
        runs = plan_runs(plugin_dir, manifest_path, on_mac)
        for label, command in runs:
            run_engine(label, command, expected)
        if not runs:
            raise SmokeError("no engine architecture could be run on this host")
        print("release zip smoke test OK (%d architecture%s)" % (len(runs), "" if len(runs) == 1 else "s"))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: smoke_release_zip.py RollPrep-<version>-mac.zip", file=sys.stderr)
        return 2
    on_mac = sys.platform == "darwin"
    if not on_mac and os.environ.get("ROLLPREP_SMOKE_ALLOW_NON_MAC") != "1":
        print("SKIP: release zip smoke test requires macOS (host is %s)" % sys.platform)
        return 0
    try:
        smoke(Path(argv[0]), on_mac)
    except SmokeError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
