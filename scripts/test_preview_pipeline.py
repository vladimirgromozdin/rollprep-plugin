#!/usr/bin/env python3
"""Run the real Lua rendering/engine/catalog workflow against Lightroom fakes.

run_workflow can also replay a v1 manifest against a local engine. The export
delay is a constant or one number of seconds per preview. Stage marks include
Lua processing and file copies, not a real Lightroom export or catalog write.
"""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import threading
import time

from test_engine_runner import find_lua, pid_alive, wait_for

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "RollPrep.lrplugin"
HARNESS = ROOT / "scripts/lua/workflow_harness.lua"


@contextmanager
def _directory(name, parent=None):
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def directory_request(work, kind, value):
    """Implement mkdir and recursive file/directory lists inside this replay."""
    path = Path(value)
    parts = path.relative_to(work).parts
    if not path.is_absolute() or not parts or ".." in parts or kind not in ("mkdir", "f", "d"):
        raise ValueError("Invalid workflow directory request")

    def scan(folder, fd):
        with os.scandir(fd) as entries:
            for entry in entries:
                child = folder / entry.name
                if entry.is_symlink():
                    raise ValueError("Unexpected symlink in workflow directory")
                if entry.is_dir(follow_symlinks=False):
                    if kind == "d":
                        yield str(child)
                    with _directory(entry.name, fd) as nested:
                        yield from scan(child, nested)
                elif kind == "f" and entry.is_file(follow_symlinks=False):
                    yield str(child)

    # Open each component relative to its parent, never through a symlink.
    with ExitStack() as stack:
        fd = stack.enter_context(_directory(work))
        for part in parts:
            if kind == "mkdir":
                try:
                    os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass
            fd = stack.enter_context(_directory(part, fd))
        return True if kind == "mkdir" else list(scan(path, fd))


def run_workflow(work: Path, config: dict, plugin: Path = PLUGIN, timeout: float = 60,
                 wait_for_render=None, on_mark=None, env=None) -> dict:
    """Use a fresh absolute scratch directory. Omit engine for the package's
    real locator, or set it to an absolute fake launcher. Set hostDirectories
    for Python directory operations instead of shell mkdir/find.

    With a v1 manifest, wait_for_render(index) must return only once the
    corresponding source file is complete (one-based index). on_mark(name)
    runs at each stage, including render_start, before the first request.
    """
    lua = find_lua()
    assert lua, "Lua 5.1 required"
    settings = {**config, "clock": True, "waitForRender": wait_for_render is not None}
    if settings.get("manifest"):
        # The plugin's small decoder handles raw UTF-8 but only ASCII
        # escapes. Normalize manifests produced by Python's json.dumps.
        settings["input"] = json.loads(Path(settings.pop("manifest")).read_text())
    (work / "config.json").write_text(json.dumps(settings, ensure_ascii=False))
    marks = {}
    failed = None
    with subprocess.Popen(
        [lua, str(HARNESS), str(plugin), str(work)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env,
        start_new_session=True, bufsize=0,
    ) as proc:
        # A timed-out Lua process can have an engine running in the background.
        expired = threading.Event()

        def stop():
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

        def expire():
            expired.set()
            stop()

        watchdog = threading.Timer(timeout, expire)
        watchdog.start()
        try:
            # LrTasks.sleep in the SDK yields. Substitute a high-resolution
            # host wait rather than shelling out once per progress poll.
            for line in proc.stdout:
                now = time.perf_counter()
                kind, value = line.strip().split(" ", 1)
                if kind == "mark":
                    marks[value] = now
                    if on_mark:
                        on_mark(value)
                elif kind == "DIR" and settings.get("hostDirectories"):
                    # Abort on rejection. Lua can catch a mkdir error and
                    # otherwise continue to open the untrusted path itself.
                    command, path = json.loads(value)
                    entries = directory_request(work, command, path)
                    print(json.dumps(entries, ensure_ascii=False), file=proc.stdin, flush=True)
                elif kind == "RENDER":
                    try:
                        wait_for_render(int(value))
                    except Exception as exc:
                        # Let Workflow stop the native process and unwind.
                        failed = exc
                    print("FAILED" if failed else "READY", value, file=proc.stdin, flush=True)
                elif kind == "sleep":
                    if expired.wait(float(value)):
                        break
                    print("ready", file=proc.stdin, flush=True)
                else:
                    raise ValueError(f"Unknown Lua workflow request {kind}")
            if proc.wait():
                raise RuntimeError("Lua workflow harness failed")
        except BaseException as exc:
            if expired.is_set():
                raise TimeoutError("Lua workflow harness timed out") from exc
            stop()
            raise
        finally:
            watchdog.cancel()
            watchdog.join()
    if failed:
        raise failed
    result = json.loads((work / "result.json").read_text())
    result["marks"] = {name: stamp - marks["start"] for name, stamp in marks.items()}
    return result


# A fake native process verifies the launch, manifest and SIGTERM semantics
# without depending on an installed Rust toolchain. It refuses to open any
# preview that hasn't already been moved out of the incoming directory.
FAKE_ENGINE = r'''#!/usr/bin/env python3
from pathlib import Path
import json, os, sys, time
path = Path(sys.argv[1])
work = path.parents[2]
config = json.loads((work / "config.json").read_text())
mode = config.get("mode")
following = sys.argv[2:3] == ["--follow"]
if following:
    assert sys.argv[3] == str(config.get("count", 4))
    (work / "child.pid").write_text(str(os.getpid()))
    if mode in ("earlyTimeout", "earlyFailure"):
        (path.parent / "progress.json").write_text('{"completed":1,"total":4}')
        (work / "received").touch()
        sys.exit(75 if mode == "earlyTimeout" else 3)
    if mode in ("legacy", "legacyPartial", "missing", "racing", "finishedCancel", "reused"):
        (work / "received").touch()
        sys.exit(1)
    first = json.loads(path.read_text().splitlines()[1])
    preview = Path(first["path"])
    assert preview.parent == path.parent and preview.read_bytes()
    (work / "received").touch()
    if mode in ("engineCancel", "throw", "cancel", "timeout"):
        time.sleep(12)
        sys.exit(1)
    if mode in ("engineFailure", "lateTimeout"):
        (path.parent / "progress.json").write_text('{"completed":1,"total":4}')
    for _ in range(500):
        if path.read_bytes().endswith(b"]}\n"):
            if mode != "lateTimeout" or (work / "progressSeen").exists():
                break
        time.sleep(.005)
    if mode in ("engineFailure", "lateTimeout"):
        assert path.read_bytes().endswith(b"]}\n")
        sys.exit(75 if mode == "lateTimeout" else 3)
else:
    assert len(sys.argv) == 2, sys.argv
manifest = json.loads(path.read_bytes())
assert manifest["version"] == 1
rows = []
for photo in manifest["photos"]:
    preview = Path(photo["path"])
    assert preview.parent == path.parent
    data = preview.read_bytes()
    if data.startswith(b"\xff\xd8"):
        assert data.endswith(b"\xff\xd9")
        value = "cache-" + chr(data[-3])
    else:
        value = data.decode()
    rows.append([photo["id"], value])
(work / "seen.json").write_text(json.dumps(rows))
results = [dict(id=key, status="ok", crop=dict(left=int(key)/100, top=.1, right=.9, bottom=.9, angleDegrees=0))
           for key, _ in rows]
if mode in ("partial", "legacyPartial", "launchFailPartial"):
    results = results[:1]
if mode == "wrongId":
    results[0]["id"] = "not-a-rendition"
if mode == "reordered":
    results.reverse()
print(json.dumps(dict(version=1, results=results)))
'''


def case(mode="ok", **options):
    with tempfile.TemporaryDirectory(prefix="rollprep workflow ' ") as folder:
        work = Path(folder)
        launcher = work / "rollprep-engine"
        launcher.write_text(FAKE_ENGINE)
        launcher.chmod(0o755)
        if mode != "python":
            (work / "rollprep-engine-native").symlink_to(launcher)
        config = dict(mode=mode, engine=str(launcher), captureLog=True, **options)
        if options.get("previewPath"):
            (work / "outside.jpg").write_text("outside")
        state = run_workflow(work, config, timeout=20)
        if options.get("previewPath"):
            outside = work / "outside.jpg"
            assert outside.exists() and outside.read_text() == "outside", state
            if options["previewPath"] in ("occupied", "self"):
                assert (Path(state["temp"]) / "preview-2.jpg").read_text() == "unexpected", state
        if state.get("foreign"):
            assert Path(state["foreign"]).read_text() == "other run", state
        if options.get("lateExport"):
            assert not state.get("deletedLateFolder"), state
            assert Path(state["latePath"]).read_text() == "unexpected", state
            assert (Path(state["temp"]) / "preview-1.jpg").is_file(), state
        if options.get("extraFile"):
            temp = Path(state["temp"])
            assert (temp / options["extraFile"]).read_text() == "unexpected", state
            assert (temp / "preview-1.jpg").is_file(), "cleanup started before checking ownership"
        pidfile = work / "child.pid"
        if pidfile.exists():
            pid = int(pidfile.read_text())
            assert wait_for(lambda: not pid_alive(pid), 2), f"child still running after {mode}"
        seen = work / "seen.json"
        state["seen"] = json.loads(seen.read_text()) if seen.exists() else None
        state["kept"] = Path(state["temp"]).exists()
        assert state["portions"] == sorted(state["portions"]), state
        return state


def check_render_callback():
    with tempfile.TemporaryDirectory(prefix="rollprep-render-pipe-") as folder:
        work = Path(folder)
        launcher = work / "rollprep-engine"
        launcher.write_text(FAKE_ENGINE)
        launcher.chmod(0o755)
        previews = [work / f"export-{i}.jpg" for i in range(3)]
        manifest = work / "source.json"
        manifest.write_text(json.dumps({"photos": [{"path": str(path)} for path in previews]}))
        marks, ready = [], []
        def release(index):
            assert marks[-1] == "render_start"
            previews[index - 1].write_text(str(index))
            ready.append(index)
        state = run_workflow(work, {"engine": str(launcher), "manifest": str(manifest)},
                             wait_for_render=release, on_mark=marks.append)
        assert ready == [1, 2, 3] and state["kind"] == "info", state
        assert list(state["marks"]) == marks


def check_retry_progress():
    for mode in ("earlyTimeout", "lateTimeout"):
        state = case(mode, waitAt=2)
        assert len(state["launches"]) == 2 and state["kind"] == "info", state
        assert not state["staleProgress"], state


def check_late_cancel():
    for mode, count, launches in (("legacy", 4, 2), ("ok", 1, 1), ("ok", 4, 1)):
        for phase in ("wake", "progress"):
            state = case(mode, count=count, cancelOnSuccess=phase, replace=True)
            assert len(state["launches"]) == launches and state["canceled"], state
            assert not state["signals"] and "catalog_start" not in state["marks"], state
            assert [photo["CropLeft"] for photo in state["crops"]] == [.2] * count, state
            assert "Cropping canceled" in state["message"] and "canceled by user" not in state["message"], state
    state = case("earlyTimeout", waitAt=2, cancelBeforeRetry=True, replace=True)
    assert state["canceled"] and len(state["launches"]) == 1, state
    assert not state["signals"] and "catalog_start" not in state["marks"], state
    assert [photo["CropLeft"] for photo in state["crops"]] == [.2] * 4, state


def check_cancel_before_apply():
    for caption in ("Getting crops ready", "Saving crops in Lightroom"):
        state = case(cancelOnSuccess=caption, replace=True)
        assert state["canceled"] and "engine_end" in state["marks"], state
        assert not state["signals"] and "catalog_start" not in state["marks"], state
        assert [photo["CropLeft"] for photo in state["crops"]] == [.2] * 4, state
        assert state["kind"] == "info" and "Restored 4 previous crops." in state["message"], state

    # A cancel once the apply transaction is in progress must not split the roll.
    state = case(cancelOnSuccess="Updating photo 2 of 4", replace=True)
    assert state["canceled"] and "catalog_end" in state["marks"], state
    assert [photo["CropLeft"] for photo in state["crops"]] == [.1] * 4, state
    assert state["kind"] == "info" and "Cropped all 4 photos" in state["message"], state


def check_preview_ownership():
    # A mistaken success path must not move an unrelated file into the
    # run folder, even when cancellation immediately deletes that folder.
    state = case("python", previewPath="outsideOnly", cancelAt=2, replace=True)
    assert not state["kept"] and not state["launches"], state
    # If Lightroom also left an unclaimed file in incoming, retain it.
    state = case("python", previewPath="outside", cancelAt=2, replace=True)
    assert state["kept"] and not state["launches"], state
    for bad_path in ("outside", "traversal", "earlier", "nul", "occupied", "self"):
        state = case(previewPath=bad_path, waitAt=2, replace=True, reverse=True)
        assert state["seen"] == [["1", "4"], ["3", "2"], ["4", "1"]], state
        assert state["kind"] == "info" and "Couldn’t process 1 photo." in state["message"], state
        assert [p["CropLeft"] for p in state["crops"]] == [.04, .03, .2, .01], state
    state = case(previewPath="alias", reverse=True)
    assert state["seen"] == [["1", "4"], ["2", "3"], ["3", "2"], ["4", "1"]], state
    assert state["kind"] == "info" and not state["kept"], state


def check_directory_ownership():
    for target in ("run", "incoming", "debug"):
        for failure in ("missing", "collision", "preexisting"):
            if target == "run" and failure == "preexisting":
                # A pre-existing run directory gets its own suffix. The
                # same-second name collision is covered in the Lua units.
                continue
            state = case("python", directoryFailure=target, debug=target == "debug",
                         missing=failure == "missing", preexisting=failure == "preexisting",
                         replace=True)
            assert not state["launches"] and not state["renders"], state
            assert state["kind"] == "critical" and "folder" in state["message"].lower(), state
            assert [p["CropLeft"] for p in state["crops"]] == [.2] * 4, state
            assert ("on this Mac" in state["message"]) == (target != "run"), state
            if failure != "missing":
                assert state.get("foreign"), state
            if target != "incoming":
                assert not state["writes"], state

    # A host that creates the folder but returns no explicit status is OK.
    state = case("python", directoryFailure="noStatus")
    assert state["kind"] == "info" and not state["kept"], state


def check_cleanup_ownership():
    state = case("python")
    assert state["kind"] == "info" and not state["kept"], state
    state = case("python", cleanupFailure=True)
    assert state["kind"] == "info" and state["kept"], state
    assert "Cropped all 4 photos" in state["message"] and "on this Mac" in state["message"], state
    # A rejected preview destination was never ours. Even a confirmed
    # shutdown during export must leave it intact and name the folder.
    for bad_path in ("occupied", "self"):
        for mode, cancel_at in (("python", 2), ("cancel", 2), ("cancel", 3)):
            state = case(mode, previewPath=bad_path, cancelAt=cancel_at,
                         waitAt=2 if mode == "cancel" else None, replace=True)
            assert state["kept"] and "on this Mac" in state["message"], state
            assert state["kind"] == "info" and "Cropping canceled" in state["message"], state
            assert [p["CropLeft"] for p in state["crops"]] == [.2] * 4, state
            assert "catalog_start" not in state["marks"], state
            assert len(state["signals"]) == (mode == "cancel"), state
        state = case(count=2, errorAt=1, previewPath=bad_path, replace=True)
        assert not state["launches"] and state["kind"] == "critical", state
        assert state["kept"] and "on this Mac" in state["message"], state
        assert [p["CropLeft"] for p in state["crops"]] == [.2, .2], state

    # A foreign path can turn up even if the exporter never visits its
    # index. Check the entire directory before removing the first preview.
    for extra in ("preview-9.jpg", "notes.txt", "other/notes.txt", "incoming/busy.jpg"):
        for cancel_at in (2, None):
            state = case("python", extraFile=extra, cancelAt=cancel_at, replace=True)
            assert state["kept"] and "on this Mac" in state["message"], state
            assert state["kind"] == "info", state
            expected = [.2] * 4 if cancel_at else [.01, .02, .03, .04]
            assert [p["CropLeft"] for p in state["crops"]] == expected, state

    state = case("python", lateExport=True, cancelAt=2, replace=True)
    assert state["kept"] and "on this Mac" in state["message"], state

    # Ordinary failed exports leave no unexpected files. They still
    # permit cleanup after the active process has stopped.
    for mode in ("python", "cancel"):
        state = case(mode, errorAt=2, cancelAt=3, replace=True,
                     waitAt=2 if mode == "cancel" else None)
        assert not state["kept"] and state["kind"] == "info", state
        assert [p["CropLeft"] for p in state["crops"]] == [.2] * 4, state


def check_rendition_identity():
    # A protected photo belongs to the selection but was never sent for export.
    state = case("python", renditionIds=[3, 1, 4], protected=4)
    assert state["kind"] == "critical" and not state["launches"] and not state["writes"], state
    assert state["crops"][3]["CropLeft"] == .2, state

    # Sequential manifest IDs alone cannot detect an incorrect SDK iterator.
    for ids, failed in (([1, 2, 2, 4], None), ([1, 2, 9, 4], None),
                        ([1, 2, False, 4], None), ([1, 2, 3], None),
                        ([1, 2, 3, 4, 1], None), ([1, 2, 2, 4], 3)):
        state = case(renditionIds=ids, waitAt=2, errorAt=failed, replace=True)
        assert state["kind"] == "critical" and "match the previews" in state["message"] and "rendition" in state["log"].lower(), state
        assert "catalog_start" not in state["marks"] and state["kept"], state
        assert len(state["signals"]) == 1 and "-TERM" in state["signals"][0], state
        assert [write["left"] for write in state["writes"]] == [0] * 4 + [.2] * 4, state
        assert [photo["CropLeft"] for photo in state["crops"]] == [.2] * 4, state

    state = case("python", renditionIds=[1, 2, 4], replace=True)
    assert state["kind"] == "critical" and not state["launches"], state
    assert [photo["CropLeft"] for photo in state["crops"]] == [.2] * 4, state

    state = case(renditionIds=[1, 1, 3, 4], waitAt=2, cancelAt=2, replace=True)
    assert state["kind"] == "info" and "Cropping canceled" in state["message"], state
    assert not state["kept"] and [photo["CropLeft"] for photo in state["crops"]] == [.2] * 4, state

    # Distinct copies of one filename in reverse order, with a valid render failure.
    state = case(renditionIds=[4, 3, 2, 1], errorAt=2, replace=True)
    assert state["kind"] == "info" and "Couldn’t process 1 photo." in state["message"], state
    assert [photo["CropLeft"] for photo in state["crops"]] == [.04, .03, .2, .01], state


def check_response_validation():
    for mode, count in (("launchFailPartial", 4), ("wrongId", 1)):
        state = case(mode, count=count, replace=True)
        assert state["kind"] == "critical" and "catalog_start" not in state["marks"], state
        assert [photo["CropLeft"] for photo in state["crops"]] == [.2] * count, state


def check_uncertain_stop():
    for mode in ("probeFailure", "delayedStatus"):
        state = case(mode)
        assert not state["signals"] and state["kind"] == "info", state
        assert len(state["writes"]) == 4 and not state["kept"], state
    for mode in ("stopThrow", "stopNoPid", "stopNoStatus", "stopAfterTerm", "stopAfterKill"):
        state = case(mode, cancelAt=2, replace=True)
        assert "catalog_start" not in state["marks"], state
        assert [photo["CropLeft"] for photo in state["crops"]] == [.2] * 4, state
        if mode in ("stopAfterTerm", "stopAfterKill"):
            assert state.get("wrapperFinished") and not state["kept"], state
            assert len(state["signals"]) == (1 if mode == "stopAfterTerm" else 2), state
        else:
            assert state["kept"] and "on this Mac" in state["message"], state
            assert "confirm" in state["message"] and state["kind"] == "critical", state


def check_poll_failure():
    for count, launches in ((1, 1), (4, 2)):
        state = case("pollThrow", count=count, replace=True)
        assert len(state["launches"]) == launches and not state["launches"][-1]["follow"], state
        assert "progress scope unavailable" in state["log"] and "progress scope" not in state["message"] and state["kind"] == "critical", state
        assert state["kept"] and "catalog_start" not in state["marks"], state
        assert [photo["CropLeft"] for photo in state["crops"]] == [.2] * count, state
        assert len(state["signals"]) == 1 and "-TERM '999999999'" in state["signals"][0], state


def check_detection_stop():
    # Cancel and timeout must name the original problem even if a process
    # probe throws. Never apply the partially written response.
    for mode, count, retry, signals in (
        ("stopNoStatus", 4, False, 2),
        ("stopNoPid", 1, False, 0),
        ("stopThrow", 4, True, 0),
        ("stopAfterTerm", 1, False, 1),
        ("stopAfterKill", 4, True, 2),
    ):
        for reason, options in (
            ("Cropping canceled", dict(cancelOnSuccess="Checking a preview")),
            ("took too long", dict(forceTimeout=True)),
        ):
            state = case(mode, count=count, retry=retry, replace=True, **options)
            assert len(state["launches"]) == 1 + retry, state
            assert len(state["signals"]) == signals, state
            assert "catalog_start" not in state["marks"] and state["portions"][-1] > 25, state
            assert [v["left"] for v in state["writes"]] == [0] * count + [.2] * count, state
            confirmed = mode in ("stopAfterTerm", "stopAfterKill")
            severity = "info" if confirmed and not options.get("forceTimeout") else "critical"
            assert state["kind"] == severity and state["kept"], state
            assert reason in state["message"] and "on this Mac" in state["message"], state
            if options.get("forceTimeout"):
                assert "Reading preview" in state["log"] and "fewer photos" in state["message"], state
            assert bool(state.get("wrapperFinished")) == confirmed, state
            assert ("couldn’t confirm" in state["message"]) != confirmed, state

    state = case("stopNoStatus", pollError=True, replace=True)
    assert "progress scope unavailable" in state["log"] and "progress scope" not in state["message"], state
    assert "couldn’t confirm" in state["message"] and state["kept"], state
    assert "catalog_start" not in state["marks"] and [p["CropLeft"] for p in state["crops"]] == [.2] * 4, state


def check_split_control_files():
    # The shell publishes a line per record. The prefix of a PID can
    # belong to a different process and is never safe to signal.
    state = case("stopAfterTerm", splitPid=True, splitStatus=True, cancelAt=2, replace=True)
    assert len(state["signals"]) == 1 and "-TERM '999999999'" in state["signals"][0], state
    assert state.get("wrapperFinished") and not state["kept"], state
    assert state["kind"] == "info" and [v["CropLeft"] for v in state["crops"]] == [.2] * 4, state

    # A missing newline cannot acknowledge shutdown or publish success.
    state = case("stopNoStatus", splitStatus=True, cancelAt=2, replace=True)
    assert len(state["signals"]) == 1 and state["kept"], state
    assert "couldn’t confirm" in state["message"], state
    state = case("delayedStatus", splitStatus=True)
    assert not state["signals"] and state["kind"] == "info" and len(state["writes"]) == 4, state


def check_process_lifecycle():
    check_directory_ownership()
    check_cleanup_ownership()
    check_preview_ownership()
    check_rendition_identity()
    check_split_control_files()
    check_detection_stop()
    check_poll_failure()
    check_uncertain_stop()
    check_response_validation()
    check_late_cancel()
    check_cancel_before_apply()
    check_retry_progress()
    for mode in ("missing", "racing", "finishedCancel", "reused", "timeout",
                 "engineFailure", "earlyFailure", "legacyPartial"):
        cancel = mode in ("finishedCancel", "reused")
        state = case(mode, waitAt=2, cancelAt=2 if cancel else None, replace=True)
        if mode == "racing":
            assert state["kind"] == "info" and len(state["launches"]) == 2, state
        else:
            assert [photo["CropLeft"] for photo in state["crops"]] == [.2] * 4, state
            assert "catalog_start" not in state["marks"], state
            # A canceled run with the exit status removed has no wrapper
            # confirmation. Preserve the folder even if the PID is stale.
            assert state["kind"] == ("info" if mode == "finishedCancel" else "critical"), state
            if mode == "reused":
                assert state["kept"] and "on this Mac" in state["message"], state
        if mode == "missing":
            assert "without recording" in state["log"] and "one photo" in state["message"], state
        if mode == "timeout":
            assert "took too long" in state["message"] and state["signals"], state
        else:
            assert not state["signals"], state
        if mode in ("engineFailure", "earlyFailure"):
            assert len(state["launches"]) == 1 and "exit status 3" in state["log"] and "exit status" not in state["message"], state


def check_library_startup():
    state = case("missingLauncher", library="ok")
    assert state["kind"] == "critical" and "How to install" in state["message"], state
    assert "/private/test" in state["log"] and "/private/test" not in state["message"], state
    assert not state["launches"] and not state["writes"], state

    state = case(library="ok")
    assert state["launches"] == [dict(at=0, follow=False)], state
    assert state["renders"] == 0 and not state["kept"], state
    assert state["seen"] == [[str(i), f"cache-{i}"] for i in range(1, 5)], state
    assert [photo["CropLeft"] for photo in state["crops"]] == [.01, .02, .03, .04], state
    state = case(library="invalid", errorAt=1)
    assert state["launches"] == [dict(at=2, follow=True)], state
    assert state["renders"] == 4 and state["seen"] == [[str(i), str(i)] for i in range(2, 5)], state
    assert "Couldn’t process 1 photo." in state["message"] and state["kept"], state
    state = case("allFail", library="invalid")
    assert not state["launches"] and not state["writes"] and state["kept"], state
    assert "couldn’t make any previews" in state["message"] and state["seen"] is None, state
    state = case(library="cancel")
    assert not state["launches"] and not state["writes"] and not state["kept"], state
    assert state["seen"] is None and "Cropping canceled" in state["message"], state


def check():
    check_library_startup()
    check_render_callback()
    check_process_lifecycle()
    active = dict(at=1, follow=True)
    batch = dict(at=4, follow=False)
    state = case(waitAt=2, reverse=True, delay=[0, 0, 0, 0])
    assert state["launches"] == [active], state
    assert state["seen"] == [["1", "4"], ["2", "3"], ["3", "2"], ["4", "1"]], state
    assert [photo["CropLeft"] for photo in state["crops"]] == [.04, .03, .02, .01]
    assert not state["kept"] and state["kind"] == "info"
    summary = state["lastRun"]
    assert summary["outcome"] == "completed" and summary["source"] == "export", summary
    assert summary["selected"] == 4 and summary["cropped"] == 4 and summary["seconds"] >= 0
    assert "preview-" not in str(summary) and "/" not in str(summary)
    marks = state["marks"]
    order = ("start", "render_start", "launch_start", "launch_end", "render_end",
             "engine_end", "catalog_start", "catalog_end", "finish")
    assert [marks[key] for key in order] == sorted(marks.values()), marks
    state = case(errorAt=1, claimFailAt=3, waitAt=3, replace=True)
    assert state["launches"] == [dict(at=2, follow=True)], state
    assert state["seen"] == [["2", "2"], ["4", "4"]], state
    assert [photo["CropLeft"] for photo in state["crops"]] == [.2, .02, .2, .04]
    assert state["kept"] and "Couldn’t process 2 photos." in state["message"]
    assert state["lastRun"]["failed"] == 2 and state["lastRun"]["cropped"] == 2
    failed = case("allFail")
    assert failed["launches"] == []
    assert failed["lastRun"]["outcome"] == "error" and failed["lastRun"]["stage"] == "previews"
    assert case("python")["launches"] == [batch]
    assert case(count=1)["launches"] == [dict(at=1, follow=False)]
    for mode in ("legacy", "launchFail"):
        state = case(mode, waitAt=2 if mode == "legacy" else None)
        assert state["launches"] == [active, batch], state
        assert state["kind"] == "info" and not state["kept"] and len(state["seen"]) == 4, state
        assert not state["signals"], state
    for mode in ("cancel", "engineCancel", "throw", "partial", "reordered"):
        state = case(mode, waitAt=2, cancelAt=2 if mode == "cancel" else None, replace=True)
        assert state["launches"] == [active], state
        assert [photo["CropLeft"] for photo in state["crops"]] == [.2] * 4, state
        assert "catalog_start" not in state["marks"], state
        if mode == "cancel":
            assert state["kind"] == "info" and not state["kept"], state
            assert state["lastRun"]["outcome"] == "canceled"
        else:
            canceled = mode == "engineCancel"
            assert state["kind"] == ("info" if canceled else "critical") and state["kept"], state
            assert state["lastRun"]["outcome"] == ("canceled" if canceled else "error")
        assert bool(state["signals"]) == (mode in ("cancel", "engineCancel", "throw")), state


def check_real_engines(native: Path):
    """Test the Lua writer against the real Rust follower and Python fallback."""
    from test_engine_py import synthetic_negative

    with tempfile.TemporaryDirectory(prefix="rollprep-lua-bridge-") as directory:
        root = Path(directory)
        preview = root / "série 1.bmp"
        synthetic_negative(preview)
        source = root / "input.json"
        source.write_text(json.dumps({
            "version": 1,
            "settings": {"format": "35mm", "saveCandidates": True, "stabilizeRoll": True},
            "photos": [{"id": str(i), "path": str(preview)} for i in range(2)],
        }))
        for name, engine in [("native", native), ("python", PLUGIN / "engine_py/rollprep_engine.py")]:
            work = root / name
            work.mkdir()
            launcher = work / "rollprep-engine"
            launcher.symlink_to(engine.resolve())
            if name == "native":
                (work / "rollprep-engine-native").symlink_to(engine.resolve())

            def release(index):
                if index == 2 and name == "native":
                    # Withhold the second preview until the first is detected.
                    assert wait_for(lambda: any(work.glob("temp/RollPrep-*/debug/1.svg")), 15)

            result = run_workflow(work, dict(engine=str(launcher), manifest=str(source), debug=True),
                                  wait_for_render=release)
            expected = dict(at=1, follow=True) if name == "native" else dict(at=2, follow=False)
            assert result["launches"] == [expected] and result["kind"] == "info", result
            run = Path(result["temp"])
            manifest = run / "manifest.json"
            payload = json.loads(manifest.read_text())
            assert payload["version"] == 1
            assert [item["id"] for item in payload["photos"]] == ["1", "2"]
            response = (run / "response.json").read_bytes()
            assert response == subprocess.check_output([engine, manifest], timeout=60)
            assert all(item["status"] == "ok" for item in json.loads(response)["results"])


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", type=Path, help="also check a built native engine and Python")
    args = parser.parse_args()
    if find_lua():
        check()
        if args.native:
            check_real_engines(args.native)
        print("Lua preview pipeline tests passed")
    else:
        print("SKIP: no Lua interpreter for preview pipeline tests")
