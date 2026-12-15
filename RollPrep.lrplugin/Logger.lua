local LrFileUtils = import "LrFileUtils"
local LrPathUtils = import "LrPathUtils"

local Logger = {}

local LOG_FOLDER = "RollPrep"
local LOG_NAME = "RollPrep.log"
-- Above this size the current log becomes RollPrep.log.1 (replacing any older
-- rotation) and a fresh log starts, so the log never grows without bound.
local MAX_LOG_BYTES = 1024 * 1024

-- Standard writable locations, most preferred first. On macOS "appData" is
-- Lightroom's Application Support folder; "temp" is the fallback when that is
-- unavailable or not writable.
local LOCATION_KEYS = { "appData", "temp" }

local resolvedPath = nil

local function standardPath(key)
    local ok, value = pcall(function()
        return LrPathUtils.getStandardFilePath(key)
    end)
    if ok and type(value) == "string" then
        if WIN_ENV then
            if value:match("^%a:[/\\]") or value:match("^\\\\[^\\]+\\[^\\]+") then return value end
        elseif value:sub(1, 1) == "/" then
            return value
        end
    end
    return nil
end

local function canAppend(path)
    local handle = io.open(path, "a")
    if not handle then
        return false
    end
    handle:close()
    return true
end

local function tryPath(key)
    local root = standardPath(key)
    if not root then return nil end
    local directory = LrPathUtils.child(root, LOG_FOLDER)
    local path = LrPathUtils.child(directory, LOG_NAME)
    pcall(LrFileUtils.createDirectory, directory)
    if canAppend(path) then return path end
    return nil
end

function Logger.path()
    if resolvedPath then return resolvedPath end
    for _, key in ipairs(LOCATION_KEYS) do
        local ok, path = pcall(tryPath, key)
        if ok and path then
            resolvedPath = path
            return path
        end
    end
    -- Never write a relative path. The current directory belongs to the host.
    return nil
end

function Logger.reference()
    local path = Logger.path()
    return path and ("Local log:\n" .. path) or "The local log is unavailable."
end

local function rotateIfNeeded(path)
    local handle = io.open(path, "r")
    if not handle then
        return
    end
    local size = handle:seek("end")
    handle:close()
    if not size or size <= MAX_LOG_BYTES then
        return
    end
    local rotated = path .. ".1"
    if LrFileUtils.exists(rotated) == "file" then
        LrFileUtils.delete(rotated)
    end
    if not LrFileUtils.exists(rotated) then
        LrFileUtils.move(path, rotated)
    end
end

local function append(message)
    local path = Logger.path()
    if not path then return end
    pcall(rotateIfNeeded, path)

    local handle = io.open(path, "a")
    if not handle then
        -- The chosen location stopped being writable; pick again next time.
        resolvedPath = nil
        return
    end

    handle:write(os.date(WIN_ENV and "!%Y-%m-%dT%H:%M:%SZ" or "%Y-%m-%dT%H:%M:%S%z"))
    handle:write(" ")
    handle:write(tostring(message))
    handle:write("\n")
    handle:close()
end

-- Even an exception from the host filesystem must not interrupt a catalog
-- write, recovery, or a request for help.
function Logger.write(message)
    if not pcall(append, message) then resolvedPath = nil end
end

function Logger.writeTable(label, values)
    Logger.write(label)
    if type(values) ~= "table" then
        Logger.write("  " .. tostring(values))
        return
    end

    for key, value in pairs(values) do
        Logger.write("  " .. tostring(key) .. " = " .. tostring(value))
    end
end

return Logger
