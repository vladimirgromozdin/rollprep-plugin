local LrFileUtils = import "LrFileUtils"
local LrTasks = import "LrTasks"

local Copy = dofile(_PLUGIN.path .. "/Copy.lua")
local Json = dofile(_PLUGIN.path .. "/Json.lua")
local EngineLocator = dofile(_PLUGIN.path .. "/EngineLocator.lua")
local Logger = dofile(_PLUGIN.path .. "/Logger.lua")
local Windows = WIN_ENV and dofile(_PLUGIN.path .. "/Windows.lua")

local EngineRunner = {}

-- Run through `/bin/sh -c ENGINE_EXEC_SCRIPT sh PIDFILE ENGINE MANIFEST`: the
-- shell records its own PID ($$) and then execs the engine, so the recorded
-- PID is the engine's. Cancel and timeout kill exactly that process.
local ENGINE_EXEC_SCRIPT = 'echo $$ > "$1" || exit 1; shift; case "$1" in */rollprep-engine) if [ -x "$1-native" ]; then native=$1-native; shift; exec "$native" "$@"; fi ;; esac; exec "$@"'
local SHORT_POLL_SECONDS = 0.025
local FOLLOW_IDLE_STATUS = 75 -- engine/src/follow.rs
local CANCELED = "Engine run canceled by user."

local function shellQuote(value)
    local str = tostring(value or "")
    return "'" .. str:gsub("'", "'\\''") .. "'"
end

local function readFile(path)
    local handle, err = io.open(path, "r")
    if not handle then
        return nil, err
    end
    local content = handle:read("*a")
    handle:close()
    return content
end

local function clamp(value, minValue, maxValue)
    if value < minValue then
        return minValue
    end
    if value > maxValue then
        return maxValue
    end
    return value
end

local function setProgressPortion(progress, completed, total, progressBase, progressSpan)
    if not progress then
        return
    end

    local safeTotal = tonumber(total) or 1
    if safeTotal <= 0 then
        safeTotal = 1
    end

    local safeCompleted = tonumber(completed) or 0
    local base = tonumber(progressBase) or 0
    local span = tonumber(progressSpan) or 100
    local portion = base + (span * clamp(safeCompleted / safeTotal, 0, 1))
    progress:setPortionComplete(clamp(portion, 0, 100), 100)
    return portion
end

local function updateProgressFromFile(progressPath, progress, progressBase, progressSpan, lastProgressRaw, lastProgressCaption)
    if not progressPath or not progress then
        return lastProgressRaw, lastProgressCaption
    end

    local raw = readFile(progressPath)
    if not raw or raw == "" or raw == lastProgressRaw then
        return lastProgressRaw, lastProgressCaption
    end

    local ok, decoded = pcall(function()
        return Json.decode(raw)
    end)
    if not ok or type(decoded) ~= "table" then
        return lastProgressRaw, lastProgressCaption
    end

    local completed = tonumber(decoded.completed) or 0
    local total = tonumber(decoded.total) or 1
    local caption = decoded.caption and tostring(decoded.caption) or nil
    if caption then
        progress:setCaption(Copy.progress(caption, completed, total))
    end
    local portion = setProgressPortion(progress, completed, total, progressBase, progressSpan)
    Logger.write("Engine progress: " .. tostring(completed) .. "/" .. tostring(total) .. " " .. tostring(caption or ""))

    -- A fresh update near the end is a cue to check for the exit status
    -- sooner. Limit this window on long rolls, and let polling back off
    -- again if a difficult last frame takes longer.
    local remaining = total - completed
    local nearEnd = completed > 0 and remaining >= 0 and remaining <= clamp(total / 5, 2, 8)
    return raw, caption or lastProgressCaption, nearEnd, portion, total <= 2 and completed == 0
end

local function progressWasCanceled(progress)
    if not progress or not progress.isCanceled then
        return false
    end
    local ok, canceled = pcall(function()
        return progress:isCanceled()
    end)
    return ok and canceled
end

local function recordedPid(job)
    local raw = readFile(job.pidPath)
    -- Both shell writes end in a newline. A short read can otherwise
    -- turn the first digits of the engine PID into an unrelated PID.
    if raw and raw:match("done\n$") then
        return nil, true
    end
    local pid = raw and raw:match("^([1-9]%d*)\n$")
    if pid and pid ~= "1" then
        return pid
    end
end

local function alive(pid)
    return pid and LrTasks.execute("/bin/kill -0 " .. shellQuote(pid) .. " 2>/dev/null") == 0
end

local function canSignal(job, pid)
    return alive(pid) and recordedPid(job) == pid and not readFile(job.statusPath)
end

-- Only the wrapper publishes a status, after reaping the engine. A failed
-- process probe can also mean that Lightroom could not run the probe.
local function wrapperStatus(job)
    if job.cancelPath then
        if job.exitStatus == nil then return nil end
        job.finished = true
        return tostring(job.exitStatus) .. "\n"
    end
    local raw = readFile(job.statusPath)
    if raw and raw:sub(-1) == "\n" then
        job.finished = true
        return raw
    end
end

local function awaitStatus(job, polls, delay)
    for _ = 1, polls do
        local status = wrapperStatus(job)
        if status then
            return status
        end
        LrTasks.sleep(delay)
    end
    return wrapperStatus(job)
end

-- Returns true only after the wrapper's final write. The caller must retain
-- diagnostics if shutdown fails or the result is uncertain.
local function stopProcess(job)
    if not job or job.finished then
        return true
    end
    if job.cancelPath then
        if wrapperStatus(job) then return true end
        Windows.cancel(job)
        return awaitStatus(job, 40, 0.1) ~= nil
    end
    local pid
    for _ = 1, 20 do
        if wrapperStatus(job) then
            return true
        end
        local current, done = recordedPid(job)
        if done then
            return awaitStatus(job, 8, SHORT_POLL_SECONDS) ~= nil
        end
        if current and canSignal(job, current) then
            pid = current
            break
        end
        -- A cancel can arrive before the child has recorded its own PID.
        LrTasks.sleep(0.1)
    end
    if not pid then
        Logger.write("No confirmed engine PID to terminate: " .. tostring(job.pidPath))
        return wrapperStatus(job) ~= nil
    end
    Logger.write("Terminating engine process pid: " .. tostring(pid))
    LrTasks.execute("/bin/kill -TERM " .. shellQuote(pid) .. " 2>/dev/null")
    if awaitStatus(job, 20, 0.1) then
        return true
    end
    if canSignal(job, pid) then
        Logger.write("Engine process ignored TERM; sending KILL to pid: " .. tostring(pid))
        LrTasks.execute("/bin/kill -KILL " .. shellQuote(pid) .. " 2>/dev/null")
    end
    return awaitStatus(job, 20, SHORT_POLL_SECONDS) ~= nil
end

-- A failed probe must not replace the original cancellation, timeout or
-- workflow error. Keep the warning alongside it and the details in the log.
function EngineRunner.stop(job)
    local protectedCall = LrTasks.pcall or pcall
    local called, stopped = protectedCall(function() return stopProcess(job) end)
    if called and stopped then
        return true
    end
    Logger.write("Could not confirm detector shutdown: " .. tostring(stopped))
    return false, "Could not confirm the detector stopped."
end

-- Return a stable problem key separately from the private diagnostic.
-- The fourth result signals a shutdown we could not confirm.
local function stopWithError(job, message, problem)
    local stopped, warning = EngineRunner.stop(job)
    if not stopped then
        message = message .. " " .. warning
    end
    return nil, message, problem, stopped
end

-- Compact diagnostic for callers and the private log. Lightroom displays
-- the human explanation for the problem key instead of this text.
local function lastLine(text)
    local last = nil
    for line in tostring(text or ""):gmatch("[^\r\n]+") do
        if line:match("%S") then
            last = line
        end
    end
    if last and #last > 200 then
        last = last:sub(1, 197) .. "..."
    end
    return last
end

local function seeLog(message)
    local path = Logger.path()
    return message .. (path and (" See log: " .. path) or " The local log is unavailable.")
end

local function startBackground(launchCommand, libraryPreviews)
    if libraryPreviews and io and io.popen then
        -- The background group redirects both streams. Only wait for the
        -- shell's acknowledgement, never for detection on Lightroom's UI.
        local opened, pipe = pcall(io.popen, launchCommand .. " echo $?", "r")
        if opened and pipe then
            local ok, status = pcall(function() return pipe:read("*l") end)
            pcall(function() pipe:close() end)
            if ok and type(status) == "string" and status:match("^%d+$") then
                return tonumber(status)
            end
            -- A child may already own the output files. Do not start a
            -- second writer if we lost the reply from an open pipe.
            return nil
        end
    end
    return LrTasks.execute(launchCommand)
end

local function launch(enginePath, manifestPath, responsePath, logPath, count, libraryPreviews)
    if Windows then
        local ok, result = pcall(Windows.start, enginePath, manifestPath, responsePath, logPath, count)
        if ok then return result end
        return nil, seeLog(tostring(result)), "launch"
    end
    -- Separate control files so a legacy binary's exit cannot be mistaken
    -- for the status of the subsequent full-manifest run.
    local prefix = count and (responsePath .. ".follow") or responsePath
    local statusPath = prefix .. ".status"
    local pidPath = prefix .. ".pid"
    local launchCommand = table.concat({
        "(",
        "/bin/sh",
        "-c",
        shellQuote(ENGINE_EXEC_SCRIPT),
        "sh",
        shellQuote(pidPath),
        shellQuote(enginePath),
        shellQuote(manifestPath),
        count and ("--follow " .. shellQuote(count)) or "",
        ">",
        shellQuote(responsePath),
        "2>",
        shellQuote(logPath),
        ";",
        -- Invalidate the PID before publishing the exit code. The run can
        -- finish long before a cancel, and the status write can fail.
        "engine_status=$?;",
        "echo done >> " .. shellQuote(pidPath) .. ";",
        "echo",
        "$engine_status",
        ">",
        shellQuote(statusPath),
        ")",
        ">",
        "/dev/null",
        "2>&1",
        "&",
    }, " ")

    Logger.write("Running engine command: " .. launchCommand)
    local launchStatus = startBackground(launchCommand, libraryPreviews)
    Logger.write("Engine launch status: " .. tostring(launchStatus))
    local job = { statusPath = statusPath, pidPath = pidPath, startedAt = os.time() }
    if launchStatus == nil then
        return stopWithError(job, seeLog("Could not confirm engine launch."), "launch")
    elseif launchStatus ~= 0 then
        return nil, seeLog("Engine could not be launched; shell exit status " .. tostring(launchStatus) .. "."), "launch"
    end
    return job
end

local function resolveLauncher()
    local protectedCall = LrTasks.pcall or pcall
    return protectedCall(function() return EngineLocator.resolve(_PLUGIN.path) end)
end

function EngineRunner.native()
    local ok, launcher = resolveLauncher()
    if ok and Windows then return launcher end
    if ok and LrFileUtils.exists(launcher .. "-native") then
        return launcher .. "-native"
    end
    return nil
end

function EngineRunner.follow(native, manifestPath, responsePath, logPath, count)
    return launch(native, manifestPath, responsePath, logPath, count)
end

function EngineRunner.run(manifestPath, responsePath, logPath, progressPath, progress, progressBase, progressSpan, options)
    options = options or {}
    local timeoutSeconds = tonumber(options.timeoutSeconds)
    local job = options.running
    if not job then
        -- Also covers cancellation during cleanup before a retry.
        if progressWasCanceled(progress) then
            return nil, CANCELED, "canceled"
        end
        local found, launcher = resolveLauncher()
        if not found then return nil, tostring(launcher), "launch" end
        local err, problem, stopped
        job, err, problem, stopped = launch(launcher, manifestPath, responsePath, logPath,
            nil, options.libraryPreviews)
        if not job then
            return nil, err, problem, stopped
        end
        -- A progress callback can throw. The workflow must own this job
        -- before polling, including when it replaces a retired follower.
        if options.onLaunch then
            options.onLaunch(job)
        end
    end

    local lastPortion = tonumber(progressBase) or 0
    local lastProgressRaw = nil
    local lastProgressCaption = "Starting engine"
    local statusRaw = nil
    local startedAt = os.time()
    local nextProbe = 2
    -- Single scans can finish inside the old 250 ms polling interval.
    -- Back off to the normal rate on long runs to limit file reads.
    local pollDelay = SHORT_POLL_SECONDS
    -- A complete roll of Library previews can finish in well under a
    -- second. Bound the faster checks even if no progress file arrives.
    local shortPolls = options.libraryPreviews and 20 or 0
    while true do
        statusRaw = wrapperStatus(job)
        if statusRaw then
            break
        end
        local previous = lastProgressRaw
        local nearEnd, portion, shortRun
        lastProgressRaw, lastProgressCaption, nearEnd, portion, shortRun = updateProgressFromFile(
            progressPath, progress, progressBase, progressSpan, lastProgressRaw, lastProgressCaption
        )
        lastPortion = portion or lastPortion
        if shortRun then
            -- A ready preview often finishes during the first few tenths of
            -- a second. Only a new start message opens this short window.
            shortPolls = 20
        end
        if nearEnd then
            pollDelay = SHORT_POLL_SECONDS
        end
        if progressWasCanceled(progress) then
            Logger.write("Engine run canceled; last progress caption: " .. tostring(lastProgressCaption))
            return stopWithError(job, CANCELED, "canceled")
        end
        local elapsed = os.time() - startedAt
        if not job.cancelPath and elapsed >= nextProbe and previous == lastProgressRaw then
            nextProbe = elapsed + 10
            local _, done = recordedPid(job)
            if done then
                -- The wrapper invalidates the PID just before publishing
                -- status. Without its marker keep waiting on this job.
                statusRaw = awaitStatus(job, 8, SHORT_POLL_SECONDS)
                if not statusRaw then
                    return nil, seeLog("Engine exited without recording its status.")
                end
                break
            end
        end
        -- os.time rounds to seconds. The first tick can arrive immediately.
        if timeoutSeconds and timeoutSeconds > 0 and elapsed > timeoutSeconds then
            Logger.write("Engine timed out after " .. tostring(elapsed) .. " seconds; last progress caption: " .. tostring(lastProgressCaption))
            return stopWithError(job, "Engine timed out after " .. tostring(elapsed)
                .. " seconds; last progress: " .. tostring(lastProgressCaption), "timeout")
        end
        if shortPolls > 0 then
            LrTasks.sleep(0.016)
            shortPolls = shortPolls - 1
        else
            LrTasks.sleep(pollDelay)
            pollDelay = math.min(pollDelay + SHORT_POLL_SECONDS, 0.25)
        end
    end
    -- An exit and a cancel can arrive during the same sleep, including
    -- when the original follower has been replaced by a batch retry.
    if progressWasCanceled(progress) then
        return nil, CANCELED, "canceled"
    end

    local status = tonumber(statusRaw:match("^(%d+)%s*$"))
    if not status then
        return nil, seeLog("Engine exit status was invalid.")
    end
    Logger.write("Engine exit status: " .. tostring(status))
    if status ~= 0 then
        local log = readFile(logPath) or ""
        Logger.write("Engine stderr:\n" .. log)
        -- A legacy binary can reject an open manifest before reporting
        -- progress. Once progress exists, only a publisher timeout allows
        -- a retry, independent of when the shell published its status.
        if options.running and (status == FOLLOW_IDLE_STATUS or not readFile(progressPath)) then
            Logger.write("Early detection unavailable; retrying the complete manifest")
            if progressPath and LrFileUtils.exists(progressPath) then
                LrFileUtils.delete(progressPath)
            end
            -- A delayed timeout may already have advanced the bar.
            local progressEnd = (tonumber(progressBase) or 0) + (tonumber(progressSpan) or 100)
            return EngineRunner.run(manifestPath, responsePath, logPath, progressPath, progress, lastPortion, progressEnd - lastPortion, {
                timeoutSeconds = timeoutSeconds,
                expected = options.expected,
                onLaunch = options.onLaunch,
            })
        end
        local message = "Engine failed with exit status " .. tostring(status) .. "."
        local summary = lastLine(log)
        if summary then
            message = message .. " Last error: " .. summary .. "."
        end
        local problem = (status == 126 or status == 127 or status == 9009) and "launch" or "engine"
        return nil, seeLog(message), problem
    end

    updateProgressFromFile(progressPath, progress, progressBase, progressSpan, lastProgressRaw, lastProgressCaption)
    local raw, readErr = readFile(responsePath)
    if not raw or raw == "" then
        Logger.write("Engine response missing: " .. tostring(readErr))
        return nil, seeLog("Engine did not write a response.")
    end

    local ok, decoded = pcall(function()
        return Json.decode(raw)
    end)

    if not ok then
        Logger.write("Engine response JSON decode failed: " .. tostring(decoded) .. "\n" .. raw)
        return nil, seeLog("Engine response was not valid JSON.")
    end

    if options.expected then
        if type(decoded) ~= "table" or decoded.version ~= 1 or type(decoded.results) ~= "table"
            or #decoded.results ~= #options.expected then
            return nil, seeLog("Engine response did not contain every preview."), "mismatch"
        end
        for index, entry in ipairs(options.expected) do
            local result = decoded.results[index]
            if type(result) ~= "table" or result.id ~= entry.id then
                return nil, seeLog("Engine response did not match the preview order."), "mismatch"
            end
        end
    end
    Logger.write("Engine response decoded")
    -- The final SDK progress update can itself deliver a cancel.
    if progressWasCanceled(progress) then
        return nil, CANCELED, "canceled"
    end
    return decoded
end

return EngineRunner
