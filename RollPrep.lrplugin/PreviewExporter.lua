local LrExportSession = import "LrExportSession"
local LrFileUtils = import "LrFileUtils"
local LrPathUtils = import "LrPathUtils"

local Logger = dofile(_PLUGIN.path .. "/Logger.lua")

local PreviewExporter = {}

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

-- True once the user has pressed cancel on the progress bar.
local function wasCanceled(progress)
    if not progress or not progress.isCanceled then
        return false
    end
    local ok, canceled = pcall(function()
        return progress:isCanceled()
    end)
    return (ok and canceled) and true or false
end

local function exportSettings(tempDir)
    return {
        LR_export_destinationType = "specificFolder",
        LR_export_destinationPathPrefix = tempDir,
        LR_export_useSubfolder = false,
        LR_format = "JPEG",
        LR_jpeg_quality = 0.75,
        LR_export_colorSpace = "sRGB",
        LR_size_doConstrain = true,
        LR_size_resizeType = "wh",
        LR_size_maxWidth = 1600,
        LR_size_maxHeight = 1600,
        LR_size_units = "pixels",
        LR_size_resolution = 72,
        LR_size_resolutionUnits = "inch",
        LR_outputSharpeningOn = false,
        LR_minimizeEmbeddedMetadata = true,
        LR_removeLocationMetadata = true,
        LR_includeFaceTagsAsKeywords = false,
        LR_collisionHandling = "overwrite",
    }
end

-- Lightroom names each export after the source file, so two selected scans with
-- the same file name (from different folders, or a master and its virtual copy)
-- would overwrite each other in the shared temp folder. Every rendered preview
-- is therefore moved to a unique name before the next one renders.
local function uniquePreviewPath(tempDir, index, renderedPath)
    local extension = LrPathUtils.extension(renderedPath)
    if not extension or extension == "" then
        extension = "jpg"
    end
    return LrPathUtils.child(tempDir, "preview-" .. tostring(index) .. "." .. extension)
end

-- Lightroom and macOS can spell the same temp folder with or without
-- /private. Do not resolve ".." or accept a prefix match on a sibling.
local function tempFolder(path)
    if WIN_ENV then
        return (path:gsub("\\", "/"):gsub("/$", ""):lower())
    end
    return (path:gsub("/+", "/"):gsub("/$", "")
        :gsub("^/private/var/", "/var/"):gsub("^/private/tmp/", "/tmp/"))
end

local function claimPreview(tempDir, incoming, index, renderedPath)
    -- Clean runs and cancellations delete the run folder. Never move a
    -- file into it unless this export could have created it directly.
    if WIN_ENV then renderedPath = renderedPath:gsub("\\", "/") end
    local parent, leaf = renderedPath:match("^(.+)/([^/]+)$")
    if not parent or tempFolder(parent) ~= tempFolder(incoming)
        or leaf == "." or leaf == ".." or leaf:find("%z")
        or (WIN_ENV and (leaf:find(":") or leaf:find("[ .]$"))) then
        error("Unexpected Lightroom preview path")
    end
    local source = LrPathUtils.child(incoming, leaf)
    local target = uniquePreviewPath(tempDir, index, source)
    if LrFileUtils.exists(target) then
        error("Preview path already in use: " .. target)
    end
    local moved, moveErr = LrFileUtils.move(source, target)
    local kind = LrFileUtils.exists(target)
    if moved ~= false and (kind == "file" or kind == true) then
        return target
    end
    error("Could not move rendered preview to a unique path: " .. tostring(moveErr or target))
end

-- Returns entries {id, path, renderError}, a map from entry id to the exact
-- LrPhoto the rendition belonged to, and whether the user cancelled. Identity
-- comes from rendition.photo, not from the position in the input list.
--
-- Cancel: Lightroom ends the renditions loop early when the progress scope is
-- canceled, but only for a scope handed to renditions() together with
-- `stopIfCanceled`; without the scope the flag is ignored. `skipRender()` is
-- no way to stop: it is only allowed before rendering starts. The scope is
-- read once more after the loop, which also catches a cancel during the last
-- preview.
--
-- This module always uses a fresh LrExportSession, including after resetting
-- an existing crop. The old "thumbnail" mode was removed in 0.4.0 because it
-- could see the previous crop and lose its request handle. The separate
-- LibraryPreviews path runs only for eligible untouched originals and never
-- supplies this exporter with a partial batch.
function PreviewExporter.render(catalog, photos, tempDir, progress, progressBase, progressSpan, source, onReady)
    if source ~= nil and source ~= "export" then
        Logger.write("Ignoring unsupported preview source " .. tostring(source) .. "; using export")
    end

    -- Keep Lightroom's source-based names away from claimed previews. A
    -- later scan called "preview-1" could otherwise replace the first JPEG.
    local incoming = LrPathUtils.child(tempDir, "incoming")
    -- The export session overwrites source-based names. It must never
    -- target a folder we did not create for this run.
    if LrFileUtils.exists(incoming) or LrFileUtils.createDirectory(incoming) == false then
        error("Unable to create a new preview folder: " .. incoming)
    end
    local session = LrExportSession {
        photosToExport = photos,
        exportSettings = exportSettings(incoming),
    }

    local entries = {}
    local idToPhoto = {}
    local index = 0
    -- Where the progress bar stands when the last preview is done, 0..1.
    local renderEnd = clamp(((tonumber(progressBase) or 0) + (tonumber(progressSpan) or 20)) / 100, 0, 1)

    for _, rendition in session:renditions {
        progressScope = progress,
        renderProgressPortion = renderEnd,
        stopIfCanceled = true,
    } do
        index = index + 1
        local id = tostring(index)
        progress:setCaption("Making preview " .. id .. " of " .. tostring(#photos))
        idToPhoto[id] = rendition.photo

        local success, pathOrMessage = rendition:waitForRender()
        if not success then
            entries[#entries + 1] = {
                id = id,
                path = "",
                renderError = tostring(pathOrMessage),
            }
        else
            local claimed, pathOrError = pcall(function()
                return claimPreview(tempDir, incoming, index, pathOrMessage)
            end)
            if claimed then
                entries[#entries + 1] = {
                    id = id,
                    path = pathOrError,
                }
                -- No consumer sees an incoming or still-rendering JPEG.
                if onReady and not wasCanceled(progress) then
                    onReady(entries[#entries])
                end
            else
                Logger.write("Preview claim failed for " .. id .. ": " .. tostring(pathOrError))
                entries[#entries + 1] = {
                    id = id,
                    path = "",
                    renderError = tostring(pathOrError),
                }
            end
        end
        setScaledProgress(progress, index, #photos, progressBase or 0, progressSpan or 20)
    end

    local canceled = wasCanceled(progress)
    if canceled then
        Logger.write("Preview rendering canceled after " .. tostring(index) .. " of " .. tostring(#photos))
    end
    return entries, idToPhoto, canceled
end

return PreviewExporter
