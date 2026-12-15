#!/usr/bin/env python3
"""Tests for scripts/package_release.py. Pure Python: no cargo, runs on Linux."""
import hashlib
import importlib.util
import os
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile
from unittest.mock import patch
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_RELEASE = ROOT / "scripts" / "package_release.py"
RELEASE_VERSION_TEST = ROOT / "scripts" / "test_release_version.py"
REAL_STUB = ROOT / "RollPrep.lrplugin" / "bin" / "mac-arm64" / "rollprep-engine"

CPU_ARM64 = 0x0100000C
CPU_X86_64 = 0x01000007
PREFIX = "RollPrep.lrplugin/"
STUBS = (PREFIX + "bin/mac-arm64/rollprep-engine", PREFIX + "bin/mac-x64/rollprep-engine")
NATIVES = (PREFIX + "bin/mac-arm64/rollprep-engine-native", PREFIX + "bin/mac-x64/rollprep-engine-native")


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def macho(cputype, marker):
    header = struct.pack("<IiiIIII", 0xFEEDFACF, cputype, 0, 2, 0, 0, 0) + b"\x00" * 4
    return header + marker + b"\x00" * 2048


def write_fake_repo(root):
    helpers = load_module("test_release_version", RELEASE_VERSION_TEST)
    root = Path(root)
    helpers.write_fake_repo(root, rust=None)
    plugin = root / "RollPrep.lrplugin"
    (root / "LICENSE").write_text("MIT License\n\nCopyright (c) RollPrep\n", encoding="utf-8")
    (root / "THIRD_PARTY_LICENSES").write_text("THIRD-PARTY SOFTWARE NOTICES\n", encoding="utf-8")
    (plugin / "AutoCrop.lua").write_text("-- entry\n", encoding="utf-8")
    (plugin / "Workflow.lua").write_text("return {}\n", encoding="utf-8")
    for module in (ROOT / "RollPrep.lrplugin").glob("*.lua"):
        if not (plugin / module.name).exists() and not module.name.startswith("."):
            (plugin / module.name).write_text("-- runtime file\n", encoding="utf-8")
    stub_text = REAL_STUB.read_bytes()
    for arch in ("mac-arm64", "mac-x64"):
        bin_dir = plugin / "bin" / arch
        bin_dir.mkdir(parents=True)
        stub = bin_dir / "rollprep-engine"
        stub.write_bytes(stub_text)
        stub.chmod(0o755)
        native = bin_dir / "rollprep-engine-native"
        native.write_bytes(b"STALE host build")
        native.chmod(0o755)
    engine_py = plugin / "engine_py"
    (engine_py / "rollprep_engine.py").write_text("print('py')\n", encoding="utf-8")
    (engine_py / "__pycache__").mkdir()
    (engine_py / "__pycache__" / "x.pyc").write_bytes(b"\x00pyc")
    (plugin / "__pycache__").mkdir()
    (plugin / "__pycache__" / "y.pyc").write_bytes(b"\x00pyc")
    (plugin / "stray.pyc").write_bytes(b"\x00pyc")
    for directory in (plugin, plugin / "bin", plugin / "bin" / "mac-arm64", engine_py):
        (directory / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")
    (plugin / "._AutoCrop.lua").write_bytes(b"\x00\x05\x16\x07")
    (plugin / "x.log").write_text("log\n", encoding="utf-8")
    (plugin / "scratch.tmp").write_text("tmp\n", encoding="utf-8")
    for stray in ("PrivateNotes.lua", "photo.RAW", "preview.jpg", "manifest.json", "RollPrep.log.1", "BUILD.txt"):
        (plugin / stray).write_bytes(b"private")
    (plugin / ".context").mkdir()
    (plugin / ".context" / "notes.md").write_text("private\n", encoding="utf-8")
    (plugin / ".hidden.lua").write_text("--\n", encoding="utf-8")
    return root


def write_binaries(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    arm64 = directory / "arm64-native"
    x64 = directory / "x64-native"
    arm64.write_bytes(macho(CPU_ARM64, b"ARM64-NATIVE"))
    x64.write_bytes(macho(CPU_X86_64, b"X64-NATIVE"))
    return arm64, x64


def run_package(repo, arm64, x64, out_dir, *extra, env=None):
    return subprocess.run(
        [
            sys.executable,
            str(PACKAGE_RELEASE),
            "--repo-root",
            str(repo),
            "--arm64",
            str(arm64),
            "--x64",
            str(x64),
            "--out-dir",
            str(out_dir),
        ]
        + list(extra),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
        env=env,
    )


def assert_failure(proc, out_dir, needle):
    assert proc.returncode != 0, (proc.stdout, proc.stderr)
    assert needle.lower() in proc.stderr.lower(), (needle, proc.stderr)
    leftovers = sorted(p.name for p in Path(out_dir).glob("*")) if Path(out_dir).exists() else []
    assert leftovers == [], leftovers


def test_package_contents_and_determinism():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        repo = write_fake_repo(tmp / "repo")
        arm64, x64 = write_binaries(tmp / "bins")
        out_dir = tmp / "dist"

        proc = run_package(repo, arm64, x64, out_dir)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        zip_path = out_dir / "RollPrep-0.4.0-mac.zip"
        assert proc.stdout.strip().splitlines()[-1] == str(zip_path), proc.stdout
        assert sorted(p.name for p in out_dir.iterdir()) == [
            "RollPrep-0.4.0-mac.zip",
            "RollPrep-0.4.0-mac.zip.sha256",
        ]

        digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
        sha_line = (out_dir / "RollPrep-0.4.0-mac.zip.sha256").read_text(encoding="utf-8")
        assert sha_line == "%s  RollPrep-0.4.0-mac.zip\n" % digest, sha_line

        with zipfile.ZipFile(zip_path) as archive:
            infos = {info.filename: info for info in archive.infolist()}
            names = sorted(infos)
            assert all(name.startswith(PREFIX) for name in names), names
            for name in names:
                relative = name[len(PREFIX):]
                parts = relative.split("/")
                assert not relative.startswith("engine_py"), name
                assert not any(part.startswith(".") for part in parts), name
                assert "__pycache__" not in parts, name
                assert not name.endswith((".pyc", ".log", ".tmp")), name
            expected = sorted(
                [
                    PREFIX + "BUILD.txt",
                    PREFIX + "LICENSE",
                    PREFIX + "THIRD_PARTY_LICENSES",
                ]
                + [PREFIX + f.name for f in (ROOT / "RollPrep.lrplugin").glob("*.lua") if not f.name.startswith(".")]
                + list(STUBS)
                + list(NATIVES)
            )
            assert names == expected, names
            assert archive.read(PREFIX + "BUILD.txt") == b"0.4.0\n"

            assert archive.read(NATIVES[0]) == arm64.read_bytes()
            assert archive.read(NATIVES[1]) == x64.read_bytes()
            for native in NATIVES:
                assert b"STALE" not in archive.read(native), native
            for stub in STUBS:
                assert archive.read(stub) == REAL_STUB.read_bytes(), stub
            assert archive.read(PREFIX + "LICENSE") == (repo / "LICENSE").read_bytes()
            assert archive.read(PREFIX + "THIRD_PARTY_LICENSES") == (repo / "THIRD_PARTY_LICENSES").read_bytes()

            for name, info in infos.items():
                mode = info.external_attr >> 16
                assert info.create_system == 3, (name, info.create_system)
                assert info.compress_type == zipfile.ZIP_DEFLATED, name
                assert info.date_time == (1980, 1, 1, 0, 0, 0), (name, info.date_time)
                assert stat.S_ISREG(mode), (name, oct(mode))
                expected_mode = 0o755 if name in STUBS + NATIVES else 0o644
                assert stat.S_IMODE(mode) == expected_mode, (name, oct(mode))

        # Second run into a fresh directory produces a byte-identical archive.
        out_dir_2 = tmp / "dist2"
        os.utime(str(repo / "RollPrep.lrplugin" / "AutoCrop.lua"), (1, 1))
        proc = run_package(repo, arm64, x64, out_dir_2)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert hashlib.sha256((out_dir_2 / "RollPrep-0.4.0-mac.zip").read_bytes()).hexdigest() == digest

        # SOURCE_DATE_EPOCH controls entry timestamps.
        env = dict(os.environ, SOURCE_DATE_EPOCH="1700000000")
        out_dir_3 = tmp / "dist3"
        proc = run_package(repo, arm64, x64, out_dir_3, env=env)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        with zipfile.ZipFile(out_dir_3 / "RollPrep-0.4.0-mac.zip") as archive:
            assert archive.infolist()[0].date_time == (2023, 11, 14, 22, 13, 20), archive.infolist()[0].date_time
    print("test_package_contents_and_determinism passed")


def test_windows_package():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        repo = write_fake_repo(root / "repo")
        exe = root / "detector.exe"
        out = root / "dist"
        tag = "v0.4.0-beta.1"
        args = [sys.executable, str(PACKAGE_RELEASE), "--repo-root", str(repo),
                "--windows-x64", str(exe), "--out-dir", str(out), "--expect-tag", tag]

        def build(*extra):
            return subprocess.run(args + list(extra), text=True, capture_output=True)

        def pe(machine=0x8664, flags=0x22, magic=0x20B):
            raw = bytearray(1024)
            raw[:2] = b"MZ"
            struct.pack_into("<I", raw, 60, 128)
            struct.pack_into("<4sHHIIIHHH", raw, 128, b"PE\0\0", machine, 1, 0, 0, 0, 240, flags, magic)
            return bytes(raw)

        exe.write_bytes(pe())
        result = build()
        assert result.returncode == 0, result.stderr
        path = out / "RollPrep-0.4.0-beta.1-windows-x64.zip"
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert path.with_suffix(".zip.sha256").read_text() == f"{digest}  {path.name}\n"
        with zipfile.ZipFile(path) as archive:
            target = "bin/windows-x64/rollprep-engine.exe"
            expected = ["LICENSE", "THIRD_PARTY_LICENSES", "BUILD.txt", target]
            expected.extend(p.name for p in (ROOT / "RollPrep.lrplugin").glob("*.lua"))
            assert archive.namelist() == sorted(PREFIX + name for name in expected)
            assert archive.read(PREFIX + target) == pe()
            assert archive.read(PREFIX + "BUILD.txt") == b"0.4.0-beta.1\n"
        assert build().returncode == 0
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
        assert build("--x64", str(exe)).returncode != 0
        for invalid in [b"MZ", macho(CPU_X86_64, b""), pe(0xAA64), pe(0x14C),
                        pe(flags=0x2022), pe(flags=0), pe(magic=0x10B), pe()[:160]]:
            exe.write_bytes(invalid)
            result = build()
            assert result.returncode and "PE" in result.stderr, result.stderr
            assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    print("test_windows_package passed")


def test_expect_tag_names_prerelease_zip():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        repo = write_fake_repo(tmp / "repo")
        arm64, x64 = write_binaries(tmp / "bins")
        out_dir = tmp / "dist"
        proc = run_package(repo, arm64, x64, out_dir, "--expect-tag", "v0.4.0")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert (out_dir / "RollPrep-0.4.0-mac.zip").exists()
        proc = run_package(repo, arm64, x64, out_dir, "--expect-tag", "v0.4.0-rc.1")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert (out_dir / "RollPrep-0.4.0-rc.1-mac.zip").exists()
        assert (out_dir / "RollPrep-0.4.0-rc.1-mac.zip.sha256").exists()
        with zipfile.ZipFile(out_dir / "RollPrep-0.4.0-rc.1-mac.zip") as archive:
            assert archive.read(PREFIX + "BUILD.txt") == b"0.4.0-rc.1\n"
    print("test_expect_tag_names_prerelease_zip passed")


def test_failure_modes_leave_no_zip():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        repo = write_fake_repo(tmp / "repo")
        arm64, x64 = write_binaries(tmp / "bins")
        bad = tmp / "bad"
        bad.mkdir()
        elf = bad / "elf"
        elf.write_bytes(b"\x7fELF\x02\x01\x01" + b"\x00" * 64)
        script = bad / "script"
        script.write_bytes(b"#!/bin/sh\necho hi\n")
        fat = bad / "fat"
        fat.write_bytes(b"\xca\xfe\xba\xbe" + b"\x00" * 64)
        thin32 = bad / "thin32"
        thin32.write_bytes(b"\xce\xfa\xed\xfe" + b"\x00" * 64)
        short = bad / "short"
        short.write_bytes(b"\xcf\xfa")

        cases = [
            ((x64, arm64), (), "x86_64"),  # swapped architectures
            ((elf, x64), (), "ELF"),
            ((arm64, script), (), "script"),
            ((fat, x64), (), "universal"),
            ((thin32, x64), (), "64-bit"),
            ((short, x64), (), "Mach-O"),
            ((bad / "missing", x64), (), "not found"),
            ((arm64, x64), ("--expect-tag", "v0.4.1"), "tag"),
            ((arm64, x64), ("--expect-tag", "0.4.0"), "tag"),
        ]
        for index, ((arm, x86), extra, needle) in enumerate(cases):
            out_dir = tmp / ("dist-%d" % index)
            proc = run_package(repo, arm, x86, out_dir, *extra)
            assert_failure(proc, out_dir, needle)

        helpers = load_module("test_release_version", RELEASE_VERSION_TEST)
        helpers.write_fake_repo(repo, rust=None, lock="0.3.1")
        out_dir = tmp / "dist-mismatch"
        proc = run_package(repo, arm64, x64, out_dir)
        assert_failure(proc, out_dir, "Cargo.lock")

        helpers.write_fake_repo(repo, rust=None)
        helper = repo / PREFIX / "Help.lua"
        helper.unlink()
        out_dir = tmp / "dist-no-help"
        assert_failure(run_package(repo, arm64, x64, out_dir), out_dir, "Help.lua")
        helper.symlink_to(repo / "LICENSE")
        out_dir = tmp / "dist-symlink"
        assert_failure(run_package(repo, arm64, x64, out_dir), out_dir, "symlink")
        helper.unlink()
        helper.write_text("-- help\n")
        (repo / "LICENSE").unlink()
        out_dir = tmp / "dist-nolicense"
        proc = run_package(repo, arm64, x64, out_dir)
        assert_failure(proc, out_dir, "LICENSE")
    print("test_failure_modes_leave_no_zip passed")


SMOKE = ROOT / "scripts" / "smoke_release_zip.py"

FAKE_NATIVE = """#!/bin/sh
# Stand-in for the Rust engine: echo a minimal response for the manifest.
test -f "$1" || { echo "manifest missing" >&2; exit 2; }
grep -q '"version": 1' "$1" || { echo "bad manifest" >&2; exit 3; }
printf '%s\\n' '{"version": 1, "results": [{"id": "smoke", "status": "ok", "confidence": 0.9, "crop": {"left": 0.1, "top": 0.1, "right": 0.9, "bottom": 0.9, "angleDegrees": 0.0}, "diagnostics": {"engineVersion": "rust-v__VERSION__"}}]}'
"""


def write_smoke_zip(path, reported_version="0.4.0", extra_entries=()):
    stub = REAL_STUB.read_bytes()
    info_lua = "return {\n    VERSION = { major = 0, minor = 4, revision = 0, build = 1 },\n}\n"
    native = FAKE_NATIVE.replace("__VERSION__", reported_version).encode("utf-8")
    entries = [
        (PREFIX + "Info.lua", info_lua.encode("utf-8"), 0o644),
        (PREFIX + "AutoCrop.lua", b"-- entry\n", 0o644),
        (STUBS[0], stub, 0o755),
        (STUBS[1], stub, 0o755),
        (NATIVES[0], native, 0o755),
        (NATIVES[1], native, 0o755),
    ] + list(extra_entries)
    with zipfile.ZipFile(str(path), "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data, mode in entries:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | mode) << 16
            archive.writestr(info, data)
    return path


def run_smoke(zip_path, allow_non_mac):
    env = dict(os.environ)
    env.pop("ROLLPREP_SMOKE_ALLOW_NON_MAC", None)
    if allow_non_mac:
        env["ROLLPREP_SMOKE_ALLOW_NON_MAC"] = "1"
    return subprocess.run(
        [sys.executable, str(SMOKE), str(zip_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
        env=env,
    )


def test_smoke_release_zip():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        good = write_smoke_zip(tmp / "good.zip")

        if sys.platform == "darwin":
            # On macOS the smoke script requires real Mach-O natives; the release
            # workflow runs it against the actual build.
            print("test_smoke_release_zip SKIPPED (fake script natives are only exercised off macOS)")
            return
        proc = run_smoke(good, allow_non_mac=False)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert proc.stdout.startswith("SKIP:"), proc.stdout
        proc = run_smoke(good, allow_non_mac=True)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "rust-v0.4.0" in proc.stdout, proc.stdout
        assert proc.stdout.count("PASS") == 2, proc.stdout

        stale = write_smoke_zip(tmp / "stale.zip", reported_version="0.3.1")
        proc = run_smoke(stale, allow_non_mac=True)
        assert proc.returncode != 0, proc.stdout + proc.stderr
        assert "rust-v0.3.1" in proc.stderr, proc.stderr

        with_py = write_smoke_zip(
            tmp / "with-py.zip",
            extra_entries=[(PREFIX + "engine_py/rollprep_engine.py", b"print(1)\n", 0o644)],
        )
        proc = run_smoke(with_py, allow_non_mac=True)
        assert proc.returncode != 0, proc.stdout + proc.stderr
        assert "engine_py" in proc.stderr, proc.stderr
    print("test_smoke_release_zip passed")


def test_native_apple_silicon_without_sysctl():
    smoke = load_module("smoke_release_zip", SMOKE)
    with patch("platform.machine", return_value="arm64"), patch("subprocess.run", side_effect=PermissionError):
        assert smoke.apple_silicon_host()


if __name__ == "__main__":
    test_windows_package()
    test_native_apple_silicon_without_sysctl()
    test_package_contents_and_determinism()
    test_expect_tag_names_prerelease_zip()
    test_failure_modes_leave_no_zip()
    test_smoke_release_zip()
    print("All package release tests passed.")
