#!/usr/bin/env python3
"""Single source of truth checks for the RollPrep release version.

The plugin version in RollPrep.lrplugin/Info.lua is canonical. The Rust crate
(Cargo.toml + Cargo.lock), the Python development engine's diagnostics literal,
and the Rust engine's version string must agree with it before a release.

Dependency-free and Python 3.9 compatible (no tomllib). Usable as a module or:

    python3 scripts/release_version.py --print
    python3 scripts/release_version.py --check
    python3 scripts/release_version.py --check --expect-tag v0.4.0-rc.1
"""
import argparse
import re
import sys
from pathlib import Path
from typing import List, Optional


DEFAULT_ROOT = Path(__file__).resolve().parents[1]
CRATE_NAME = "rollprep-engine"

INFO_LUA = Path("RollPrep.lrplugin") / "Info.lua"
CARGO_TOML = Path("engine") / "Cargo.toml"
CARGO_LOCK = Path("engine") / "Cargo.lock"
DIAGNOSTICS_PY = Path("RollPrep.lrplugin") / "engine_py" / "rollprep" / "diagnostics.py"
MAIN_RS = Path("engine") / "src" / "main.rs"

SEMVER_CORE = r"\d+\.\d+\.\d+"
TAG_PATTERN = re.compile(r"^v(" + SEMVER_CORE + r")(?:-[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?$")


class ReleaseVersionError(Exception):
    pass


def _read(root, relative):
    path = Path(root) / relative
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ReleaseVersionError("cannot read %s: %s" % (relative, exc))


def _strip_lua_comments(source):
    source = re.sub(r"--\[(=*)\[.*?\]\1\]", "", source, flags=re.S)
    return re.sub(r"--[^\n]*", "", source)


def plugin_version(root=DEFAULT_ROOT):
    source = _strip_lua_comments(_read(root, INFO_LUA))
    match = re.search(r"\bVERSION\s*=\s*\{(.*?)\}", source, re.S)
    if not match:
        raise ReleaseVersionError("%s: no VERSION = { ... } table found" % INFO_LUA)
    fields = dict(re.findall(r"(\w+)\s*=\s*(\d+)", match.group(1)))
    missing = [key for key in ("major", "minor", "revision") if key not in fields]
    if missing:
        raise ReleaseVersionError("%s: VERSION is missing %s" % (INFO_LUA, ", ".join(missing)))
    return "%d.%d.%d" % (int(fields["major"]), int(fields["minor"]), int(fields["revision"]))


def _toml_section(source, header):
    """Return the body of a single-bracket TOML section such as [package]."""
    lines = source.splitlines()
    body = []
    inside = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("["):
            if inside:
                break
            inside = stripped.split("#", 1)[0].strip() == header
            continue
        if inside:
            body.append(line)
    return "\n".join(body) if inside or body else None


def cargo_version(root=DEFAULT_ROOT):
    section = _toml_section(_read(root, CARGO_TOML), "[package]")
    if section is None:
        raise ReleaseVersionError("%s: no [package] section found" % CARGO_TOML)
    match = re.search(r'^\s*version\s*=\s*"([^"]+)"', section, re.M)
    if not match:
        raise ReleaseVersionError("%s: [package] has no version" % CARGO_TOML)
    return match.group(1)


def cargo_lock_version(root=DEFAULT_ROOT):
    source = _read(root, CARGO_LOCK)
    for block in re.split(r"^\[\[package\]\]\s*$", source, flags=re.M)[1:]:
        name = re.search(r'^name\s*=\s*"([^"]+)"', block, re.M)
        if name and name.group(1) == CRATE_NAME:
            version = re.search(r'^version\s*=\s*"([^"]+)"', block, re.M)
            if not version:
                raise ReleaseVersionError("%s: %s entry has no version" % (CARGO_LOCK, CRATE_NAME))
            return version.group(1)
    raise ReleaseVersionError("%s: no [[package]] entry for %s" % (CARGO_LOCK, CRATE_NAME))


def python_engine_version(root=DEFAULT_ROOT):
    match = re.search(r'"py-v([^"]+)"', _read(root, DIAGNOSTICS_PY))
    if not match:
        raise ReleaseVersionError('%s: no "py-v<version>" literal found' % DIAGNOSTICS_PY)
    return match.group(1)


def rust_engine_literal_version(root=DEFAULT_ROOT):
    """Return the hardcoded rust-v literal, or None when the version is derived."""
    match = re.search(r'"rust-v(\d[^"]*)"', _read(root, MAIN_RS))
    return match.group(1) if match else None


def check_sync(root=DEFAULT_ROOT):
    """Return a list of human-readable mismatches (empty when in sync)."""
    expected = plugin_version(root)
    mismatches = []

    def compare(label, actual):
        if actual != expected:
            mismatches.append("%s has %s, expected %s (from %s)" % (label, actual, expected, INFO_LUA))

    for label, reader in (
        (str(CARGO_TOML), cargo_version),
        (str(CARGO_LOCK), cargo_lock_version),
        (str(DIAGNOSTICS_PY), python_engine_version),
    ):
        try:
            compare(label, reader(root))
        except ReleaseVersionError as exc:
            mismatches.append(str(exc))

    try:
        rust_literal = rust_engine_literal_version(root)
    except ReleaseVersionError as exc:
        mismatches.append(str(exc))
    else:
        if rust_literal is not None:
            compare(str(MAIN_RS), rust_literal)

    return mismatches


def tag_error(tag, version):
    """Return None when `tag` names `version` (vX.Y.Z or vX.Y.Z-suffix), else a message."""
    match = TAG_PATTERN.match(tag or "")
    if not match:
        return "tag %r is not of the form vX.Y.Z or vX.Y.Z-suffix" % tag
    if match.group(1) != version:
        return "tag %r does not match plugin version %s" % (tag, version)
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repo-root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--print", dest="print_version", action="store_true", help="print the plugin version")
    parser.add_argument("--check", action="store_true", help="fail when any version source disagrees")
    parser.add_argument("--expect-tag", metavar="TAG", help="fail unless TAG is v<version>[-suffix]")
    args = parser.parse_args(argv)

    try:
        version = plugin_version(args.repo_root)
        failures = []  # type: List[str]
        if args.check:
            failures.extend(check_sync(args.repo_root))
        if args.expect_tag is not None:
            error = tag_error(args.expect_tag, version)  # type: Optional[str]
            if error:
                failures.append(error)
    except ReleaseVersionError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1

    if failures:
        for failure in failures:
            print("error: %s" % failure, file=sys.stderr)
        return 1

    if args.print_version or not (args.check or args.expect_tag is not None):
        print(version)
    elif args.check:
        print("version %s is in sync" % version)
    if args.expect_tag is not None:
        print("tag %s matches version %s" % (args.expect_tag, version))
    return 0


if __name__ == "__main__":
    sys.exit(main())
