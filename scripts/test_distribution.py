#!/usr/bin/env python3
"""Check the material a contributor or a photographer will receive."""
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT = "https://github.com/vladimirgromozdin/rollprep-plugin"


class DistributionTests(unittest.TestCase):
    def test_tracked_files(self):
        if not (ROOT / ".git").exists():
            self.skipTest("unpacked source without Git metadata")
        files = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
        for name in filter(None, files):
            path = ROOT / name
            self.assertFalse(path.is_symlink(), name)
            self.assertNotRegex(name, r"^(?:local-[^/]+|dist|logs|engine/target)/")
            self.assertNotRegex(name.lower(), r"(?:^|/)\.env(?:$|\.)|\.(?:lrcat.*|lrdata|xmp|dng|arw|raf|nef|cr[23]|orf|rw2|p12|p8|pem|key|log|zip|jpe?g|hei[cf]|tiff?|png|webp|mov|mp4)$")
            # Executables are source scripts. Compiled engines belong only in the release.
            self.assertNotIn(b"\x00", path.read_bytes(), name)
            path.read_text(encoding="utf-8")

    def test_links_and_support_channels(self):
        for name in ("README.md", "CONTRIBUTING.md", "SECURITY.md", "CHANGELOG.md",
                     "docs/install.md", "docs/support.md", "docs/development.md", "docs/release.md"):
            self.assertTrue((ROOT / name).is_file(), name)
        files = list(ROOT.glob("*.md")) + list((ROOT / "docs").rglob("*.md"))
        files += list((ROOT / ".github").rglob("*.yml"))
        for path in files:
            source = path.read_text()
            for link in re.findall(r"\]\(([^ )]+)", source):
                dest = link.split("#", 1)[0]
                if dest and not dest.startswith(("https://", "mailto:")):
                    self.assertTrue((path.parent / dest).is_file(), f"{path.name} references {dest}")
            for url in re.findall(r"https://github\.com/vladimirgromozdin/[^\s)]+", source):
                self.assertEqual("/".join(url.split("/")[:5]).removesuffix(".git"), PROJECT, path.name)
                self.assertNotIn("/master/", url, path.name)
        for template in ("bug_report.yml", "feature_request.yml"):
            self.assertTrue((ROOT / ".github/ISSUE_TEMPLATE" / template).is_file())

    def test_clean_checkout_and_ci(self):
        runner = ROOT / "scripts/test_all.sh"
        self.assertTrue(runner.stat().st_mode & 0o111)
        checks = runner.read_text()
        self.assertIn("cargo test", checks)
        self.assertIn("--locked", checks)
        self.assertIn("test_distribution.py", checks)
        workflow = (ROOT / ".github/workflows/test.yml").read_text()
        for word in ("contents: read", "branches: [main]", "scripts/test_all.sh",
                     "scripts/build_release_binaries.sh", "scripts/smoke_release_zip.py",
                     "windows-2025", "x86_64-pc-windows-msvc", "--windows-x64",
                     "scripts/smoke_windows_zip.py", "windows-build", "windows-x64.zip"):
            self.assertIn(word, workflow)
        self.assertLess(workflow.index("scripts/smoke_windows_zip.py"), workflow.index("name: windows-build"))
        self.assertIn("target-feature=+crt-static", workflow)
        smoke = (ROOT / "scripts/smoke_windows_zip.py").read_text()
        self.assertIn("lua/test_update_check.lua", smoke)
        self.assertIn("lua/test_help.lua", smoke)
        self.assertIn("*.exe", (ROOT / ".gitignore").read_text())
        harness = (ROOT / "scripts/lua/workflow_harness.lua").read_text()
        self.assertIn('config.library == "photo"', harness)
        self.assertIn('read(input.photos[j].path)', harness)
        for word in ("pull_request_target", "contents: write", "secrets."):
            self.assertNotIn(word, workflow)
        for action in re.findall(r"uses:\s*(\S+)", workflow):
            self.assertRegex(action, r"@[a-f0-9]{40}$")
        lua = (ROOT / "scripts/ci_lua_macos.sh").read_text()
        self.assertLess(lua.index("shasum"), lua.index("tar -x"))

    def test_build_scripts_respect_the_lockfile(self):
        for name in ("build_rust_engine.sh", "build_release_binaries.sh"):
            for line in (ROOT / "scripts" / name).read_text().splitlines():
                if line.startswith("cargo build"):
                    self.assertIn("--locked", line)
        self.assertIn('"--locked"', (ROOT / "scripts/test_engine_parity.py").read_text())

    def test_runtime_references_resolve(self):
        for path in (ROOT / "RollPrep.lrplugin").glob("*.lua"):
            for name in re.findall(r"(?:docs|scripts)/[a-zA-Z0-9._/-]+\.(?:md|py|sh)", path.read_text()):
                self.assertTrue((ROOT / name).is_file(), f"{path.name} references {name}")

    def test_synthetic_inputs_only(self):
        for path in (ROOT / "scripts").glob("test_*.py"):
            if path.name != "test_distribution.py":
                self.assertNotIn("fixtures/", path.read_text(), path.name)


if __name__ == "__main__":
    unittest.main()
