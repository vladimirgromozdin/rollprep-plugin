#!/usr/bin/env python3
"""Tests for the in-plugin "update available" check.

The static part always runs and pins the Lightroom-runtime-sensitive shape of
UpdateCheck.lua and its Dialog.lua wiring. The Lua part runs the module's pure
helpers and start() glue under a stubbed `import` when a Lua 5.1-compatible
interpreter is on PATH; otherwise it prints SKIP and exits 0.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "RollPrep.lrplugin"
UPDATE_CHECK = PLUGIN / "UpdateCheck.lua"
DIALOG = PLUGIN / "Dialog.lua"
LUA_TEST = ROOT / "scripts" / "lua" / "test_update_check.lua"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def test_update_check_static() -> None:
    require(UPDATE_CHECK.exists(), "RollPrep.lrplugin/UpdateCheck.lua is missing")
    source = UPDATE_CHECK.read_text(encoding="utf-8")
    for literal in (
        "LrTasks.startAsyncTask",
        "LrTasks.pcall",
        '"https://api.github.com/repos/vladimirgromozdin/rollprep-plugin/releases/latest"',
        '"https://github.com/vladimirgromozdin/rollprep-plugin/"',
        "86400",
        "User-Agent",
        "X-GitHub-Api-Version",
        "updateCheckedAt",
        "updateLatestTag",
        "updateLatestUrl",
        "Json.decode",
    ):
        require(literal in source, "UpdateCheck.lua missing literal: %s" % literal)
    require(
        re.search(r"LrHttp\.get\s*,\s*API\s*,\s*\w+\s*,\s*\d+\s*\)", source) is not None,
        "UpdateCheck.lua must call LrHttp.get through LrTasks.pcall with an explicit timeout",
    )
    require(
        re.search(r"pcall\s*\(\s*Json\.decode", source) is not None,
        "Json.decode raises on bad input and must be wrapped in pcall",
    )
    for forbidden in ("LrDialogs", "LrJson"):
        require(forbidden not in source, "UpdateCheck.lua must not reference %s" % forbidden)


def test_dialog_wiring_static() -> None:
    source = DIALOG.read_text(encoding="utf-8")
    for literal in (
        "checkForUpdates = true",
        "UpdateCheck.start",
        "openUrlInBrowser",
        "updateAvailable",
        "updateNotice",
        "Check GitHub for updates daily",
        "/UpdateCheck.lua",
    ):
        require(literal in source, "Dialog.lua missing literal: %s" % literal)

    defaults = re.search(r"local DEFAULTS = \{(.*?)\n\}", source, re.S)
    remembered = re.search(r"local REMEMBERED = \{(.*?)\n\}", source, re.S)
    require(defaults is not None and remembered is not None, "Dialog.lua DEFAULTS/REMEMBERED tables not found")
    require("checkForUpdates = false" in defaults.group(1), "Automatic checks must be opt-in for new installs")
    require("checkForUpdates = true" in remembered.group(1), "checkForUpdates must be remembered")
    for key in ("updateCheckedAt", "updateLatestTag", "updateLatestUrl", "updateAvailable", "updateNotice", "updateUrl"):
        require(key not in defaults.group(1), "%s must not be in DEFAULTS (saving would clobber it)" % key)
        require(key not in remembered.group(1), "%s must not be in REMEMBERED" % key)


def find_lua() -> str | None:
    for name in ("lua5.1", "luajit", "lua"):
        path = shutil.which(name)
        if path:
            return path
    return None


def test_update_check_lua(script: Path = LUA_TEST) -> bool:
    lua = find_lua()
    if lua is None:
        print("SKIP: no lua5.1/luajit/lua on PATH; UpdateCheck Lua unit tests not run")
        return False
    result = subprocess.run(
        [lua, str(script), str(PLUGIN)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    require(result.returncode == 0, "%s failed under %s" % (script.name, lua))
    return True


def main() -> int:
    test_update_check_static()
    test_dialog_wiring_static()
    ran_lua = test_update_check_lua()
    if ran_lua:
        test_update_check_lua(LUA_TEST.with_name("test_help.lua"))
        print("Update check tests passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
