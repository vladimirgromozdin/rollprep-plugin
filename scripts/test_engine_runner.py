#!/usr/bin/env python3
"""Behavioral tests for RollPrep.lrplugin/EngineRunner.lua outside Lightroom.

Runs the real EngineRunner.run under a Lua 5.1-compatible interpreter with a
stubbed `import` (LrTasks.execute -> os.execute, so the launch command goes
through a real /bin/sh) and a fake long-running engine script. This checks the
shell semantics that matter:

- cancel and timeout must kill the engine process itself, not just the
  backgrounded subshell that launched it;
- the status file still records the engine's exit (the kill) afterwards;
- a normal run still returns the decoded response;
- engine failures produce a short one-line error that points at the log, while
  the full stderr / response body goes to the log file.

A static check also pins the launch template's shape so drift is caught even
where no Lua interpreter is available (then the behavioral part prints SKIP).
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "RollPrep.lrplugin"
ENGINE_RUNNER = PLUGIN / "EngineRunner.lua"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def check_native_dispatch() -> None:
    script = re.search(r"local ENGINE_EXEC_SCRIPT = '([^'\n]*)'", ENGINE_RUNNER.read_text())
    require(script is not None, "missing PID script")
    with tempfile.TemporaryDirectory(prefix="Roll ' A ") as work:
        folder = Path(work)
        pidfile = folder / "test.pid"
        launcher = folder / "rollprep-engine"
        native = folder / "rollprep-engine-native"
        args = [str(folder / "manifest's file.json"), "arg * with quote'", "--follow"]
        for file in [launcher, native, folder / "rollprep-engine-native-native"]:
            file.write_text('#!/bin/sh\nprintf "%s\\n" "$$" "$0" "$@"\n')
            file.chmod(0o755)

        def invoke(executable, expected):
            proc = subprocess.Popen(
                ["/bin/sh", "-c", script.group(1), "sh", str(pidfile), str(executable), *args],
                stdout=subprocess.PIPE, text=True,
            )
            output, _ = proc.communicate(timeout=10)
            require(proc.returncode == 0, "dispatch failed")
            require(pidfile.read_text().strip() == str(proc.pid), "wrong launcher PID")
            require(output.splitlines() == [str(proc.pid), str(expected), *args],
                    "wrong executable, engine PID or arguments")

        invoke(launcher, native)
        invoke(native, native)
        native.chmod(0o644)
        invoke(launcher, launcher)
        native.unlink()
        invoke(launcher, launcher)


def test_launch_template_static() -> None:
    source = ENGINE_RUNNER.read_text(encoding="utf-8")
    # The recorded PID must be the engine's own: a /bin/sh that writes $$ and
    # then execs the engine keeps the same PID as the engine.
    require("ENGINE_EXEC_SCRIPT" in source, "EngineRunner.lua must define ENGINE_EXEC_SCRIPT")
    script = re.search(r"local ENGINE_EXEC_SCRIPT = '([^'\n]*)'", source)
    require(script is not None, "ENGINE_EXEC_SCRIPT must be a plain single-quoted Lua string")
    body = script.group(1)
    require("echo $$" in body, "ENGINE_EXEC_SCRIPT must record $$ (the engine PID after exec)")
    require('exec "$@"' in body, 'ENGINE_EXEC_SCRIPT must exec the engine so $$ is the engine PID')
    require("'" not in body, "ENGINE_EXEC_SCRIPT must not contain single quotes (it is shellQuote'd)")
    require('"$!"' not in source and '"echo", "$!"' not in source,
            "EngineRunner.lua must not record the backgrounded subshell PID ($!)")
    require(re.search(r'"\$!"', source) is None, "EngineRunner.lua must not record $!")
    require("/bin/sh" in source, "the engine must be started through /bin/sh -c ENGINE_EXEC_SCRIPT")
    require("statusPath" in source, "the status-file mechanism must be kept")


LUA_HARNESS = r"""
local pluginPath, workDir, mode = arg[1], arg[2], arg[3]
_PLUGIN = { path = pluginPath }

local waits = {}
local function shellSleep(seconds)
    if mode == "missingStatus" then
        waits[#waits + 1] = seconds
        return
    end
    if mode == "poll" or mode == "small" or mode == "library" then
        -- Simulated elapsed time keeps this independent of machine load.
        waits[#waits + 1] = seconds
        if mode ~= "poll" and #waits < 34 then
            return
        elseif #waits == 10 or #waits == 11 or #waits == 21 then
            local completed = ({ [10] = 4, [11] = 16, [21] = 20 })[#waits]
            local progress = io.open(workDir .. "/progress.json", "w")
            progress:write('{"completed":' .. completed .. ',"total":20}')
            progress:close()
        elseif #waits == 22 or #waits == 34 then
            local response = io.open(workDir .. "/response.json", "w")
            response:write('{"marker":"decoded"}')
            response:close()
            local status = io.open(workDir .. "/response.json.status", "w")
            status:write("0\n")
            status:close()
        end
        return
    end
    os.execute("sleep " .. tostring(seconds))
end

local fakes = {
    LrTasks = {
        execute = function(command)
            if mode == "missingStatus" then
                -- Simulate a completed process whose PID has been reused.
                -- No real probe or signal may leave this test.
                assert(not command:find("/bin/kill", 1, true))
                local output = assert(io.open(workDir .. "/response.json.pid", "w"))
                output:write("987654\ndone\n")
                output:close()
                return 0
            end
            if mode == "poll" or mode == "small" or mode == "library" then return 0 end
            local status = os.execute(command)
            if type(status) == "number" then
                return status
            end
            -- Lua 5.2+: os.execute returns true/nil, "exit", code
            return status and 0 or 1
        end,
        sleep = shellSleep,
        pcall = pcall,
    },
    LrFileUtils = {
        createDirectory = function(path) os.execute("mkdir -p '" .. path .. "'") return true end,
        exists = function(path)
            local handle = io.open(path, "r")
            if handle then handle:close() return "file" end
            return false
        end,
    },
    LrPathUtils = {
        child = function(a, b) return a .. "/" .. b end,
        getStandardFilePath = function(key) return workDir .. "/std-" .. key end,
    },
}

function import(name)
    local fake = fakes[name]
    if not fake then
        error("unexpected import in EngineRunner test: " .. tostring(name))
    end
    return fake
end

local realDofile = dofile
dofile = function(path)
    if path:match("EngineLocator%.lua$") then
        return { resolve = function() return workDir .. "/fake-engine" end }
    end
    return realDofile(path)
end

local pipeTest = mode:sub(1, 4) == "pipe"
local pipes, shellLaunches = 0, 0
if pipeTest then
    local original, execute = io.popen, fakes.LrTasks.execute
    fakes.LrTasks.execute = function(command)
        if not command:find("/bin/kill", 1, true) then shellLaunches = shellLaunches + 1 end
        return execute(command)
    end
    io.popen = function(command, kind)
        pipes = pipes + 1
        if mode == "pipeUnsupported" then error("unavailable") end
        if mode == "pipeNil" then return nil end
        local stream = assert(original(command, kind))
        if mode == "pipeLost" then
            return {
                read = function() stream:read("*l") return nil end,
                close = function() stream:close() end,
            }
        end
        return stream
    end
end
if mode == "pipeAbsent" or mode == "library" then io.popen = nil end

local EngineRunner = dofile(pluginPath .. "/EngineRunner.lua")
local Logger = dofile(pluginPath .. "/Logger.lua")

local cancelAfterEngineStarts = mode == "cancel" or mode == "pipeCancel"
local progress = {
    setCaption = function() end,
    setPortionComplete = function() end,
    isCanceled = function()
        if not cancelAfterEngineStarts then
            return false
        end
        local handle = io.open(workDir .. "/engine-self.pid", "r")
        if handle then handle:close() return true end
        return false
    end,
}

local options = { libraryPreviews = pipeTest or mode == "library" }
if mode == "missingStatus" then
    options.timeoutSeconds = 12
    os.time = function() return 100 + #waits end
elseif mode == "timeout" or mode == "pipeTimeout" then
    options.timeoutSeconds = 1
elseif mode == "poll" or mode == "small" or mode == "library" then
    -- A job starting just before a whole-second tick must still have its
    -- full second. Simulate a clock tick during the first poll.
    options.timeoutSeconds = 1
    local first = true
    os.time = function()
        if first then first = false return 100 end
        return 101
    end
end

if mode == "small" or mode == "library" then
    local output = assert(io.open(workDir .. "/progress.json", "w"))
    output:write(mode == "library" and '{"completed":5,"total":36}' or '{"completed":0,"total":1}')
    output:close()
end

local result, err = EngineRunner.run(
    workDir .. "/manifest.json",
    workDir .. "/response.json",
    workDir .. "/engine.log",
    workDir .. "/progress.json",
    progress, 20, 65, options
)

local out = io.open(workDir .. "/lua-result.txt", "w")
if result then
    out:write("RESULT ", type(result), " ", tostring(type(result) == "table" and result.marker), "\n")
else
    out:write("ERROR ", (tostring(err):gsub("\n", "<NL>")), "\n")
end
out:write("LOGPATH ", Logger.path(), "\n")
if pipeTest then out:write("LAUNCH ", pipes, " ", shellLaunches, "\n") end
if mode == "poll" or mode == "small" or mode == "library" then out:write("POLL ", table.concat(waits, " "), "\n") end
out:close()
"""

FAKE_ENGINE = r"""#!/bin/sh
# Fake RollPrep engine: records its own PID, then behaves per FAKE_MODE.
echo $$ > "$(dirname "$1")/engine-self.pid"
case "$FAKE_MODE" in
  ok)
    printf '{"marker": "decoded", "results": []}' ;;
  fail)
    i=0
    while [ $i -lt 40 ]; do
      echo "Traceback line $i: something deep inside the engine went wrong" >&2
      i=$((i + 1))
    done
    echo "ValueError: preview could not be decoded" >&2
    exit 3 ;;
  badjson)
    printf 'not json at all: {{{ %s' "$(seq 1 200 | tr '\n' ' ')" ;;
  *)
    exec sleep 60 ;;
esac
"""


def find_lua() -> str | None:
    for name in ("lua5.1", "luajit", "lua"):
        path = shutil.which(name)
        if path:
            return path
    return None


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A zombie still answers kill(0); treat zombies as dead.
    stat = Path("/proc/%d/stat" % pid)
    if stat.exists():
        try:
            state = stat.read_text().split(")")[-1].split()[0]
            return state != "Z"
        except OSError:
            return False
    try:
        out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
        return out.stdout.strip() != "" and not out.stdout.strip().startswith("Z")
    except OSError:
        return True


def run_case(lua: str, mode: str) -> tuple[Path, dict]:
    work = Path(tempfile.mkdtemp(prefix="rollprep-engine-runner-"))
    engine = work / "fake-engine"
    engine.write_text(FAKE_ENGINE, encoding="utf-8")
    engine.chmod(0o755)
    (work / "manifest.json").write_text("{}", encoding="utf-8")
    harness = work / "harness.lua"
    harness.write_text(LUA_HARNESS, encoding="utf-8")

    env = dict(os.environ)
    if mode in ("ok", "pipe", "pipeAbsent", "pipeNil", "pipeUnsupported", "pipeLost"):
        env["FAKE_MODE"] = "ok"
    else:
        env["FAKE_MODE"] = mode if mode in ("fail", "badjson") else "sleep"
    proc = subprocess.run(
        [lua, str(harness), str(PLUGIN), str(work), mode],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    sys.stdout.write(proc.stdout)
    sys.stderr.write(proc.stderr)
    require(proc.returncode == 0, "Lua harness failed for mode %s" % mode)

    info: dict = {}
    for line in (work / "lua-result.txt").read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition(" ")
        info[key] = value
    return work, info


def wait_for(predicate, seconds: float) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def cleanup_engine(work: Path) -> None:
    pid_file = work / "engine-self.pid"
    if pid_file.exists():
        try:
            os.kill(int(pid_file.read_text().strip()), signal.SIGKILL)
        except (ProcessLookupError, ValueError):
            pass


def check_engine_killed(lua: str, mode: str, expected_error: str) -> None:
    work, info = run_case(lua, mode)
    try:
        require("ERROR" in info, "%s run must return an error, got %r" % (mode, info))
        require(expected_error in info["ERROR"], "%s error message unexpected: %r" % (mode, info["ERROR"]))
        if mode.startswith("pipe"):
            require(info.get("LAUNCH") == "1 0", "the preview job should start exactly once via popen")
        engine_pid = int((work / "engine-self.pid").read_text().strip())
        require(
            wait_for(lambda: not pid_alive(engine_pid), 5.0),
            "%s: the engine process %d is still running after EngineRunner returned" % (mode, engine_pid),
        )
        status_file = work / "response.json.status"
        require(wait_for(status_file.exists, 5.0), "%s: status file was not written after the kill" % mode)
        status = status_file.read_text().strip()
        require(status.isdigit() and int(status) != 0, "%s: status file must record the kill, got %r" % (mode, status))
        recorded = int(re.search(r"\d+", (work / "response.json.pid").read_text()).group(0))
        require(recorded == engine_pid, "%s: pid file must hold the engine PID %d, got %d" % (mode, engine_pid, recorded))
    finally:
        cleanup_engine(work)
        shutil.rmtree(work, ignore_errors=True)


def check_pipe(lua: str) -> None:
    for mode, counts in [("pipe", "1 0"), ("pipeAbsent", "0 1"), ("pipeNil", "1 1"),
                         ("pipeUnsupported", "1 1"), ("pipeLost", "1 0")]:
        work, info = run_case(lua, mode)
        try:
            require(info.get("LAUNCH") == counts, f"{mode}: unexpected launch counts {info}")
            if mode == "pipeLost":
                require("confirm engine launch" in info.get("ERROR", ""), "no retry after losing an open pipe")
                require((work / "response.json.status").exists(), "engine must be reaped before returning")
            else:
                require(info.get("RESULT") == "table decoded", f"{mode}: no decoded result")
        finally:
            shutil.rmtree(work, ignore_errors=True)
    check_engine_killed(lua, "pipeCancel", "Engine run canceled")
    check_engine_killed(lua, "pipeTimeout", "Engine timed out after")


def check_short_job(lua: str, mode: str) -> None:
    work, info = run_case(lua, mode)
    try:
        require(info.get("RESULT") == "table decoded", "the short run must wait for completion")
        waits = [float(value) for value in info["POLL"].split()]
        require(all(0.01 <= delay <= 0.02 for delay in waits[:18]), "limit short-job exit latency")
        require(waits[-1] >= 0.2, "a stalled short job must back off too")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def check_locator(lua: str) -> None:
    script = r"""
local root = arg[1]
_PLUGIN = { path = root }
local saved = dofile
dofile = function(path)
    if path:match("/Logger%.lua$") or path:match("/Json%.lua$") then return {} end
    return saved(path)
end
local exit, probes, state = 0, 0, 0
local tasks = {
    execute = function(command)
        assert(command:find("/usr/bin/uname -m", 1, true))
        assert(command:find("x86_64", 1, true))
        probes = probes + 1
        return exit
    end,
    pcall = function(fn)
        state = state + 1
        return pcall(fn)
    end,
}
local mocks = {
    LrFileUtils = { exists = function() return true end },
    LrPathUtils = { child = function(a,b) return a .. "/" .. b end },
    LrTasks = tasks,
}
function import(key) return assert(mocks[key]) end
local locator = dofile(root .. "/EngineLocator.lua")
local runner = dofile(root .. "/EngineRunner.lua")
io.popen = nil
local function check(folder)
    local launcher = root .. "/bin/" .. folder .. "/rollprep-engine"
    assert(locator.resolve(root) == launcher, "wrong fallback launcher for " .. folder)
    assert(runner.native() == launcher .. "-native", "wrong native engine for " .. folder)
end
check("mac-x64")
assert(state > 0, "native lookup must allow Lightroom to yield")
exit = 1
check("mac-arm64")
assert(probes == 4)
io.popen = function() error("unavailable") end
exit = 0
check("mac-x64")
io.popen = function() return {read=function() return "" end, close=function() end} end
check("mac-x64")
local before = probes
io.popen = function() return {read=function() return "arm64" end, close=function() end} end
check("mac-arm64")
exit = 1
io.popen = function() return {read=function() return "x86_64" end, close=function() end} end
check("mac-x64")
assert(probes == before, "no extra host calls when machine is known")
"""
    subprocess.run([lua, "-", str(PLUGIN)], input=script, text=True, check=True)


def check_polling(lua: str) -> None:
    work, info = run_case(lua, "poll")
    try:
        require(info.get("RESULT") == "table decoded", "polling must wait for the status file")
        waits = [float(value) for value in info["POLL"].split()]
        require(waits[0] <= 0.05, "a quick crop should not wait a quarter second for the first poll")
        require(all(0 < delay <= 0.25 for delay in waits), "keep cancellation responsive without busy waiting")
        require(waits[9] >= 0.2 and waits[10] >= 0.2, "back off for long rolls")
        require(waits[11] <= 0.05, "poll promptly when the last few frames start finishing")
        require(waits[20] >= 0.2, "a stalled last frame must not cause sustained rapid polling")
        require(waits[21] <= 0.05, "recheck the status file promptly after the final frame")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def check_missing_status(lua: str) -> None:
    work, info = run_case(lua, "missingStatus")
    try:
        require("without recording its status" in info.get("ERROR", ""),
                "a reaped batch job should report missing status before the long timeout")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def check_ok(lua: str) -> None:
    work, info = run_case(lua, "ok")
    try:
        require((work / "response.json.pid").read_text().splitlines()[-1] == "done",
                "a completed batch job must retire its PID before publishing status")
        require(info.get("RESULT") == "table decoded", "ok run must return the decoded response, got %r" % info)
    finally:
        cleanup_engine(work)
        shutil.rmtree(work, ignore_errors=True)


def check_short_error(lua: str, mode: str, needle_in_log: str) -> None:
    work, info = run_case(lua, mode)
    try:
        message = info.get("ERROR", "")
        require(message != "", "%s run must return an error" % mode)
        require("<NL>" not in message, "%s error must be one line: %r" % (mode, message))
        require(len(message) <= 400, "%s error must be short, got %d chars" % (mode, len(message)))
        log_path = info["LOGPATH"]
        require("See log: " + log_path in message, "%s error must point at the log: %r" % (mode, message))
        log_text = Path(log_path).read_text(encoding="utf-8")
        require(needle_in_log in log_text, "%s full detail must be written to the log" % mode)
        require("Traceback line 10" not in message, "%s error must not embed raw stderr" % mode)
    finally:
        cleanup_engine(work)
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    test_launch_template_static()
    check_native_dispatch()
    lua = find_lua()
    if lua is None:
        print("SKIP: no lua5.1/luajit/lua on PATH; EngineRunner behavioral tests not run")
        return 0
    check_locator(lua)
    check_polling(lua)
    check_short_job(lua, "small")
    check_short_job(lua, "library")
    check_pipe(lua)
    check_engine_killed(lua, "cancel", "Engine run canceled")
    check_engine_killed(lua, "timeout", "Engine timed out after")
    check_missing_status(lua)
    check_ok(lua)
    check_short_error(lua, "fail", "Traceback line 39")
    check_short_error(lua, "badjson", "not json at all")
    print("EngineRunner tests passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
