#!/usr/bin/env python3
"""Package RollPrep for Mac (both architectures) or Windows (x64).

    python3 scripts/package_release.py \
        --arm64 engine/target/aarch64-apple-darwin/release/rollprep-engine \
        --x64 engine/target/x86_64-apple-darwin/release/rollprep-engine \
        [--out-dir dist] [--repo-root ROOT] [--expect-tag vX.Y.Z]

    python3 scripts/package_release.py --windows-x64 path/to/rollprep-engine.exe

The zip contains RollPrep.lrplugin/ without the Python development engine,
with native code only for that platform and the project LICENSE and
THIRD_PARTY_LICENSES. Output is deterministic: entry order,
timestamps (SOURCE_DATE_EPOCH or 1980-01-01), and permissions are fixed.
A `.sha256` file in `shasum -a 256 -c` format is written beside the zip, and the
zip path is printed last.
"""
import argparse
import hashlib
import importlib.util
import os
import stat
import struct
import sys
import time
import zipfile
from pathlib import Path


SCRIPTS_DIR = Path(__file__).resolve().parent
DEFAULT_ROOT = SCRIPTS_DIR.parent
PLUGIN_DIR_NAME = "RollPrep.lrplugin"
STUB_NAME = "rollprep-engine"
NATIVE_NAME = "rollprep-engine-native"
ARCH_DIRS = {"arm64": "mac-arm64", "x64": "mac-x64"}
WINDOWS_ENGINE = "bin/windows-x64/rollprep-engine.exe"

MH_MAGIC_64_LE = b"\xcf\xfa\xed\xfe"
MH_MAGIC_32_LE = b"\xce\xfa\xed\xfe"
FAT_MAGIC = b"\xca\xfe\xba\xbe"
FAT_MAGIC_64 = b"\xca\xfe\xba\xbf"
ELF_MAGIC = b"\x7fELF"
MH_EXECUTE = 2
CPU_TYPES = {"arm64": (0x0100000C, "arm64"), "x64": (0x01000007, "x86_64")}
CPU_NAMES = {value: name for value, name in CPU_TYPES.values()}

# This is a distribution boundary. New modules must be deliberately added
# here. Never walk a user's plug-in directory looking for files to ship.
MODULES = (
    "AutoCrop", "CatalogActions", "Copy", "CropTransform", "Diagnostics", "Dialog",
    "EngineLocator", "EngineRunner", "Help", "Info", "Json", "LibraryPreviews",
    "Logger", "Manifest", "PreviewExporter", "PreviewSize", "UpdateCheck", "Windows", "Workflow",
)
EXECUTABLE_MODE = 0o755
REGULAR_MODE = 0o644


class PackageError(Exception):
    pass


def load_release_version():
    path = SCRIPTS_DIR / "release_version.py"
    spec = importlib.util.spec_from_file_location("release_version", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return module


def validate_macho(path, arch):
    """Require a thin 64-bit little-endian Mach-O executable for `arch`."""
    path = Path(path)
    expected_cpu, expected_name = CPU_TYPES[arch]
    label = "--%s binary %s" % (arch, path)
    if not path.is_file():
        raise PackageError("%s: file not found" % label)
    with open(str(path), "rb") as handle:
        header = handle.read(16)
    magic = header[:4]
    if magic in (FAT_MAGIC, FAT_MAGIC_64):
        raise PackageError("%s is a universal (fat) binary; pass the thin %s build" % (label, expected_name))
    if magic == ELF_MAGIC:
        raise PackageError("%s is an ELF binary, not a macOS Mach-O executable" % label)
    if header[:2] == b"#!":
        raise PackageError("%s is a script (#!), not a native Mach-O executable" % label)
    if magic == MH_MAGIC_32_LE:
        raise PackageError("%s is a 32-bit Mach-O; a 64-bit executable is required" % label)
    if magic != MH_MAGIC_64_LE or len(header) < 16:
        raise PackageError("%s is not a 64-bit Mach-O executable (magic %s)" % (label, magic.hex() or "empty"))
    cputype, _subtype, filetype = struct.unpack("<iiI", header[4:16])
    if cputype != expected_cpu:
        actual = CPU_NAMES.get(cputype, "cputype 0x%08x" % (cputype & 0xFFFFFFFF))
        raise PackageError("%s is built for %s; expected %s" % (label, actual, expected_name))
    if filetype != MH_EXECUTE:
        raise PackageError("%s is a Mach-O of filetype %d, not an executable" % (label, filetype))


def validate_windows(path):
    """Check the DOS signature, PE header, AMD64 machine, executable flags and PE32+ format."""
    path = Path(path)
    if not path.is_file():
        raise PackageError("Windows engine not found: %s" % path)
    with path.open("rb") as handle:
        dos = handle.read(64)
        if len(dos) == 64 and dos[:2] == b"MZ":
            offset = struct.unpack_from("<I", dos, 60)[0]
            handle.seek(offset)
            header = handle.read(26)
            if offset >= 64 and len(header) == 26 and header[:4] == b"PE\0\0":
                machine, sections = struct.unpack_from("<HH", header, 4)
                size, flags, magic = struct.unpack_from("<HHH", header, 20)
                if (machine == 0x8664 and magic == 0x20B and flags & 2 and not flags & 0x2000
                        and sections and size >= 112 and offset + 24 + size + 40 * sections <= path.stat().st_size):
                    return
    raise PackageError("Expected a Windows x64 PE32+ executable: %s" % path)


def zip_date_time():
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    if epoch:
        try:
            stamp = time.gmtime(int(epoch))
        except ValueError:
            raise PackageError("SOURCE_DATE_EPOCH must be an integer, got %r" % epoch)
        if stamp.tm_year >= 1980:
            return tuple(stamp[:6])
    return (1980, 1, 1, 0, 0, 0)


def require_regular(source, root):
    path = source
    while path != root:
        if path.is_symlink():
            raise PackageError("refusing to ship a symlink: %s" % path)
        path = path.parent
    if not source.is_file():
        raise PackageError("required file not found: %s" % source)


def build_entries(repo_root, label, binaries):
    root = Path(repo_root)
    plugin_dir = root / PLUGIN_DIR_NAME
    entries = {}
    for module in MODULES:
        name = module + ".lua"
        entries[name] = (plugin_dir / name, REGULAR_MODE)
    for name in ("LICENSE", "THIRD_PARTY_LICENSES"):
        entries[name] = (root / name, REGULAR_MODE)
    if WINDOWS_ENGINE not in binaries:
        for arch_dir in ARCH_DIRS.values():
            stub = "bin/%s/%s" % (arch_dir, STUB_NAME)
            entries[stub] = (plugin_dir / stub, EXECUTABLE_MODE)
    for path, _mode in entries.values():
        require_regular(path, root)
    for name, native in binaries.items():
        path = Path(native)
        require_regular(path, path.parent)
        entries[name] = (path, EXECUTABLE_MODE)
    # A release candidate can still receive a notice for its stable version.
    entries["BUILD.txt"] = ((label + "\n").encode("ascii"), REGULAR_MODE)
    return entries


def contents(source):
    return source if isinstance(source, bytes) else source.read_bytes()


def write_zip(zip_path, entries):
    date_time = zip_date_time()
    with zipfile.ZipFile(str(zip_path), "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for relative in sorted(entries):
            source, mode = entries[relative]
            info = zipfile.ZipInfo("%s/%s" % (PLUGIN_DIR_NAME, relative), date_time=date_time)
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, contents(source), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def verify_zip(zip_path, entries):
    with zipfile.ZipFile(str(zip_path)) as archive:
        bad = archive.testzip()
        if bad:
            raise PackageError("zip verification failed: corrupt entry %s" % bad)
        names = archive.namelist()
        if names != sorted(PLUGIN_DIR_NAME + "/" + key for key in entries):
            raise PackageError("zip verification failed: unexpected or missing entries")
        for relative, (source, mode) in entries.items():
            name = "%s/%s" % (PLUGIN_DIR_NAME, relative)
            if name not in names:
                raise PackageError("zip verification failed: missing %s" % name)
            info = archive.getinfo(name)
            if stat.S_IMODE(info.external_attr >> 16) != mode:
                raise PackageError("zip verification failed: wrong mode on %s" % name)
            if archive.read(name) != contents(source):
                raise PackageError("zip verification failed: content mismatch for %s" % name)


def sha256_of(path):
    digest = hashlib.sha256()
    with open(str(path), "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def package(repo_root, arm64, x64, out_dir, expect_tag=None, windows_x64=None):
    release_version = load_release_version()
    try:
        version = release_version.plugin_version(repo_root)
        mismatches = release_version.check_sync(repo_root)
    except release_version.ReleaseVersionError as exc:
        raise PackageError(str(exc))
    if mismatches:
        raise PackageError("version sources disagree:\n  " + "\n  ".join(mismatches))
    label = version
    if expect_tag is not None:
        error = release_version.tag_error(expect_tag, version)
        if error:
            raise PackageError(error)
        label = expect_tag[1:]

    if windows_x64 and not arm64 and not x64:
        platform = "windows-x64"
        validate_windows(windows_x64)
        binaries = {WINDOWS_ENGINE: windows_x64}
    elif arm64 and x64 and not windows_x64:
        platform = "mac"
        binaries = {}
        for arch, binary in (("arm64", arm64), ("x64", x64)):
            validate_macho(binary, arch)
            binaries["bin/%s/%s" % (ARCH_DIRS[arch], NATIVE_NAME)] = binary
    else:
        raise PackageError("Supply --windows-x64 or both --arm64 and --x64 for Mac")
    entries = build_entries(repo_root, label, binaries)

    out_dir = Path(out_dir)
    zip_name = "RollPrep-%s-%s.zip" % (label, platform)
    zip_path = out_dir / zip_name
    sha_path = out_dir / (zip_name + ".sha256")
    out_dir.mkdir(parents=True, exist_ok=True)
    partial = out_dir / (zip_name + ".partial")
    try:
        write_zip(partial, entries)
        verify_zip(partial, entries)
        digest = sha256_of(partial)
        os.replace(str(partial), str(zip_path))
    finally:
        if partial.exists():
            partial.unlink()
    with open(str(sha_path), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("%s  %s\n" % (digest, zip_name))
    return zip_path


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build a RollPrep release zip.")
    parser.add_argument("--arm64", type=Path, help="thin Mac arm64 rollprep-engine binary")
    parser.add_argument("--x64", type=Path, help="thin Mac x86_64 rollprep-engine binary")
    parser.add_argument("--windows-x64", type=Path, help="Windows x64 rollprep-engine.exe")
    parser.add_argument("--out-dir", type=Path, default=None, help="output directory (default: <repo>/dist)")
    parser.add_argument("--repo-root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--expect-tag", metavar="TAG", help="require TAG to match the plugin version")
    args = parser.parse_args(argv)

    out_dir = args.out_dir if args.out_dir is not None else args.repo_root / "dist"
    try:
        zip_path = package(args.repo_root, args.arm64, args.x64, out_dir, args.expect_tag, args.windows_x64)
    except PackageError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    print("sha256: %s" % sha256_of(zip_path))
    print(zip_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
