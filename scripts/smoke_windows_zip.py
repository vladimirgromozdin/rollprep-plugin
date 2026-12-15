#!/usr/bin/env python3
"""Run the extracted x64 engine and the plugin's Lua workflow on Windows."""
import json
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from package_release import MODULES, PLUGIN_DIR_NAME, WINDOWS_ENGINE, sha256_of, validate_windows
from release_version import plugin_version
from smoke_release_zip import SMOKE_SETTINGS, extract_zip, run_engine, write_manifest, write_sample

SCRIPTS = Path(__file__).resolve().parent


def workflow(lua, plugin, image, work, count, **options):
    work.mkdir()
    (work / "temp").mkdir()
    (work / "appData").mkdir()
    config = {
        "windows": True,
        "input": {"settings": dict(SMOKE_SETTINGS, insetMode="auto"), "photos": [{"path": str(image)}] * count},
        "captureLog": True,
        **options,
    }
    (work / "config.json").write_text(json.dumps(config), encoding="utf-8")
    subprocess.run([lua, SCRIPTS / "lua/workflow_harness.lua", plugin, work], check=True, timeout=90)
    state = json.loads((work / "result.json").read_text(encoding="utf-8"))
    assert state.get("log") and "AutoCrop command started" in state["log"], state
    assert state.get("resolvedEngine") == str(plugin / WINDOWS_ENGINE), state
    assert not state["signals"] and len(state["launches"]) == 1, state
    library = bool(options.get("library"))
    assert state["lastRun"]["source"] == ("library" if library else "export"), state
    assert state["launches"][0]["follow"] == (count > 1 and not library), state
    if options.get("cancelAt"):
        assert state["lastRun"]["outcome"] == "canceled", state
        assert state["launches"][0]["status"] == 130, state
        assert all(crop["CropLeft"] == 0.2 for crop in state["crops"]), state
    else:
        assert state["launches"][0]["status"] == 0, state
        assert state["lastRun"]["cropped"] == count, state
        for crop in state["crops"]:
            assert 0.15 < crop["CropLeft"] < 0.23 and 0.77 < crop["CropRight"] < 0.85, crop
            assert 0.15 < crop["CropTop"] < 0.24 and 0.76 < crop["CropBottom"] < 0.85, crop
    if options.get("debug"):
        folder = Path(state["temp"])
        svg = ET.parse(folder / "debug" / "1.svg")
        link = svg.find("{http://www.w3.org/2000/svg}image").get("href")
        # Windows can address the same directory by a short or long name.
        # Check that the escaped local URL actually resolves to this preview.
        target = urlsplit(link)
        assert target.scheme == "file" and not (target.netloc or target.query or target.fragment), link
        assert " " not in link and "%23" in link, link
        assert Path(url2pathname(target.path)).samefile(folder / "preview-1.jpg"), link
    else:
        assert not list((work / "temp").iterdir()), state
    print(f"PASS {work.name}: {count} scan(s), {state['lastRun']['outcome']}")


def smoke(archive):
    if sys.platform != "win32":
        raise SystemExit("Run the Windows ZIP smoke test on Windows.")
    lua = shutil.which("lua5.1") or shutil.which("lua")
    assert lua, "Lua 5.1 required"
    checksum = archive.with_suffix(".zip.sha256").read_text(encoding="ascii").strip()
    assert checksum == f"{sha256_of(archive)}  {archive.name}"
    with tempfile.TemporaryDirectory(prefix="RollPrep (test) & scans ") as folder:
        work = Path(folder)
        root = extract_zip(archive, work / "plugin files")
        plugin = root / PLUGIN_DIR_NAME
        expected = {"LICENSE", "THIRD_PARTY_LICENSES", "BUILD.txt", WINDOWS_ENGINE}
        expected.update(f"{module}.lua" for module in MODULES)
        assert {file.relative_to(root).as_posix() for file in root.rglob("*") if file.is_file()} == {
            f"{PLUGIN_DIR_NAME}/{name}" for name in expected
        }
        exe = plugin / WINDOWS_ENGINE
        validate_windows(exe)
        # Only the extracted plugin contains the release label in BUILD.txt.
        for script in ("lua/test_update_check.lua", "lua/test_help.lua"):
            subprocess.run([lua, SCRIPTS / script, plugin], check=True, timeout=60)
        sample = write_sample(work)
        photo = work / "negative.jpg"
        subprocess.run(["magick", sample, "-quality", "85", photo], check=True)
        original = sha256_of(photo)
        native = work / "série 東京"
        native.mkdir()
        manifest = write_manifest(native, shutil.copy(photo, native / "35mm.jpg"))
        run_engine("Windows x64", [exe, manifest], "rust-v" + plugin_version(root))
        workflow(lua, plugin, photo, work / "single", 1)
        workflow(lua, plugin, photo, work / "batch", 4)
        workflow(lua, plugin, photo, work / "library previews", 4, library="photo")
        workflow(lua, plugin, photo, work / "debug #1", 1, debug=True)
        workflow(lua, plugin, photo, work / "cancel and restore", 3, replace=True, cancelAt=2)
        assert sha256_of(photo) == original
    print("PASS Windows ZIP", checksum)


if __name__ == "__main__":
    smoke(Path(sys.argv[1]))
