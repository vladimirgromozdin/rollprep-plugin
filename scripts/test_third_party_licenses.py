#!/usr/bin/env python3
"""Tests for scripts/generate_third_party_licenses.py and the committed notice file."""
import importlib.util
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
GENERATOR = ROOT / "scripts" / "generate_third_party_licenses.py"
COMMITTED = ROOT / "THIRD_PARTY_LICENSES"


def load_generator():
    spec = importlib.util.spec_from_file_location("generate_third_party_licenses", GENERATOR)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def package(tmp, name, version, license_expr, kind="lib", repository=None, files=None):
    crate_dir = Path(tmp) / ("%s-%s" % (name, version))
    crate_dir.mkdir(parents=True, exist_ok=True)
    for file_name, text in (files or {}).items():
        (crate_dir / file_name).write_text(text, encoding="utf-8")
    return {
        "id": "registry#%s@%s" % (name, version),
        "name": name,
        "version": version,
        "license": license_expr,
        "license_file": None,
        "repository": repository,
        "homepage": None,
        "manifest_path": str(crate_dir / "Cargo.toml"),
        "targets": [{"kind": [kind]}],
    }


def dep(pkg, kind=None):
    return {"pkg": pkg["id"], "dep_kinds": [{"kind": kind, "target": None}]}


def fake_metadata(tmp):
    root = package(tmp, "rollprep-engine", "0.4.0", None, kind="bin")
    a = package(tmp, "alpha", "1.0.0", "MIT/Apache-2.0", repository="https://example.com/alpha")
    f = package(tmp, "foxtrot", "2.1.0", "Apache-2.0 OR MIT")
    bsd = package(
        tmp,
        "bravo",
        "0.3.0",
        "BSD-3-Clause",
        repository="https://example.com/bravo",
        files={"LICENSE": "Copyright (c) Bravo Authors\r\nRedistribution permitted.   \r\n"},
    )
    mit_only = package(tmp, "mike", "0.1.0", "MIT", files={"LICENSE-MIT": "Copyright (c) Mike\n"})
    bare = package(tmp, "nofile", "0.2.0", "MIT")
    dev_only = package(tmp, "devdep", "1.0.0", "GPL-3.0")
    build_only = package(tmp, "builddep", "1.0.0", "GPL-3.0")
    macro = package(tmp, "macro-derive", "1.0.0", "MIT OR Apache-2.0", kind="proc-macro")
    macro_only_dep = package(tmp, "syn-like", "1.0.0", "GPL-3.0")
    nodes = [
        {"id": root["id"], "deps": [dep(a), dep(bsd), dep(dev_only, "dev"), dep(build_only, "build"), dep(macro)]},
        {"id": a["id"], "deps": [dep(f), dep(build_only, "build"), dep(mit_only), dep(bare)]},
        {"id": f["id"], "deps": []},
        {"id": bsd["id"], "deps": [dep(f)]},
        {"id": mit_only["id"], "deps": []},
        {"id": bare["id"], "deps": []},
        {"id": dev_only["id"], "deps": []},
        {"id": build_only["id"], "deps": []},
        {"id": macro["id"], "deps": [dep(macro_only_dep)]},
        {"id": macro_only_dep["id"], "deps": []},
    ]
    packages = [root, a, f, bsd, mit_only, bare, dev_only, build_only, macro, macro_only_dep]
    return {"packages": packages, "resolve": {"root": root["id"], "nodes": nodes}}


def test_selects_only_linked_crates():
    module = load_generator()
    with tempfile.TemporaryDirectory() as tmp:
        crates = module.linked_crates(fake_metadata(tmp))
        names = [crate["name"] for crate in crates]
        assert names == ["alpha", "bravo", "foxtrot", "mike", "nofile"], names
    print("test_selects_only_linked_crates passed")


def test_render_groups_and_reproduces_texts():
    module = load_generator()
    with tempfile.TemporaryDirectory() as tmp:
        text = module.render(fake_metadata(tmp))
        again = module.render(fake_metadata(tmp))
        assert text == again
        assert "\r" not in text
        # MIT/Apache-2.0 and Apache-2.0 OR MIT share one normalized group.
        assert text.count("License: Apache-2.0 OR MIT (2 crates)") == 1, text
        assert "alpha 1.0.0" in text and "https://example.com/alpha" in text, text
        assert "foxtrot 2.1.0" in text and "https://crates.io/crates/foxtrot" in text, text
        assert "License: BSD-3-Clause (1 crate)" in text, text
        # Generic license texts appear exactly once each.
        assert text.count("Apache License\n") == 1, text.count("Apache License\n")
        assert text.count("TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION") == 1
        assert text.count("Permission is hereby granted, free of charge") == 1
        # Crates without an Apache-2.0 option get their own license files verbatim.
        assert "Copyright (c) Bravo Authors\nRedistribution permitted.\n" in text, text
        assert "Copyright (c) Mike" in text, text
        assert "nofile 0.2.0" in text and "no license file" in text, text
        # Apache-2.0-optional crates do not get per-crate file sections.
        assert "--- alpha 1.0.0" not in text, text
        for excluded in ("devdep", "builddep", "macro-derive", "syn-like", "rollprep-engine 0.4.0"):
            assert excluded not in text, excluded
    print("test_render_groups_and_reproduces_texts passed")


def test_committed_file_is_current():
    module = load_generator()
    assert "x86_64-pc-windows-msvc" in module.RELEASE_TARGETS
    cargo = module.find_cargo()
    assert COMMITTED.exists(), "THIRD_PARTY_LICENSES missing; run scripts/generate_third_party_licenses.py"
    if cargo is None:
        print("test_committed_file_is_current SKIPPED (cargo not available)")
        return
    fresh = module.render(module.cargo_metadata(cargo, ROOT / "engine"))
    committed = COMMITTED.read_text(encoding="utf-8")
    assert fresh == committed, (
        "THIRD_PARTY_LICENSES is stale; run python3 scripts/generate_third_party_licenses.py"
    )
    print("test_committed_file_is_current passed")


if __name__ == "__main__":
    test_selects_only_linked_crates()
    test_render_groups_and_reproduces_texts()
    test_committed_file_is_current()
    print("All third-party license tests passed.")
