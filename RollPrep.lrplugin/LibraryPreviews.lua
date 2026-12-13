local LrFileUtils = import "LrFileUtils"
local LrPathUtils = import "LrPathUtils"
local LrTasks = import "LrTasks"

local PreviewSize = dofile(_PLUGIN.path .. "/PreviewSize.lua")
local LibraryPreviews = {}

-- Use the cache only for an entire roll of untouched, unrotated camera
-- originals. A reset crop can still be baked into an old Library preview.
local keys = {"editCount", "isCropped", "isVirtualCopy", "fileFormat", "width", "height", "path"}

local function rejection(row, orientation)
    if not row then return "metadata" end
    if row.editCount ~= 0 then return "editCount" end
    if row.isCropped ~= false then return "isCropped" end
    if row.isVirtualCopy ~= false then return "isVirtualCopy" end
    if orientation ~= "AB" then return "orientation" end
    if row.fileFormat ~= "RAW" and row.fileFormat ~= "JPG" then return "fileFormat" end
    if not row.width or not row.height or row.width <= row.height or row.height <= 0 then
        return "dimensions"
    end
    if not row.path or LrFileUtils.exists(row.path) ~= "file" then return "path" end
end

-- Request just below Lightroom's 756 px tier. Asking for 800 px can
-- cause the same roll to be decoded at 1512 px after previews are built.
local REQUEST_SIZE = 740

local function dimensions(data, row)
    if type(data) ~= "string" or data:sub(-2) ~= "\255\217" then return nil end
    local w, h = PreviewSize.fromBytes(data)
    if w and w >= REQUEST_SIZE and w <= 2400 and math.abs(h - w * row.height / row.width) <= 1 then
        return { width = w, height = h, original = { width = row.width, height = row.height } }
    end
end

function LibraryPreviews.request(catalog, photos, orientations, options, progress)
    if not options.fastPreviews or options.replaceExistingCrops or options.saveDebug
        or options.target ~= "inside_image" or options.insideCropMode ~= "auto"
        or #photos > 64 or not catalog.batchGetRawMetadata or progress:isCanceled() then
        return nil
    end
    local rows = catalog:batchGetRawMetadata(photos, keys)
    for i, photo in ipairs(photos) do
        local reason = rejection(rows[photo], orientations[tostring(photo.localIdentifier)])
        if reason then return nil, nil, "photo " .. i .. " ineligible (" .. reason .. ")" end
    end

    -- Requests can complete synchronously, out of order or after timeout.
    -- Keep every handle alive. Callbacks never touch the filesystem or
    -- publish a partial batch to the engine.
    local handles, images = {}, {}
    local pending, bytes, failed = #photos, 0, false
    for i, photo in ipairs(photos) do
        if failed or progress:isCanceled() then return nil, nil, failed end
        local index = i
        handles[i] = photo:requestJpegThumbnail(REQUEST_SIZE, REQUEST_SIZE, function(data)
            if images[index] or failed then return end
            if type(data) ~= "string" or bytes + #data > 32 * 1024 * 1024 then
                failed = type(data) == "string" and "preview memory limit" or "missing preview " .. index
                return
            end
            bytes = bytes + #data
            images[index] = data
            pending = pending - 1
        end)
    end
    -- After Undo, Lightroom can rebuild the last few previews in waves.
    -- Once a majority is ready, allow longer gaps on a large roll. Stop
    -- early on a stalled cache, and keep a hard limit even with progress.
    local deadline = math.min(240, math.max(90, 60 + 4 * #photos))
    local idleLimit = math.min(80, math.max(20, 2 * #photos))
    local lastPending, lastChange = pending, 0
    for tick = 0, deadline do
        if failed or progress:isCanceled() then return nil, nil, failed end
        if pending == 0 then
            local sizes = {}
            for i, photo in ipairs(photos) do
                local size = dimensions(images[i], rows[photo])
                if not size then return nil, nil, "invalid JPEG or unexpected dimensions at " .. i end
                sizes[tostring(i)] = size
            end
            return images, sizes
        end
        if pending < lastPending then
            lastPending, lastChange = pending, tick
        end
        if tick >= 60 and (pending * 2 >= #photos or tick - lastChange >= idleLimit) then break end
        if tick < deadline then LrTasks.sleep(0.01) end
    end
    failed = "timeout (" .. pending .. " pending)"
    return nil, nil, failed
end

function LibraryPreviews.write(photos, images, tempDir, progress)
    local entries, owners = {}, {}
    for i, photo in ipairs(photos) do
        if progress:isCanceled() then return entries, owners, true end
        local id = tostring(i)
        local path = LrPathUtils.child(tempDir, "preview-" .. id .. ".jpg")
        if LrFileUtils.exists(path) then error("Preview path already in use: " .. path) end
        local handle = assert(io.open(path, "wb"))
        local written, writeError = handle:write(images[i])
        local closed, closeError = handle:close()
        if not written or not closed then error(writeError or closeError or "Preview write failed") end
        entries[i] = { id = id, path = path }
        owners[id] = photo
    end
    return entries, owners, progress:isCanceled()
end

return LibraryPreviews
