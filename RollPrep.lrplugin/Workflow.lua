local LrApplication = import "LrApplication"
local LrDate = import "LrDate"
local LrDialogs = import "LrDialogs"
local LrFileUtils = import "LrFileUtils"
local LrPathUtils = import "LrPathUtils"
local LrProgressScope = import "LrProgressScope"
local LrTasks = import "LrTasks"

local CatalogActions = dofile(_PLUGIN.path .. "/CatalogActions.lua")
local Copy = dofile(_PLUGIN.path .. "/Copy.lua")
local CropTransform = dofile(_PLUGIN.path .. "/CropTransform.lua")
local Diagnostics = dofile(_PLUGIN.path .. "/Diagnostics.lua")
local EngineRunner = dofile(_PLUGIN.path .. "/EngineRunner.lua")
local Logger = dofile(_PLUGIN.path .. "/Logger.lua")
local LibraryPreviews = dofile(_PLUGIN.path .. "/LibraryPreviews.lua")
local Manifest = dofile(_PLUGIN.path .. "/Manifest.lua")
local PreviewExporter = dofile(_PLUGIN.path .. "/PreviewExporter.lua")
local PreviewSize = dofile(_PLUGIN.path .. "/PreviewSize.lua")
local Windows = WIN_ENV and dofile(_PLUGIN.path .. "/Windows.lua")

local Workflow = {}

local TITLE = "RollPrep"

local function elapsedSeconds(startedAt)
    return string.format("%.3f", math.max(0, LrDate.currentTime() - startedAt))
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

local function setProgress(progress, caption, portion)
    if not progress then
        return
    end

    if caption then
        progress:setCaption(caption)
    end
    progress:setPortionComplete(clamp(portion, 0, 100), 100)
end

local function setScaledProgress(progress, completed, total, progressBase, progressSpan, caption)
    local safeTotal = tonumber(total) or 1
    if safeTotal <= 0 then
        safeTotal = 1
    end

    local safeCompleted = tonumber(completed) or 0
    local portion = (tonumber(progressBase) or 0)
        + ((tonumber(progressSpan) or 100) * clamp(safeCompleted / safeTotal, 0, 1))
    setProgress(progress, caption, portion)
end

local function positiveNumber(value, defaultValue)
    local numeric = tonumber(value)
    if not numeric or numeric < 0 then
        return defaultValue
    end
    return numeric
end

local RUN_TEMP_PREFIX = "RollPrep-"
-- Putting crops back is the last step after a failure or a cancel. Without a
-- timeout Lightroom fails a catalog write at once when another task holds the
-- catalog; with one it waits this long for its turn.
local RESTORE_WRITE_TIMEOUT_SECONDS = 15

local function uniqueTempDir()
    local root = LrPathUtils.getStandardFilePath("temp")
    local name = RUN_TEMP_PREFIX .. tostring(os.time()) .. "-" .. tostring(math.random(100000, 999999))
    local path = LrPathUtils.child(root, name)
    -- Separate Lua contexts can pick the same time and random seed. Never
    -- reuse another run's previews, PID, response or diagnostic folder.
    local suffix = 1
    while LrFileUtils.exists(path) do
        path = LrPathUtils.child(root, name .. "-" .. tostring(suffix))
        suffix = suffix + 1
    end
    -- A second owner may have claimed this name since the lookup.
    -- Do not assign runTempDir or reset crops if creation failed.
    if LrFileUtils.createDirectory(path) == false then
        error("Unable to create a new run folder: " .. path)
    end
    return path
end

-- Lightroom omits os.remove. Only rmdir fails atomically on a late export.
local function removeEmptyDirectory(path)
    if Windows then return Windows.removeEmptyDirectory(path) end
    local quoted = "'" .. path:gsub("'", "'\\''") .. "'"
    return LrTasks.execute("/bin/rmdir " .. quoted .. " 2>/dev/null") == 0
end

-- Check the complete file list before deleting anything. A rejected
-- destination and a late export in incoming do not belong to this list.
local function removeRunTempDir(path, entries, manifestWritten, deferEmpty)
    if not path then
        return false
    end
    local function trimSlash(value)
        return (tostring(value or ""):gsub("[/\\]+$", ""))
    end
    local root = trimSlash(LrPathUtils.getStandardFilePath("temp"))
    local name = LrPathUtils.leafName(path)
    if trimSlash(LrPathUtils.parent(path)) ~= root or name:sub(1, #RUN_TEMP_PREFIX) ~= RUN_TEMP_PREFIX then
        Logger.write("Refusing to remove unexpected temp dir: " .. tostring(path))
        return false
    end
    if not LrFileUtils.exists(path) then
        return true
    end

    local owned = {}
    for _, entry in ipairs(entries or {}) do
        if entry.path ~= "" then owned[entry.path] = true end
    end
    if manifestWritten then
        for _, leaf in ipairs({
            "manifest.json", "response.json", "engine.log", "progress.json",
            "progress.progress.tmp", "progress.json.tmp",
            "response.json.pid", "response.json.status",
            "response.json.follow.pid", "response.json.follow.status",
            "response.json.cancel",
        }) do
            owned[LrPathUtils.child(path, leaf)] = true
        end
    end
    local files = {}
    for file in LrFileUtils.recursiveFiles(path) do
        if not owned[file] then
            Logger.write("Refusing to delete unclaimed file: " .. tostring(file))
            return false
        end
        files[#files + 1] = file
    end

    -- Close the export destination first in case a new JPEG arrived.
    local incoming = LrPathUtils.child(path, "incoming")
    if LrFileUtils.exists(incoming) and not removeEmptyDirectory(incoming) then
        Logger.write("Could not remove empty incoming folder: " .. incoming)
        return false
    end
    for _, file in ipairs(files) do
        if LrFileUtils.exists(file) == "file" then
            LrFileUtils.delete(file)
        end
    end
    -- On clean Library jobs no export can arrive late. Finish deleting
    -- every owned file now. Only the non-recursive removal of the empty
    -- folder may outlive the command: starting a shell can take longer
    -- than the entire detection pass. Never retry by deleting a tree.
    if deferEmpty and LrTasks.startAsyncTask then
        for remaining in LrFileUtils.recursiveFiles(path) do
            Logger.write("File remains after preview cleanup: " .. tostring(remaining))
            return false
        end
        local scheduled = LrTasks.pcall(LrTasks.startAsyncTask, function()
            local ok, removed = LrTasks.pcall(removeEmptyDirectory, path)
            if ok and removed then
                Logger.write("Removed empty run temp dir: " .. path)
            else
                Logger.write("Could not remove empty run temp dir: " .. path)
            end
        end)
        if scheduled then return true end
    end
    if not removeEmptyDirectory(path) or LrFileUtils.exists(path) then
        Logger.write("Could not fully remove run temp dir: " .. path)
        return false
    end
    Logger.write("Removed run temp dir: " .. path)
    return true
end

-- A housekeeping failure must not present an already committed crop as a
-- failed operation or prevent a cancellation summary.
local function cleanup(path, entries, manifestWritten, deferEmpty)
    local ok, removed = LrTasks.pcall(removeRunTempDir, path, entries, manifestWritten, deferEmpty)
    if not ok then
        Logger.write("Preview cleanup failed: " .. tostring(removed))
    end
    return ok and removed
end

local function photoKey(photo)
    return tostring(photo.localIdentifier)
end

local function countKeys(tbl)
    local count = 0
    for _ in pairs(tbl) do
        count = count + 1
    end
    return count
end

local function keysOf(tbl)
    local keys = {}
    for key, _ in pairs(tbl) do
        keys[#keys + 1] = key
    end
    table.sort(keys)
    return keys
end

local function wasCanceled(progress)
    local ok, canceled = pcall(function() return progress:isCanceled() end)
    return ok and canceled
end

-- A cancel can arrive while Lightroom grants access. Check before the
-- first mutation, then finish the whole transaction as one undo step.
-- Restoration runs separately, after the write lock has been released.
local function writeCatalog(catalog, progress, historyLabel, action)
    if wasCanceled(progress) then
        return false
    end
    local completed
    local status = catalog:withWriteAccessDo(historyLabel, function()
        if wasCanceled(progress) then
            completed = false
            return
        end
        action()
        completed = true
    end)
    if completed == nil or status == "aborted" then
        error(historyLabel .. ": withWriteAccessDo returned " .. tostring(status))
    end
    return completed
end

-- Classifies the selection before any preview is rendered. Photos whose
-- preview would be misinterpreted (an orientation code this plugin does not
-- know, or an existing crop that Lightroom bakes into the export) are reported
-- instead of silently re-cropped. Rotated and mirrored photos are fine: the
-- crop is mapped back through the orientation. When the user opted in,
-- existing crops are captured so they can be reset for analysis and restored
-- if no new crop is applied.
local function classifyPhotos(photos, options)
    local eligible = {}
    local notChanged = {}
    local savedCrops = {}
    local orientations = {}

    for _, photo in ipairs(photos) do
        local settings = photo:getDevelopSettings() or {}
        local key = photoKey(photo)
        orientations[key] = settings.orientation

        if not CropTransform.isSupportedOrientation(settings.orientation) then
            notChanged[#notChanged + 1] = {
                photo = photo,
                reason = "Unsupported orientation " .. tostring(settings.orientation) .. ": not changed",
            }
        elseif CropTransform.hasExistingCrop(settings) then
            if options.replaceExistingCrops then
                savedCrops[key] = CropTransform.cropSettings(settings)
                eligible[#eligible + 1] = photo
            else
                notChanged[#notChanged + 1] = {
                    photo = photo,
                    existing = true,
                    reason = "Existing crop: not changed",
                }
            end
        else
            eligible[#eligible + 1] = photo
        end
    end

    return eligible, notChanged, savedCrops, orientations
end

function Workflow.run(context, photos, options)
    local catalog = LrApplication.activeCatalog()
    local photosByKey = {}
    for _, photo in ipairs(photos) do
        photosByKey[photoKey(photo)] = photo
    end

    -- Crops reset for analysis that have not yet received a new crop or been
    -- restored. Kept outside the protected call so a failure can still restore.
    local pendingRestore = {}
    local savedCrops = {}
    local protectedCall = LrTasks.pcall or pcall
    -- Set once the run's temp folder exists, so failure paths can point at it.
    local runTempDir = nil
    local stats = { selected = #photos, stage = "selection", target = options.target }
    local problem = "selection"
    local details = {}
    local function logDetails()
        if #details > 0 then
            Logger.write("Not changed: " .. table.concat(details, "\nNot changed: "))
            details = {}
        end
    end
    local function record(outcome)
        logDetails()
        stats.outcome = outcome
        -- Preference or logging failures must never block crop restoration.
        pcall(Diagnostics.save, stats, options)
    end
    local running = nil
    local function stopRunning()
        if not running then
            return true
        end
        local stopped, warning = EngineRunner.stop(running)
        if stopped then
            running = nil
        end
        return stopped, warning
    end

    -- Returns true when nothing is pending or every pending crop was restored.
    -- On failure the pending entries are kept (and logged) so a later attempt
    -- or the user, via Edit > Undo, can still recover them.
    local function restorePending(historyLabel)
        local keys = keysOf(pendingRestore)
        if #keys == 0 then
            return true
        end
        Logger.write("Restoring " .. tostring(#keys) .. " crop(s) that were reset for analysis")
        local called, status = protectedCall(function()
            return catalog:withWriteAccessDo(historyLabel, function()
                for _, key in ipairs(keys) do
                    local photo = photosByKey[key]
                    local saved = savedCrops[key]
                    if photo and saved then
                        CatalogActions.writeStep("restore crop " .. key, function()
                            CatalogActions.restoreCrop(photo, saved)
                        end)
                    end
                end
            end, { timeout = RESTORE_WRITE_TIMEOUT_SECONDS })
        end)
        if called and status == "executed" then
            pendingRestore = {}
            return true
        end
        CatalogActions.clearWriteStep()
        local reason = called and ("withWriteAccessDo returned " .. tostring(status)) or tostring(status)
        Logger.write("Restoring reset crops failed (" .. reason .. "); still pending: " .. table.concat(keys, ", "))
        return false, reason
    end

    -- Count only edits we actually tried to reset. An unconfirmed restore
    -- takes priority over every other message, including cancellation.
    local function recover()
        local count = countKeys(pendingRestore)
        if restorePending("RollPrep: Restore crops") then return count end
        return false
    end

    local function showProblem(key, stopped, keepFolder, progress)
        local restored = recover()
        local canceled = key == "canceled" and restored ~= false and stopped ~= false
        record(canceled and "canceled" or "error")
        if progress then progress:done() end
        local title, message = Copy.problem(key, restored, stopped)
        if keepFolder and runTempDir then
            Logger.write("Kept run temp dir for diagnostics: " .. runTempDir)
            message = message .. Copy.files(runTempDir, Logger.path())
        end
        LrDialogs.message(title, message, canceled and "info" or "critical")
    end
    local ok, err = protectedCall(function()
        local runStartedAt = LrDate.currentTime()
        Logger.write("AutoCrop command started")
        Logger.write("LrTasks.canYield=" .. tostring(LrTasks.canYield and LrTasks.canYield()))
        Logger.writeTable("AutoCrop options", options)

        local progress = LrProgressScope {
            title = TITLE,
            functionContext = context,
        }

        local entries
        local manifestWritten = false
        local function finishCanceled(keepDiagnostics)
            local stopped, warning = stopRunning()
            if warning then Logger.write(warning) end
            local restored = recover()
            record(stopped and restored and "canceled" or "error")
            progress:done()
            local title, message = Copy.problem("canceled", restored, stopped)
            if not stopped or keepDiagnostics or not restored
                or not cleanup(runTempDir, entries, manifestWritten) then
                Logger.write("Kept run temp dir for diagnostics: " .. runTempDir)
                message = message .. Copy.files(runTempDir, Logger.path())
            end
            LrDialogs.message(title, message, restored and stopped and "info" or "critical")
        end

        local cropped = 0
        local skipped = 0
        local failed = 0
        local kept = 0
        local errorLines = {}
        local notChangedLines = {}
        local reviewPhotos = {}

        local function issue(lines, name, key, detail)
            details[#details + 1] = name .. ": " .. tostring(detail or key)
            lines[#lines + 1] = Copy.issue(name, key)
        end

        setProgress(progress, "Checking your selection", 0)
        local eligible, notChanged, classifiedCrops, orientations = classifyPhotos(photos, options)
        savedCrops = classifiedCrops
        for _, item in ipairs(notChanged) do
            local name = CatalogActions.photoDisplayName(item.photo)
            if item.existing then
                kept = kept + 1
                details[#details + 1] = name .. ": " .. item.reason
            else
                skipped = skipped + 1
                reviewPhotos[#reviewPhotos + 1] = item.photo
                issue(notChangedLines, name, "orientation", item.reason)
            end
        end
        Logger.write(
            "Eligible photos: " .. tostring(#eligible)
                .. " not changed before analysis: " .. tostring(#notChanged)
                .. " existing crops to replace: " .. tostring(countKeys(savedCrops))
        )

        if #eligible == 0 then
            stats.cropped, stats.skipped, stats.kept, stats.failed = 0, skipped, kept, 0
            record("unchanged")
            progress:done()
            local title, body = Copy.result(stats, errorLines, notChangedLines, false, Logger.path())
            LrDialogs.message(title, body, "info")
            return
        end

        problem = "folder"
        local tempDir = uniqueTempDir()
        runTempDir = tempDir
        Logger.write("Run temp dir: " .. tempDir)
        local debugDir = nil
        if options.saveDebug then
            debugDir = LrPathUtils.child(tempDir, "debug")
            if LrFileUtils.exists(debugDir) or LrFileUtils.createDirectory(debugDir) == false then
                error("Unable to create a new debug folder: " .. debugDir)
            end
            Logger.write("Debug dir: " .. debugDir)
        end

        local resetKeys = keysOf(savedCrops)
        if #resetKeys > 0 then
            stats.stage, problem = "reset", "reset"
            setProgress(progress, "Showing the full scans", 2)
            local reset = writeCatalog(catalog, progress, "RollPrep: Show full scans", function()
                for _, key in ipairs(resetKeys) do
                    CatalogActions.writeStep("reset crop " .. key, function()
                        -- The SDK can report an error after changing the crop.
                        pendingRestore[key] = true
                        CatalogActions.clearCrop(photosByKey[key])
                    end)
                end
            end)
            if not reset then return finishCanceled() end
        end

        local manifestPath = LrPathUtils.child(tempDir, "manifest.json")
        local responsePath = LrPathUtils.child(tempDir, "response.json")
        local logPath = LrPathUtils.child(tempDir, "engine.log")
        local progressPath = LrPathUtils.child(tempDir, "progress.json")
        local minConfidence = tonumber(options.minConfidence) or 0.65
        local insideCropPercent = positiveNumber(options.insideCropPercent, 1)
        local insideCropPixels = positiveNumber(options.insideCropPixels, 30)
        local settings = {
            format = options.format,
            target = options.target,
            minConfidence = clamp(minConfidence, 0.0, 1.0),
            maxRotationDegrees = options.autoStraighten and 10.0 or 0.0,
            debugPath = debugDir,
            saveCandidates = options.saveCandidates,
            stabilizeRoll = options.stabilizeRoll,
            maskSafety = options.maskSafety,
            aspectLock = options.aspectLock,
            insetMode = options.insideCropMode,
            insetPercent = clamp(insideCropPercent, 1.0, 5.0),
            insetPixels = insideCropPixels,
            progressPath = progressPath,
        }

        -- Make the first claimed preview available immediately. Single scans
        -- and the Python development engine retain the complete-manifest path.
        local attempted = false
        local engineStartedAt
        local function previewReady(entry)
            if running then
                Manifest.append(manifestPath, entry)
            elseif not attempted and tonumber(entry.id) < #eligible then
                attempted = true
                local native = EngineRunner.native()
                if native then
                    Manifest.start(manifestPath, settings, entry)
                    manifestWritten = true
                    engineStartedAt = LrDate.currentTime()
                    running = EngineRunner.follow(native, manifestPath, responsePath, logPath, #eligible)
                end
            end
        end

        stats.stage, problem = "previews", "previews"
        setProgress(progress, "Getting previews from Lightroom", 5)
        local renderStartedAt = LrDate.currentTime()
        local previewSource = options.previewSource or "export"
        local idToPhoto, renderCanceled
        local requested, images, librarySizes, fallback = protectedCall(LibraryPreviews.request, catalog, eligible,
            orientations, options, progress)
        if not requested then
            Logger.write("Library previews unavailable, exporting: " .. tostring(images))
        elseif fallback then
            Logger.write("Library preview fallback after " .. elapsedSeconds(renderStartedAt) .. " s: " .. fallback)
        end
        if wasCanceled(progress) then return finishCanceled(debugDir) end
        if requested and images then
            previewSource = "library"
            stats.source = "library"
            entries, idToPhoto, renderCanceled = LibraryPreviews.write(eligible, images, tempDir, progress)
            images = nil
        else
            stats.source = "export"
            entries, idToPhoto, renderCanceled =
                PreviewExporter.render(catalog, eligible, tempDir, progress, 5, 20, previewSource, previewReady)
        end
        Logger.write("Rendered preview count: " .. tostring(#entries) .. " duration seconds: " .. elapsedSeconds(renderStartedAt))
        if renderCanceled then
            Logger.write("Run canceled while rendering previews")
            return finishCanceled(debugDir)
        end
        Logger.write("Preview render seconds: " .. elapsedSeconds(renderStartedAt) .. " source: " .. previewSource .. " photos: " .. tostring(#eligible))

        -- Lightroom can change rendition order. Match every rendition,
        -- including render failures, to exactly one photo sent for export.
        problem = "mismatch"
        if #entries ~= #eligible then
            error("Lightroom returned " .. tostring(#entries) .. " preview renditions for "
                .. tostring(#eligible) .. " photos.")
        end
        local expectedPhotos = {}
        for _, photo in ipairs(eligible) do
            expectedPhotos[photoKey(photo)] = true
        end
        local validEntries = {}
        local previewPaths = {}
        for _, entry in ipairs(entries) do
            local photo = idToPhoto[entry.id]
            local key = photo and photoKey(photo)
            if not expectedPhotos[key] then
                error("Lightroom returned a missing, duplicate or unexpected photo for rendition " .. entry.id .. ".")
            end
            expectedPhotos[key] = nil
            if entry.path ~= "" then
                previewPaths[tostring(entry.id)] = entry.path
                validEntries[#validEntries + 1] = {
                    id = entry.id,
                    path = entry.path,
                }
            else
                failed = failed + 1
                if photo then
                    reviewPhotos[#reviewPhotos + 1] = photo
                end
                local name = photo and CatalogActions.photoDisplayName(photo) or ("item " .. entry.id)
                issue(errorLines, name, "preview_missing", entry.renderError)
            end
        end

        if #validEntries == 0 then
            stats.cropped, stats.skipped, stats.kept, stats.failed = 0, skipped, kept, failed
            return showProblem("allPreviews", true, true, progress)
        end

        problem = "folder"
        local timeoutSeconds = clamp(60 + #validEntries * 30, 120, 3600)
        Logger.write("Manifest path: " .. manifestPath)
        Logger.write("Response path: " .. responsePath)
        Logger.write("Engine log path: " .. logPath)
        Logger.write("Progress path: " .. progressPath)
        Logger.write("Engine timeout seconds: " .. tostring(timeoutSeconds))

        if running then
            Manifest.finish(manifestPath)
        else
            Manifest.write(manifestPath, validEntries, settings)
            manifestWritten = true
        end

        stats.stage, problem = "engine", "engine"
        setProgress(progress, "Finding frame edges", 25)
        if not running then engineStartedAt = LrDate.currentTime() end
        local response, engineErr, engineProblem, stopped = EngineRunner.run(manifestPath, responsePath, logPath, progressPath, progress, 25, 60, {
            timeoutSeconds = timeoutSeconds,
            libraryPreviews = previewSource == "library",
            running = running,
            onLaunch = function(job) running = job end,
            expected = validEntries,
        })
        running = nil
        Logger.write("Engine duration seconds: " .. elapsedSeconds(engineStartedAt))
        if not response then
            Logger.write("Detection failed: " .. tostring(engineErr))
            return showProblem(engineProblem or "engine", stopped, true, progress)
        end

        stats.stage, problem = "catalog", "catalog"
        setProgress(progress, "Getting crops ready", 85)
        local keepDiagnostics = debugDir or failed > 0 or skipped > 0
        if wasCanceled(progress) then return finishCanceled(keepDiagnostics) end
        local keywords = {}
        local keywordRoot = nil
        if options.addRollPrepKeywords then
            problem = "keywords"
            setProgress(progress, "Setting up RollPrep keywords", 86)
            local prepared = writeCatalog(catalog, progress, "RollPrep: Create keyword group", function()
                CatalogActions.writeStep("Preparing RollPrep keyword root", function()
                    keywordRoot = CatalogActions.ensureRollPrepKeywordRoot(catalog)
                end)
            end)
            if not prepared then return finishCanceled(keepDiagnostics) end

            setProgress(progress, "Setting up status keywords", 88)
            prepared = writeCatalog(catalog, progress, "RollPrep: Set up status keywords", function()
                CatalogActions.writeStep("Preparing RollPrep keyword children", function()
                    keywordRoot = CatalogActions.findRootKeyword(catalog, "RollPrep") or keywordRoot
                    keywords = CatalogActions.ensureRollPrepKeywordChildren(catalog, keywordRoot)
                end)
            end)
            if not prepared or wasCanceled(progress) then return finishCanceled(keepDiagnostics) end
        end

        -- A straightened crop needs the preview dimensions. A locked square
        -- also needs the source pixel ratio to undo JPEG dimension rounding.
        -- Read these before locking the catalog, reusing cached JPEG headers.
        local previewSizes = librarySizes or {}
        local lockSquare = settings.aspectLock and settings.target == "inside_image"
            and (settings.format == "auto" or settings.format == "6x6")
        for _, result in ipairs(response.results or {}) do
            if result.status == "ok"
                and type(result.crop) == "table"
                and (lockSquare or (tonumber(result.crop.angleDegrees) or 0) ~= 0)
                and not previewSizes[tostring(result.id)]
            then
                local resultId = tostring(result.id)
                local width, height, sizeErr = PreviewSize.read(previewPaths[resultId])
                if width then
                    local size = { width = width, height = height }
                    local photo = idToPhoto[resultId]
                    if lockSquare and photo and photo.getRawMetadata then
                        local read, original = protectedCall(function()
                            return { width = photo:getRawMetadata("width"), height = photo:getRawMetadata("height") }
                        end)
                        if read then size.original = original end
                    end
                    previewSizes[resultId] = size
                else
                    Logger.write("Preview size not read for result " .. resultId .. ": " .. tostring(sizeErr))
                end
            end
        end

        problem = "catalog"
        setProgress(progress, "Saving crops in Lightroom", 90)
        local catalogWriteStartedAt = LrDate.currentTime()
        local okPhotos = {}
        local reviewCollection = nil
        -- The reset already committed. Keep all its keys recoverable until
        -- the entire apply step, including labels and collections, commits.
        local remaining = pendingRestore
        pendingRestore = savedCrops
        local applied = writeCatalog(catalog, progress, "RollPrep: Apply crops", function()
            if options.addRollPrepKeywords then
                CatalogActions.writeStep("Loading RollPrep keyword children", function()
                    keywordRoot = CatalogActions.findRootKeyword(catalog, "RollPrep") or keywordRoot
                    keywords = CatalogActions.ensureRollPrepKeywordChildren(catalog, keywordRoot)
                end)
            end

            local resultIndex = 0
            local resultCount = #(response.results or {})
            for _, result in ipairs(response.results or {}) do
                resultIndex = resultIndex + 1
                setScaledProgress(
                    progress,
                    resultIndex,
                    resultCount,
                    90,
                    9,
                    "Updating photo " .. tostring(resultIndex) .. " of " .. tostring(resultCount)
                )
                local resultId = tostring(result.id)
                local resultLabel = "result " .. resultId .. " status " .. tostring(result.status)
                local photo = idToPhoto[resultId]
                local key = photo and photoKey(photo) or nil

                if not photo then
                    failed = failed + 1
                    issue(errorLines, "Photo " .. resultId, "missing", resultLabel)
                elseif result.status == "ok" and result.crop then
                    local previewSize = previewSizes[resultId] or {}
                    local catalogCrop, transformErr = CropTransform.toCatalogCrop(
                        result.crop,
                        orientations[key],
                        previewSize.width,
                        previewSize.height,
                        lockSquare and previewSize.original
                    )
                    if catalogCrop then
                        catalogCrop, transformErr = CatalogActions.validateCrop(catalogCrop)
                    end
                    if catalogCrop then
                        CatalogActions.writeStep(resultLabel .. " apply crop", function()
                            CatalogActions.applyCrop(photo, catalogCrop)
                        end)
                        remaining[key] = nil
                        CatalogActions.markPhoto(photo, options.markOkLabel and "green" or nil, nil, resultLabel)
                        if options.addRollPrepKeywords then
                            CatalogActions.syncStatusKeyword(photo, keywords, "ok", resultLabel)
                        end
                        okPhotos[#okPhotos + 1] = photo
                        cropped = cropped + 1
                    else
                        CatalogActions.markPhoto(photo, options.markReviewLabel and "yellow" or nil, nil, resultLabel)
                        if options.addRollPrepKeywords then
                            CatalogActions.syncStatusKeyword(photo, keywords, "review", resultLabel)
                        end
                        reviewPhotos[#reviewPhotos + 1] = photo
                        local key = tostring(transformErr):match("^Preview size") and "size" or "invalid"
                        issue(notChangedLines, CatalogActions.photoDisplayName(photo), key, transformErr)
                        skipped = skipped + 1
                    end
                elseif result.status == "skipped" then
                    CatalogActions.markPhoto(photo, options.markReviewLabel and "yellow" or nil, nil, resultLabel)
                    if options.addRollPrepKeywords then
                        CatalogActions.syncStatusKeyword(photo, keywords, "review", resultLabel)
                    end
                    reviewPhotos[#reviewPhotos + 1] = photo
                    issue(notChangedLines, CatalogActions.photoDisplayName(photo), result.reasonCode, result.reason)
                    skipped = skipped + 1
                else
                    CatalogActions.markPhoto(photo, options.markFailedLabel and "red" or nil, nil, resultLabel)
                    if options.addRollPrepKeywords then
                        CatalogActions.syncStatusKeyword(photo, keywords, "failed", resultLabel)
                    end
                    reviewPhotos[#reviewPhotos + 1] = photo
                    failed = failed + 1
                    issue(errorLines, CatalogActions.photoDisplayName(photo), "engine_error", result.reason)
                end
            end

            -- Photos whose crop was reset for analysis but received no new crop
            -- get their previous crop back inside the same undo step.
            for _, key in ipairs(keysOf(remaining)) do
                local photo = photosByKey[key]
                local saved = savedCrops[key]
                if photo and saved then
                    CatalogActions.writeStep("restore crop " .. key, function()
                        CatalogActions.restoreCrop(photo, saved)
                    end)
                end
            end
            -- Review collection lifecycle: photos cropped in this run leave it,
            -- photos that need attention join it.
            problem = "collection"
            reviewCollection = CatalogActions.findReviewCollection(catalog)
            if reviewCollection and #okPhotos > 0 then
                CatalogActions.writeStep("Remove cropped photos from review collection", function()
                    reviewCollection:removePhotos(okPhotos)
                end)
            end
            if options.createReviewCollection and #reviewPhotos > 0 then
                CatalogActions.writeStep("Update review collection", function()
                    if not reviewCollection then
                        reviewCollection = catalog:createCollection(CatalogActions.REVIEW_COLLECTION_NAME, nil, true)
                    end
                    reviewCollection:addPhotos(reviewPhotos)
                end)
            end
        end)
        if not applied then return finishCanceled(keepDiagnostics) end
        pendingRestore = {}
        problem = "catalog"
        Logger.write("Catalog write duration seconds: " .. elapsedSeconds(catalogWriteStartedAt))

        setProgress(progress, "Finished cropping", 100)
        progress:done()

        -- Clean runs leave nothing behind. Retained folders are documented
        -- in the local log, with the direct path for requested crop outlines.
        local clean = failed == 0 and skipped == 0 and not debugDir
        local files = ""
        if not clean or not cleanup(tempDir, entries, manifestWritten, previewSource == "library") then
            Logger.write("Kept run temp dir for diagnostics: " .. tempDir)
            if failed > 0 or clean or debugDir then
                files = Copy.files(tempDir, Logger.path(), debugDir)
            end
        end

        -- Finish timing before either modal waits for the photographer.
        local duration = elapsedSeconds(runStartedAt)
        stats.seconds = tonumber(duration)
        stats.cropped, stats.skipped, stats.kept, stats.failed = cropped, skipped, kept, failed
        record("completed")
        Logger.write(
            "AutoCrop command finished: cropped=" .. tostring(cropped)
                .. " skipped=" .. tostring(skipped) .. " kept=" .. tostring(kept)
                .. " failed=" .. tostring(failed) .. " total seconds=" .. duration
        )
        local offerReview = options.createReviewCollection and reviewCollection and #reviewPhotos > 0
        local title, message = Copy.result(stats, errorLines, notChangedLines, offerReview, Logger.path())
        if offerReview then
            local choice = LrDialogs.confirm(title, message .. files, "Open review collection", "Done")
            if choice == "ok" then
                problem = "openReview"
                catalog:setActiveSources({ reviewCollection })
            end
        else
            LrDialogs.message(title, message .. files, "info")
        end
    end)

    if not ok then
        local stopped, warning = stopRunning()
        local message = tostring(err)
        if not stopped then
            message = message .. "\n\n" .. warning
        end
        if problem == "previews" and message:find("Unable to create a new preview folder", 1, true) then
            problem = "folder"
        end
        local currentWriteStep = CatalogActions.currentWriteStep()
        if currentWriteStep then
            message = "Write step failed: " .. currentWriteStep .. ": " .. message
            if currentWriteStep:find("set label", 1, true) then problem = "labels" end
            if currentWriteStep:find("keyword", 1, true) then problem = "keywords" end
            CatalogActions.clearWriteStep()
        end
        Logger.write("AutoCrop command failed:\n" .. message)

        if problem == "openReview" then
            -- A failed navigation must not turn a completed crop into a failed run.
            local title, body = Copy.problem(problem, 0, true)
            LrDialogs.message(title, body, "info")
        else
            showProblem(problem, stopped, true)
        end
    end
end

return Workflow
