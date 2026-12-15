#!/usr/bin/env python3
"""Generate THIRD_PARTY_LICENSES for the crates linked into the release engine.

Runs `cargo metadata` for engine/ (filtered to the Mac and Windows targets),
walks the resolved graph from rollprep-engine along normal dependency edges
only (dev and build dependencies are not linked; proc-macro crates run at
compile time and are not linked either), and renders a deterministic notice
file grouped by license expression.

The MIT and Apache-2.0 texts are reproduced once. Crates whose license does
not offer Apache-2.0 (MIT-only, BSD, ...) also get their own shipped license
files reproduced verbatim, since those carry the copyright notices the
licenses require.

    python3 scripts/generate_third_party_licenses.py          # rewrite the file
    python3 scripts/generate_third_party_licenses.py --check  # fail when stale
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ENGINE_DIR = ROOT / "engine"
OUTPUT = ROOT / "THIRD_PARTY_LICENSES"
TEXTS_DIR = ROOT / "scripts" / "license_texts"
RELEASE_TARGETS = ("aarch64-apple-darwin", "x86_64-apple-darwin", "x86_64-pc-windows-msvc")
LICENSE_FILE_PATTERN = re.compile(r"^(licen[cs]e|copying|copyright|notice)", re.I)
RULE = "=" * 78


def find_cargo():
    candidates = [os.environ.get("CARGO"), shutil.which("cargo"), str(Path.home() / ".cargo" / "bin" / "cargo")]
    for candidate in candidates:
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def cargo_metadata(cargo, engine_dir=ENGINE_DIR):
    command = [cargo, "metadata", "--format-version", "1", "--locked"]
    for target in RELEASE_TARGETS:
        command += ["--filter-platform", target]
    proc = subprocess.run(
        command,
        cwd=str(engine_dir),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise SystemExit("cargo metadata failed:\n%s" % proc.stderr)
    return json.loads(proc.stdout)


def _is_proc_macro(package):
    return any("proc-macro" in target.get("kind", []) for target in package.get("targets", []))


def linked_crates(metadata):
    """Packages reachable from the root via normal (non-dev, non-build) edges."""
    packages = {package["id"]: package for package in metadata["packages"]}
    nodes = {node["id"]: node for node in metadata["resolve"]["nodes"]}
    root = metadata["resolve"]["root"]
    seen = set()
    stack = [root]
    while stack:
        package_id = stack.pop()
        if package_id in seen:
            continue
        if package_id != root and _is_proc_macro(packages[package_id]):
            continue
        seen.add(package_id)
        for edge in nodes[package_id]["deps"]:
            if any(kind.get("kind") is None for kind in edge["dep_kinds"]):
                stack.append(edge["pkg"])
    seen.discard(root)
    crates = [packages[package_id] for package_id in seen]
    return sorted(crates, key=lambda crate: (crate["name"], crate["version"]))


def normalize_expression(expression):
    if not expression:
        return "UNKNOWN"
    expression = re.sub(r"\s+", " ", expression.replace("/", " OR ")).strip()
    if re.search(r"[()]|\bAND\b|\bWITH\b", expression):
        return expression
    return " OR ".join(sorted(set(term.strip() for term in expression.split(" OR "))))


def offers_apache(normalized):
    if re.search(r"[()]|\bAND\b|\bWITH\b", normalized):
        return False
    return "Apache-2.0" in normalized.split(" OR ")


def crate_url(crate):
    return crate.get("repository") or crate.get("homepage") or "https://crates.io/crates/%s" % crate["name"]


def _clean_text(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    return "\n".join(lines).strip("\n") + "\n"


def crate_license_files(crate):
    crate_dir = Path(crate["manifest_path"]).parent
    paths = []
    if crate.get("license_file"):
        paths.append(crate_dir / crate["license_file"])
    if crate_dir.is_dir():
        for entry in sorted(crate_dir.iterdir(), key=lambda path: path.name):
            if entry.is_file() and LICENSE_FILE_PATTERN.match(entry.name) and entry not in paths:
                paths.append(entry)
    return [(path.name, _clean_text(path.read_bytes().decode("utf-8", errors="replace"))) for path in paths]


def _read_text(name):
    return _clean_text((TEXTS_DIR / name).read_text(encoding="utf-8"))


def render(metadata):
    crates = linked_crates(metadata)
    groups = defaultdict(list)
    for crate in crates:
        groups[normalize_expression(crate.get("license"))].append(crate)
    ordered = sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))

    out = []
    out.append("THIRD-PARTY SOFTWARE NOTICES AND LICENSES")
    out.append(RULE)
    out.append("")
    out.append("The RollPrep native engine (rollprep-engine) statically links the Rust")
    out.append("crates listed below. This file is generated from engine/Cargo.lock by")
    out.append("scripts/generate_third_party_licenses.py; do not edit it by hand.")
    out.append("")
    out.append("The MIT and Apache-2.0 license texts are reproduced once at the end of")
    out.append("this file. Crates whose license does not offer Apache-2.0 have their own")
    out.append("license files reproduced verbatim in the final section. Full upstream")
    out.append("license texts are available from each crate's source repository.")
    out.append("")
    out.append("Release targets: %s" % ", ".join(RELEASE_TARGETS))
    out.append("Crates: %d" % len(crates))
    out.append("")

    for expression, members in ordered:
        out.append(RULE)
        out.append("License: %s (%d crate%s)" % (expression, len(members), "" if len(members) == 1 else "s"))
        out.append(RULE)
        for crate in members:
            out.append("  %s %s  %s" % (crate["name"], crate["version"], crate_url(crate)))
        out.append("")

    out.append(RULE)
    out.append("MIT License")
    out.append(RULE)
    out.append("")
    out.append(_read_text("MIT.txt"))
    out.append(RULE)
    out.append("Apache License 2.0")
    out.append(RULE)
    out.append("")
    out.append(_read_text("Apache-2.0.txt"))

    verbatim = [crate for crate in crates if not offers_apache(normalize_expression(crate.get("license")))]
    out.append(RULE)
    out.append("Crate license files (crates without an Apache-2.0 option)")
    out.append(RULE)
    out.append("")
    for crate in verbatim:
        expression = normalize_expression(crate.get("license"))
        files = crate_license_files(crate)
        if not files:
            out.append("--- %s %s (%s) ---" % (crate["name"], crate["version"], expression))
            out.append("(no license file is shipped in the crate package; see %s)" % crate_url(crate))
            out.append("")
            continue
        for file_name, text in files:
            out.append("--- %s %s (%s): %s ---" % (crate["name"], crate["version"], expression, file_name))
            out.append(text)

    return "\n".join(out).rstrip("\n") + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Generate THIRD_PARTY_LICENSES from cargo metadata.")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--check", action="store_true", help="exit 1 if the output file is stale")
    args = parser.parse_args(argv)

    cargo = find_cargo()
    if cargo is None:
        print("error: cargo not found (set CARGO or add it to PATH)", file=sys.stderr)
        return 1
    text = render(cargo_metadata(cargo))

    if args.check:
        current = args.output.read_text(encoding="utf-8") if args.output.exists() else ""
        if current != text:
            print("error: %s is stale; rerun scripts/generate_third_party_licenses.py" % args.output, file=sys.stderr)
            return 1
        print("%s is up to date" % args.output)
        return 0

    with open(str(args.output), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    print("wrote %s" % args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
