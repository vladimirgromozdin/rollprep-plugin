-- Run the real Lua workflow with in-memory catalog objects and temporary
-- preview copies. See scripts/test_preview_pipeline.py for the host protocol.
local plugin, work = arg[1], arg[2]
local remove = os.remove
local openPipe = io.popen
_PLUGIN = { path = plugin }
local Json = dofile(plugin .. "/Json.lua")
local function read(path)
    local f = io.open(path, "rb")
    if not f then return nil end
    local data = f:read("*a")
    f:close()
    return data
end
local function write(path, data)
    local f = assert(io.open(path, "wb"))
    assert(f:write(data))
    assert(f:close())
end
local function quote(path) return "'" .. path:gsub("'", "'\\''") .. "'" end
local function execute(cmd)
    local ok, _, status = os.execute(cmd)
    if type(ok) == "number" then return ok end
    return ok and 0 or status or 1
end
local config = Json.decode(assert(read(work .. "/config.json")))
WIN_ENV = config.windows
local function directoryRequest(kind, path)
    io.write("DIR ", Json.encode({ kind, path }), "\n")
    io.flush()
    return Json.decode(assert(io.read("*l")))
end
local function list(path, kind)
    if config.hostDirectories then
        local entries = directoryRequest(kind, path)
        local index = 0
        return function()
            index = index + 1
            return entries[index]
        end
    end
    local command = "find " .. quote(path) .. " -mindepth 1 -type " .. kind
    local f = assert(openPipe(command))
    return function()
        local line = f:read("*l")
        if not line then f:close() end
        return line
    end
end
local mode = config.mode
local missingStatus = mode == "missing" or mode == "racing" or mode == "reused"
local simulatedStop = mode == "stopThrow" or mode == "stopNoPid" or mode == "stopNoStatus"
    or mode == "stopAfterKill" or mode == "stopAfterTerm"
local stopPrefix
local simulatedProbe = mode == "probeFailure" or mode == "delayedStatus"
local delayedStatus, delayedPath, onWake, remainingWakes
local function mark(name)
    if config.clock then
        io.write("mark ", name, "\n")
        io.flush()
    end
end
local function sleep(seconds)
    if seconds <= 0 then return end
    if onWake then
        if remainingWakes and remainingWakes > 1 then
            remainingWakes = remainingWakes - 1
            return
        end
        local publish = onWake
        onWake = nil
        publish()
        return
    end
    if simulatedStop then return end
    if mode == "racing" and delayedPath then
        write(delayedPath, delayedStatus)
        delayedPath = nil
    end
    if config.clock then
        io.write("sleep ", tostring(seconds), "\n")
        io.flush()
        assert(io.read("*l"))
    else
        execute("sleep " .. tostring(seconds))
    end
end
local function exists(path)
    local f = io.open(path, "rb")
    if f then f:close() return "file" end
    return false
end

local state = { launches = {}, signals = {}, portions = {}, writes = {}, renders = 0, canceled = false }
local input = config.input or config.manifest and Json.decode(assert(read(config.manifest))) or {}
local settings = input.settings or {}
local count = input.photos and #input.photos or config.count or 4
local photos = {}
local thumbnails = {}
for i = 1, count do
    local photo = { localIdentifier = i, values = { orientation = "AB" } }
    if config.replace or config.protected == i then
        photo.values.CropLeft, photo.values.CropTop = 0.2, 0.2
        photo.values.CropRight, photo.values.CropBottom = 0.8, 0.8
        photo.values.CropAngle = 0
    end
    function photo:getDevelopSettings() return self.values end
    function photo:applyDevelopSettings(values)
        for k, v in pairs(values) do self.values[k] = v end
        state.writes[#state.writes + 1] = { id = self.localIdentifier, left = values.CropLeft }
    end
    function photo:getFormattedMetadata() return "scan-" .. self.localIdentifier .. ".dng" end
    if config.library then
        function photo:requestJpegThumbnail(w, h, done)
            thumbnails[i] = done
            onWake = function()
                if config.library == "cancel" then state.canceled = true return end
                -- Resolve in reverse order after the first yield.
                for j = count, 1, -1 do
                    local data = "\255\216\255\192\0\17\8\1\248\2\244\3\1\34\0\2\17\1\3\17\1"
                        .. tostring(j) .. "\255\217"
                    if j == 2 and config.library == "invalid" then data = "broken" end
                    if config.library == "photo" then data = assert(read(input.photos[j].path)) end
                    thumbnails[j](data)
                end
            end
            return {}
        end
    end
    photos[i] = photo
end

local catalog = { getChildCollections = function() return {} end }
function catalog:batchGetRawMetadata()
    local rows = {}
    for _, photo in ipairs(photos) do
        rows[photo] = { path = plugin .. "/Info.lua", fileFormat = "RAW", width = 6000,
            height = 4000, isCropped = false, isVirtualCopy = false, editCount = 0 }
        if config.library == "photo" then
            -- The generated JPEG is 900 x 620.
            rows[photo].width, rows[photo].height = 4500, 3100
        end
    end
    return rows
end
function catalog:withWriteAccessDo(label, fn)
    local applying = label == "RollPrep: Apply crops"
    if applying then mark("catalog_start") end
    fn()
    if applying then mark("catalog_end") end
    return "executed"
end
local progress = {}
function progress:setCaption(caption)
    if (mode == "pollThrow" or config.pollError) and caption == "Checking a preview" then
        error("progress scope unavailable")
    end
    if caption == "Getting crops ready" then mark("engine_end") end
    if mode == "engineCancel" and caption == "Finding frame edges" then state.canceled = true end
    if config.cancelOnSuccess == caption or
        (config.cancelOnSuccess == "progress" and caption == "Finished checking frames") then
        state.canceled = true
    end
    if (missingStatus or simulatedProbe or mode == "timeout" or config.forceTimeout)
        and caption == "Finding frame edges" then
        local now = os.time()
        os.time = function()
            now = now + (simulatedProbe and 3 or missingStatus and 60 or 3601)
            return now
        end
    end
end
function progress:setPortionComplete(value)
    state.portions[#state.portions + 1] = value
    if mode == "lateTimeout" and value > 25 then write(work .. "/progressSeen", "") end
end
function progress:isCanceled() return state.canceled end
function progress:done() end

local function exportSession(params)
    mark("render_start")
    local directory = params.exportSettings.LR_export_destinationPathPrefix
    state.temp = directory:match("^(.*)[/\\]incoming$")
    local returned = config.renditionIds and #config.renditionIds or count
    return { renditions = function(_, opts)
        assert(opts.stopIfCanceled and opts.progressScope == progress)
        return function()
            if state.canceled or state.renders == returned then mark("render_end") return nil end
            state.renders = state.renders + 1
            local index = state.renders
            local photo = params.photosToExport[config.reverse and count + 1 - index or index]
            if config.renditionIds then
                -- A different SDK object can represent the same catalog photo.
                local id = config.renditionIds[index]
                photo = id and setmetatable({ localIdentifier = id }, { __index = photos[id] or photos[1] }) or nil
            end
            return index, { photo = photo, waitForRender = function()
                if config.waitAt == index then
                    assert(#state.launches == 1, "engine did not start during rendering")
                    for _ = 1, 200 do
                        if exists(work .. "/received") then break end
                        sleep(0.01)
                    end
                    assert(exists(work .. "/received"), "engine did not receive the first preview")
                    if missingStatus or mode == "finishedCancel" or mode == "earlyTimeout" or mode == "earlyFailure" then
                        local status = state.temp .. "/response.json.follow.status"
                        for _ = 1, 200 do
                            if (read(status) or ""):match("%d") then break end
                            sleep(0.01)
                        end
                        delayedStatus = assert(read(status))
                        if missingStatus then assert(remove(status)) end
                        if mode == "racing" then delayedPath = status end
                    end
                end
                if mode == "throw" and index == 2 then error("synthetic renderer failure") end
                if config.cancelAt == index then state.canceled = true end
                if config.errorAt == index or mode == "allFail" then return false, "render failed" end
                if config.waitForRender then
                    io.write("RENDER ", tostring(index), "\n")
                    io.flush()
                    assert(io.read("*l") == "READY " .. index, "render handshake failed")
                end
                local delay = config.delay or 0
                sleep(type(delay) == "table" and delay[index] or delay)
                local source = input.photos and input.photos[index].path
                local ext = source and source:match("%.([%w]+)$") or "jpg"
                -- Simulate source name collisions, including with claimed names.
                local path = directory .. (WIN_ENV and "\\" or "/") .. "preview-1." .. ext
                if index == 2 and config.previewPath == "outsideOnly" then
                    return true, work .. "/outside.jpg"
                end
                write(path, source and assert(read(source)) or tostring(photo and photo.localIdentifier))
                if index == 2 and config.extraFile then
                    if config.extraFile == "other/notes.txt" then
                        assert(execute("mkdir " .. quote(state.temp .. "/other")) == 0)
                    end
                    write(state.temp .. "/" .. config.extraFile, "unexpected")
                end
                if index == 2 and config.previewPath then
                    local choice = config.previewPath
                    local target = state.temp .. "/preview-2.jpg"
                    if choice == "outside" then return true, work .. "/outside.jpg" end
                    if choice == "traversal" then return true, directory .. "/../../../outside.jpg" end
                    if choice == "earlier" then return true, state.temp .. "/preview-1.jpg" end
                    if choice == "nul" then return true, path .. "\0.jpg" end
                    if choice == "occupied" or choice == "self" then
                        write(target, "unexpected")
                        if choice == "self" then return true, target end
                    end
                    if choice == "alias" then
                        if path:match("^/var/") then return true, "/private" .. path end
                        return true, (path:gsub("^/private/var/", "/var/"))
                    end
                end
                return true, path
            end }
        end
    end }
end

local prefs = {}
local fakes = {
    LrPrefs = { prefsForPlugin = function() return prefs end },
    LrApplication = { activeCatalog = function() return catalog end },
    LrDate = { currentTime = os.time },
    LrDialogs = { message = function(title, message, kind)
        mark("finish")
        state.message, state.kind = title .. "\n" .. message, kind
    end },
    LrExportSession = exportSession,
    LrProgressScope = function() return progress end,
    LrPathUtils = {
        child = function(a, b) return a .. "/" .. b end,
        extension = function(path) return path:match("%.([%w]+)$") end,
        leafName = function(path) return path:match("([^/]+)$") end,
        parent = function(path) return path:match("^(.*)/[^/]+$") end,
        getStandardFilePath = function(key) return work .. "/" .. key end,
    },
    LrFileUtils = {
        exists = exists,
        createDirectory = function(path)
            if config.library and path:match("/RollPrep%-[^/]+$") then state.temp = path end
            local target = config.directoryFailure
            if not target and config.hostDirectories then return directoryRequest("mkdir", path) end
            if not target then return execute("mkdir -p " .. quote(path)) == 0 end
            local kind = path:match("([^/]+)$")
            if kind:match("^RollPrep%-") then
                state.temp, kind = path, "run"
            end
            if kind == target and config.missing then return false, "creation failed" end
            assert(execute("mkdir -p " .. quote(path)) == 0)
            -- Another owner can win after exists() or before we even
            -- try creating a subfolder. Simulate both outcomes.
            if (kind == target and not config.preexisting)
                or (kind == "run" and config.preexisting) then
                local folder = config.preexisting and (path .. "/" .. target) or path
                if config.preexisting then assert(execute("mkdir " .. quote(folder)) == 0) end
                local marker = { run = "manifest.json", incoming = "preview-1.jpg", debug = "1.svg" }
                state.foreign = folder .. "/" .. marker[target]
                write(state.foreign, "other run")
                if not config.preexisting then return false, "occupied" end
            end
            if target == "noStatus" then return nil end
            return true
        end,
        move = function(from, to)
            if config.claimFailAt == state.renders then error("claim failed") end
            return assert(os.rename(from, to))
        end,
        recursiveFiles = function(path)
            local nextFile = list(path, "f")
            return function()
                local file = nextFile()
                if not file and config.lateExport and not state.latePath then
                    -- Lightroom can finish a pending export after enumeration.
                    state.latePath = state.temp .. "/incoming/busy.jpg"
                    write(state.latePath, "unexpected")
                end
                return file
            end
        end,
        recursiveDirectoryEntries = function(path) return list(path, "d") end,
        delete = function(path)
            if state.latePath and (path == state.temp or path == state.temp .. "/incoming") then
                state.deletedLateFolder = true
            end
            if config.cancelBeforeRetry and path == state.temp .. "/progress.json" then state.canceled = true end
            -- Preserve exact response bytes on a clean benchmark run.
            if config.benchmark and path == state.temp .. "/response.json" then
                return os.rename(path, work .. "/response.json") ~= nil
            end
            return remove(path) ~= nil
        end,
    },
    LrTasks = { pcall = pcall, sleep = sleep, execute = function(command)
        if command:match("^/bin/rmdir ") then
            if config.cleanupFailure then error("cleanup unavailable") end
            return execute(command)
        end
        if command:find("/bin/kill", 1, true) then
            if not command:find("/bin/kill -0", 1, true) then
                state.signals[#state.signals + 1] = command
            end
            -- Never send a real signal to a synthetic process ID.
            if simulatedProbe then return 1 end
            if mode == "pollThrow" then
                if command:find("/bin/kill -TERM", 1, true) then
                    write(state.temp .. "/response.json.status", "143\n")
                end
                return 0
            end
            if simulatedStop then
                if mode == "stopThrow" then error("synthetic stop failure") end
                local term = command:find("/bin/kill -TERM", 1, true)
                local kill = command:find("/bin/kill -KILL", 1, true)
                if term and config.splitStatus then write(stopPrefix .. ".status", "14") end
                if (term and mode == "stopAfterTerm") or (kill and mode == "stopAfterKill") then
                    remainingWakes = 3
                    onWake = function()
                        state.wrapperFinished = true
                        write(stopPrefix .. ".status", "143\n")
                    end
                end
                return 0
            end
            -- Simulate a completed process whose PID now belongs to
            -- another process. Never send this PID an actual signal.
            if mode == "reused" then return 0 end
            return execute(command)
        end
        mark("launch_start")
        local follows = command:find("--follow", 1, true) ~= nil
        state.launches[#state.launches + 1] = { at = state.renders, follow = follows }
        if mode == "pollThrow" then
            if follows then
                -- A legacy engine exits before the full-manifest retry.
                write(state.temp .. "/response.json.follow.status", "1\n")
            else
                write(state.temp .. "/response.json.pid", "999999999\n")
                write(state.temp .. "/progress.json", '{"caption":"Reading preview","completed":0,"total":4}')
            end
            return 0
        end
        if follows and (mode == "launchFail" or mode == "launchFailPartial") then return 1 end
        if (mode == "earlyTimeout" or mode == "lateTimeout") and not follows then
            state.staleProgress = exists(state.temp .. "/progress.json")
            write(state.temp .. "/progress.json", '{"completed":0,"total":4}')
        end
        if simulatedStop or simulatedProbe then
            stopPrefix = state.temp .. (follows and "/response.json.follow" or "/response.json")
            if follows and config.retry then
                -- The retired follower's status cannot confirm the retry stopped.
                write(stopPrefix .. ".status", "75\n")
                return 0
            end
            if config.splitPid then
                write(stopPrefix .. ".pid", "99999")
                onWake = function() write(stopPrefix .. ".pid", "999999999\n") end
            elseif mode ~= "stopNoPid" then
                local done = mode == "delayedStatus" and "done\n" or ""
                write(stopPrefix .. ".pid", "999999999\n" .. done)
            end
            if simulatedStop then
                write(state.temp .. "/response.json", '{"version":1,"results":[')
                write(state.temp .. "/progress.json", Json.encode({
                    completed = 1, total = count, caption = "Reading preview",
                }))
                return 0
            end
            if config.splitStatus then write(stopPrefix .. ".status", "0") end
            remainingWakes = 4
        end
        if simulatedProbe or (config.cancelOnSuccess and (not follows or mode ~= "legacy")) then
            -- Publish success and the cancel on the same wake without a
            -- race between the fake engine's clock and Lua's scheduler.
            onWake = function()
                local path = state.temp .. "/response.json"
                local results = {}
                for i = 1, count do
                    results[i] = { id = tostring(i), status = "ok",
                        crop = { left = 0.1, top = 0.1, right = 0.9, bottom = 0.9 } }
                end
                write(path, Json.encode({ version = 1, results = results }))
                write(state.temp .. "/progress.json", Json.encode({
                    caption = "Detection complete", completed = count, total = count,
                }))
                write(path .. (follows and ".follow.status" or ".status"), "0\n")
                state.canceled = config.cancelOnSuccess == "wake"
            end
            return 0
        end
        local status = execute(command)
        mark("launch_end")
        return status
    end },
}
-- Exercise real Windows paths, cmd /c and the extracted EXE. The harness
-- advances the queued SDK task on the first yield after export.
if WIN_ENV then
    local function child(a, b) return a .. "\\" .. b end
    fakes.LrPathUtils.child = child
    fakes.LrPathUtils.leafName = function(path) return path:match("([^\\]+)$") end
    fakes.LrPathUtils.parent = function(path) return path:match("^(.*)\\[^\\]+$") end
    fakes.LrPathUtils.getStandardFilePath = function(key) return child(work, key) end
    fakes.LrFileUtils.exists = function(path)
        if exists(path) then return "file" end
        if execute('if exist "' .. path .. '\\." (exit /b 0) else (exit /b 1)') == 0 then return "directory" end
    end
    fakes.LrFileUtils.createDirectory = function(path)
        return execute('mkdir "' .. path .. '" 2>nul') == 0
    end
    fakes.LrFileUtils.recursiveFiles = function(path)
        local pipe = assert(openPipe('dir /b /s /a-d "' .. path .. '" 2>nul'))
        return function()
            local line = pipe:read("*l")
            if not line then pipe:close() end
            return line
        end
    end
    fakes.LrTasks.startAsyncTask = function(fn)
        assert(not onWake)
        onWake = fn
    end
    fakes.LrTasks.execute = function(command)
        if command:match("^rmdir ") then return execute(command) end
        local job = {follow = command:find("--follow", 1, true) ~= nil}
        state.launches[#state.launches + 1] = job
        job.status = execute(command)
        return job.status
    end
end
function import(name) return assert(fakes[name], name) end
local actual = dofile
dofile = function(path)
    if path:match("EngineLocator%.lua$") then
        if mode == "missingLauncher" then
            return { resolve = function() error("RollPrep engine is missing; checked paths: /private/test") end }
        end
        if config.engine then return { resolve = function() return config.engine end } end
        local locator = actual(path)
        local resolve = locator.resolve
        locator.resolve = function(...)
            mark("locator_start")
            state.resolvedEngine = resolve(...)
            mark("locator_end")
            return state.resolvedEngine
        end
        return locator
    end
    return actual(path)
end

-- Lightroom Classic 15.4.1 does not expose os.remove to plugins.
os.remove = nil
-- Drive the host launch stub on the fallback path. The EngineRunner
-- suite covers a real shell pipe, including cancellation and timeouts.
if config.library then io.popen = nil end
local workflow = dofile(plugin .. "/Workflow.lua")
mark("start")
workflow.run({}, photos, {
    format = settings.format or "auto", target = settings.target or "inside_image",
    minConfidence = settings.minConfidence or 0.65, maskSafety = settings.maskSafety or "nlp_safe",
    autoStraighten = (settings.maxRotationDegrees or 0) > 0,
    insideCropMode = settings.insetMode or "auto", insideCropPercent = settings.insetPercent,
    insideCropPixels = settings.insetPixels, aspectLock = settings.aspectLock == true,
    saveDebug = config.debug == true, saveCandidates = settings.saveCandidates == true,
    stabilizeRoll = settings.stabilizeRoll ~= false, replaceExistingCrops = config.replace,
    createReviewCollection = false,
    fastPreviews = config.library ~= nil,
})
if WIN_ENV and onWake then sleep(0.01) end -- deferred empty folder removal
state.lastRun = prefs.lastRun
if config.captureLog and not config.benchmark and not config.manifest then state.log = read(work .. "/appData/RollPrep/RollPrep.log") end
state.crops = {}
for i, photo in ipairs(photos) do state.crops[i] = photo.values end
if config.benchmark then
    -- Lua 5.1 tostring rounds doubles. Preserve the exact applied coordinates
    -- after timing ends, without changing how the plugin sees its photos.
    for _, crop in ipairs(state.crops) do
        for key, value in pairs(crop) do
            if type(value) == "number" then crop[key] = string.format("%.17g", value) end
        end
    end
    for _, entry in ipairs(state.writes) do
        if entry.left then entry.left = string.format("%.17g", entry.left) end
    end
end
write(work .. "/result.json", Json.encode(state))
