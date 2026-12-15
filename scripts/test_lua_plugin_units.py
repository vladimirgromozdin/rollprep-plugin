#!/usr/bin/env python3
"""Behavioral unit tests for small RollPrep.lrplugin modules outside Lightroom.

Runs the real Logger.lua, CatalogActions.lua and Dialog.lua under a Lua
5.1-compatible interpreter with stubbed Lightroom SDK modules:

- Logger: standard log location (appData/RollPrep/RollPrep.log), fallback to
  temp when that is not writable, size-capped rotation to RollPrep.log.1, and
  an unchanged API (path, write, writeTable).
- CatalogActions: crop validation rejects non-finite and inverted values
  instead of clamping them into the catalog.
- PreviewSize: reads the pixel size from a JPEG header and refuses anything
  it cannot read.
- Workflow: a clean run deletes its temp folder; failures, review outcomes
  and debug runs keep it and name it; invalid engine crops are never written;
  a failed crop restore keeps the pending entries and warns; mirrored photos
  are cropped; straightened crops are written in Lightroom's corner
  convention and go to review when the preview size cannot be read.
- LibraryPreviews: retain asynchronous requests, validate a whole batch of
  untouched RAWs and JPEGs and fall back to a fresh export on any mismatch.
- Dialog: ignore the legacy "thumbnail" preference, remember the new
  fast-previews checkbox and reset "Save previews with crop outlines" between runs.

Prints SKIP and exits 0 when no Lua interpreter is on PATH.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "RollPrep.lrplugin"

LUA_TESTS = r"""
local pluginPath, workDir = arg[1], arg[2]
_PLUGIN = { path = pluginPath }

local failures, passed = 0, 0
local function check(name, condition, detail)
    if condition then
        passed = passed + 1
    else
        failures = failures + 1
        io.stderr:write("FAIL: " .. name .. (detail and (" -- " .. tostring(detail)) or "") .. "\n")
    end
end
local function case(name, fn)
    local ok, err = pcall(fn)
    if not ok then
        failures = failures + 1
        io.stderr:write("ERROR: " .. name .. " -- " .. tostring(err) .. "\n")
    end
end

local function fileExists(path)
    local handle = io.open(path, "r")
    if handle then handle:close() return true end
    return false
end
local function readAll(path)
    local handle = io.open(path, "r")
    if not handle then return nil end
    local content = handle:read("*a")
    handle:close()
    return content
end
local function fileSize(path)
    local handle = io.open(path, "r")
    if not handle then return nil end
    local size = handle:seek("end")
    handle:close()
    return size
end

local standardPaths = {}
local prefsStore = {}
local modalHandler = nil

local function noop() end
local viewFactory = setmetatable({}, {
    __index = function(_, kind)
        return function(_, args)
            if kind == "control_spacing" then return 8 end
            local node = {}
            for k, v in pairs(args or {}) do node[k] = v end
            node._kind = kind
            return node
        end
    end,
})

local fakes = {
    LrFileUtils = {
        createDirectory = function(path)
            return os.execute("mkdir -p '" .. path .. "' 2>/dev/null") == 0
        end,
        exists = function(path) return fileExists(path) and "file" or false end,
        delete = os.remove,
        move = os.rename,
    },
    LrPathUtils = {
        child = function(a, b) return a .. "/" .. b end,
        getStandardFilePath = function(key)
            local value = standardPaths[key]
            if value == nil then error("unknown standard path " .. tostring(key)) end
            return value
        end,
    },
    LrTasks = { pcall = pcall, startAsyncTask = noop, sleep = noop, execute = function() return 0 end },
    LrHttp = { get = function() return nil end, openUrlInBrowser = noop },
    LrBinding = { makePropertyTable = function()
        local callbacks = {}
        return {
            addObserver = function(_, key, callback) callbacks[key] = callback end,
            change = function(self, key, value)
                self[key] = value
                if callbacks[key] then callbacks[key]() end
            end,
        }
    end },
    LrPrefs = { prefsForPlugin = function() return prefsStore end },
    LrView = {
        osFactory = function() return viewFactory end,
        bind = function(key) return { bind = key } end,
    },
    LrDialogs = {
        presentModalDialog = function(args) return modalHandler(args) end,
        message = noop,
    },
}
function import(name)
    local fake = fakes[name]
    if not fake then error("unexpected import: " .. tostring(name)) end
    return fake
end

-- Logger ---------------------------------------------------------------

case("logger uses appData/RollPrep/RollPrep.log", function()
    os.execute("rm -rf '" .. workDir .. "/appdata' '" .. workDir .. "/temp'")
    standardPaths = { appData = workDir .. "/appdata", temp = workDir .. "/temp", home = workDir }
    local Logger = dofile(pluginPath .. "/Logger.lua")
    local expected = workDir .. "/appdata/RollPrep/RollPrep.log"
    check("logger path", Logger.path() == expected, Logger.path())
    Logger.write("hello logger")
    Logger.writeTable("label", { a = 1 })
    local content = readAll(expected) or ""
    check("logger wrote line", content:find("hello logger", 1, true) ~= nil, content)
    check("logger wrote table", content:find("  a = 1", 1, true) ~= nil, content)
    check("logger timestamp has offset", content:match("^%d%d%d%d%-%d%d%-%d%dT%d%d:%d%d:%d%d[%+%-]%d%d%d%d ") ~= nil, content)
end)

case("logger falls back to temp when appData is not writable", function()
    os.execute("rm -rf '" .. workDir .. "/temp'")
    local blocker = workDir .. "/not-a-dir"
    local handle = io.open(blocker, "w")
    handle:write("x")
    handle:close()
    standardPaths = { appData = blocker, temp = workDir .. "/temp", home = workDir }
    local Logger = dofile(pluginPath .. "/Logger.lua")
    local expected = workDir .. "/temp/RollPrep/RollPrep.log"
    check("fallback logger path", Logger.path() == expected, Logger.path())
    Logger.write("fallback line")
    check("fallback logger wrote", (readAll(expected) or ""):find("fallback line", 1, true) ~= nil)
end)

case("logger survives a getStandardFilePath error", function()
    standardPaths = { temp = workDir .. "/temp" }
    local Logger = dofile(pluginPath .. "/Logger.lua")
    check("error fallback path", Logger.path() == workDir .. "/temp/RollPrep/RollPrep.log", Logger.path())
end)

case("no standard path never writes a log in the working directory", function()
    standardPaths = {}
    local Logger = dofile(pluginPath .. "/Logger.lua")
    local original, attempted = io.open, {}
    io.open = function(path) attempted[#attempted + 1] = path return nil end
    local ok = pcall(Logger.write, "unavailable")
    io.open = original
    check("unavailable logger is harmless", ok)
    check("no relative file accesses", #attempted == 0, table.concat(attempted, ", "))
    check("no unusable log link", Logger.path() == nil)
end)

case("an appData exception still permits the temporary log", function()
    standardPaths = { appData = workDir .. "/appdata", temp = workDir .. "/temp" }
    local Logger = dofile(pluginPath .. "/Logger.lua")
    local original = io.open
    io.open = function(path, ...)
        if path:find("/appdata/", 1, true) then error("denied") end
        return original(path, ...)
    end
    Logger.write("after access exception")
    io.open = original
    check("path exception recovered", Logger.path() == workDir .. "/temp/RollPrep/RollPrep.log")
    check("temp log got line", (readAll(workDir .. "/temp/RollPrep/RollPrep.log") or ""):find("after access exception", 1, true))
end)

case("logger rotates above 1 MB", function()
    os.execute("rm -rf '" .. workDir .. "/appdata'")
    standardPaths = { appData = workDir .. "/appdata", temp = workDir .. "/temp", home = workDir }
    local Logger = dofile(pluginPath .. "/Logger.lua")
    local path = Logger.path()
    os.execute("mkdir -p '" .. workDir .. "/appdata/RollPrep'")
    local big = io.open(path, "w")
    big:write(string.rep("x", 1024 * 1024 + 10))
    big:close()
    local old = io.open(path .. ".1", "w")
    old:write("stale rotation")
    old:close()
    local remove, rename = os.remove, os.rename
    os.remove, os.rename = nil, nil
    Logger.write("after rotation")
    os.remove, os.rename = remove, rename
    local rotatedSize = fileSize(path .. ".1")
    check("rotated file holds the old log", rotatedSize and rotatedSize > 1024 * 1024, rotatedSize)
    local fresh = readAll(path) or ""
    check("fresh log is small", #fresh < 1000, #fresh)
    check("fresh log has new line", fresh:find("after rotation", 1, true) ~= nil, fresh)
    Logger.write("second line")
    check("no rotation below cap", (readAll(path) or ""):find("after rotation", 1, true) ~= nil)
end)

-- CatalogActions ------------------------------------------------------

standardPaths = { appData = workDir .. "/appdata", temp = workDir .. "/temp", home = workDir }
local CatalogActions = dofile(pluginPath .. "/CatalogActions.lua")

case("review identifies a scan even if formatted metadata is unavailable", function()
    local photo = { localIdentifier = 449 }
    function photo:getFormattedMetadata(key)
        if key == "copyName" then return "Copy 2" end
        error("unavailable")
    end
    function photo:getRawMetadata(key)
        if key == "path" then return "/local/roll/scan-18.ARW" end
    end
    local name = CatalogActions.photoDisplayName(photo)
    check("identifiable scan and virtual copy", name == "scan-18.ARW (Copy 2)", name)
end)

local function fakePhoto()
    local photo = { applied = nil }
    function photo:applyDevelopSettings(settings) self.applied = settings end
    return photo
end

case("validateCrop accepts a normal crop", function()
    local crop, err = CatalogActions.validateCrop({ left = 0.1, top = 0.2, right = 0.9, bottom = 0.8, angleDegrees = 1.5 })
    check("normal crop ok", crop ~= nil, err)
    check("normal crop values", crop and crop.left == 0.1 and crop.bottom == 0.8 and crop.angleDegrees == 1.5)
end)

case("validateCrop clamps tiny float overshoot", function()
    local crop, err = CatalogActions.validateCrop({ left = -0.0001, top = 0, right = 1.0002, bottom = 1 })
    check("overshoot ok", crop ~= nil, err)
    check("overshoot clamped", crop and crop.left == 0 and crop.right == 1 and crop.angleDegrees == 0)
end)

local nan = 0 / 0
local inf = 1 / 0
local badCrops = {
    { "nan left", { left = nan, top = 0, right = 1, bottom = 1 } },
    { "inf right", { left = 0, top = 0, right = inf, bottom = 1 } },
    { "-inf top", { left = 0, top = -inf, right = 1, bottom = 1 } },
    { "nan angle", { left = 0, top = 0, right = 1, bottom = 1, angleDegrees = nan } },
    { "inf angle", { left = 0, top = 0, right = 1, bottom = 1, angleDegrees = inf } },
    { "string value", { left = "0.1", top = 0, right = 1, bottom = 1 } },
    { "missing value", { left = 0.1, top = 0, right = 1 } },
    { "left >= right", { left = 0.6, top = 0, right = 0.6, bottom = 1 } },
    { "top >= bottom", { left = 0, top = 0.9, right = 1, bottom = 0.2 } },
    { "far out of range", { left = -0.5, top = 0, right = 1, bottom = 1 } },
    { "angle beyond Lightroom range", { left = 0, top = 0, right = 1, bottom = 1, angleDegrees = 60 } },
}
for _, item in ipairs(badCrops) do
    case("validateCrop rejects " .. item[1], function()
        local crop, err = CatalogActions.validateCrop(item[2])
        check("rejects " .. item[1], crop == nil and type(err) == "string" and err ~= "", tostring(err))
    end)
end

case("applyCrop refuses invalid crops without writing", function()
    local photo = fakePhoto()
    local ok, err = CatalogActions.applyCrop(photo, { left = nan, top = 0, right = 1, bottom = 1 })
    check("applyCrop returns false", ok == false and type(err) == "string", tostring(err))
    check("applyCrop did not write", photo.applied == nil)
end)

case("applyCrop writes valid crops", function()
    local photo = fakePhoto()
    local ok = CatalogActions.applyCrop(photo, { left = 0.1, top = 0.2, right = 0.9, bottom = 0.8, angleDegrees = -2 })
    check("applyCrop returns true", ok == true)
    check("applyCrop wrote keys", photo.applied and photo.applied.CropLeft == 0.1 and photo.applied.CropAngle == -2)
end)

case("status keywords use one fresh metadata read per photo", function()
    local keywords = {
        ok = { localIdentifier = 1 },
        review = { localIdentifier = 2 },
        failed = { localIdentifier = 3 },
    }
    local reads, writes = 0, {}
    local attached = { [2] = true, [3] = true, [44] = true }
    local photo = {}
    function photo:getRawMetadata(field)
        assert(field == "keywords")
        reads = reads + 1
        local result = {}
        for id in pairs(attached) do result[#result + 1] = { localIdentifier = id } end
        return result
    end
    function photo:removeKeyword(keyword)
        writes[#writes + 1] = "-" .. keyword.localIdentifier
        attached[keyword.localIdentifier] = nil
    end
    function photo:addKeyword(keyword)
        writes[#writes + 1] = "+" .. keyword.localIdentifier
        attached[keyword.localIdentifier] = true
    end
    CatalogActions.syncStatusKeyword(photo, keywords, "ok", "test")
    check("one keyword read to change status", reads == 1, reads)
    check("only stale statuses were replaced", table.concat(writes, ",") == "-2,-3,+1" and attached[44])
    CatalogActions.syncStatusKeyword(photo, keywords, "ok", "test")
    check("one fresh read and no writes on rerun", reads == 2 and #writes == 3, reads)
    local previousReads = reads
    CatalogActions.syncStatusKeyword(photo, {}, "review", "test")
    check("no metadata access without status keywords", reads == previousReads and #writes == 3)
end)

-- PreviewSize ----------------------------------------------------------

local PreviewSize = dofile(pluginPath .. "/PreviewSize.lua")

local function writeBytes(path, bytes)
    local handle = io.open(path, "wb")
    handle:write(bytes)
    handle:close()
end
local function u16(value)
    return string.char(math.floor(value / 256), value % 256)
end
-- A header-only JPEG: start marker, optional extra segments, frame header.
local function jpegHeader(width, height, frameMarker, extra)
    return "\255\216" .. (extra or "")
        .. "\255" .. string.char(frameMarker or 192) .. u16(17) .. "\8" .. u16(height) .. u16(width)
        .. "\3\1\34\0\2\17\1\3\17\1"
end
local function sizeText(width, height, reason)
    return tostring(width) .. "x" .. tostring(height) .. " " .. tostring(reason)
end

case("preview size reads landscape JPEG headers", function()
    for _, expected in ipairs({1065, 1067}) do
        local path = workDir .. "/landscape-" .. expected .. ".jpg"
        writeBytes(path, jpegHeader(1600, expected))
        local width, height = PreviewSize.read(path)
        check("landscape height " .. expected, width == 1600 and height == expected, sizeText(width, height))
    end
end)

case("preview size skips other segments and padding", function()
    local metadata = "\255\225" .. u16(2 + 300) .. string.rep("x", 300)
    -- A segment whose payload is full of marker bytes must be skipped by length.
    local tables = "\255\196" .. u16(2 + 20) .. string.rep("\255", 20)
    local path = workDir .. "/header.jpg"
    writeBytes(path, jpegHeader(1067, 1600, 194, metadata .. tables .. "\255\255"))
    local width, height, reason = PreviewSize.read(path)
    check("portrait progressive header", width == 1067 and height == 1600, sizeText(width, height, reason))
end)

case("preview size refuses unreadable input", function()
    local function refused(name, bytes)
        local path = workDir .. "/" .. name
        if bytes then writeBytes(path, bytes) end
        local width, height, reason = PreviewSize.read(path)
        check(name .. " refused", width == nil and height == nil and type(reason) == "string", sizeText(width, height, reason))
    end
    refused("missing.jpg", nil)
    refused("empty.jpg", "")
    refused("text.jpg", "jpeg")
    refused("truncated-segment.jpg", "\255\216\255\225" .. u16(500) .. "short")
    refused("truncated-frame.jpg", "\255\216\255\192" .. u16(17) .. "\8\4")
    refused("scan-before-frame.jpg", "\255\216\255\218" .. u16(4) .. "ab")
    refused("zero-size.jpg", jpegHeader(0, 1067))
    -- A frame header too short to hold a size must not be read past its end.
    refused("short-frame.jpg", "\255\216\255\192" .. u16(2) .. "\8" .. u16(1067) .. u16(1600))
end)

case("library previews must be complete, ordered and match untouched originals", function()
    local Fast = dofile(pluginPath .. "/LibraryPreviews.lua")
    local photos, metadata, callbacks, requested = {}, {}, {}, {}
    local handles = setmetatable({}, { __mode = "v" })
    local function preview(i)
        return jpegHeader(808, 538) .. tostring(i) .. "\255\217"
    end
    for i = 1, 3 do
        local photo = { localIdentifier = i }
        function photo:requestJpegThumbnail(w, h, done)
            requested[i] = { w, h }
            callbacks[i], handles[i] = done, {}
            return handles[i]
        end
        photos[i] = photo
        metadata[photo] = { fileFormat = "RAW", isCropped = false, isVirtualCopy = false,
            editCount = 0, width = 6000, height = 4000, path = workDir .. "/" .. i .. ".ARW" }
        writeBytes(metadata[photo].path, "test")
    end
    local catalog = {batchGetRawMetadata = function() return metadata end}
    local options = { fastPreviews = true, target = "inside_image", insideCropMode = "auto" }
    local progress = {isCanceled = function() return false end}
    local orientations = { ["1"]="AB", ["2"]="AB", ["3"]="AB" }
    local function request()
        return Fast.request(catalog, photos, orientations, options, progress)
    end
    local mode, ticks = "ok", 0
    fakes.LrTasks.sleep = function()
        ticks = ticks + 1
        collectgarbage()
        if mode == "timeout" then return end
        if mode == "slow" or mode == "stalled" or mode == "late stall" then
            if ticks == (mode == "stalled" and 1 or 53) then
                callbacks[2](preview(2))
                callbacks[3](preview(3))
            elseif mode == "slow" and ticks == 69 then
                callbacks[1](preview(1))
            end
            return
        end
        for i = 3, 1, -1 do
            assert(handles[i], "Lightroom request was released before callback")
            local data = preview(i)
            if i == 2 then
                if mode == "wrong size" then data = jpegHeader(800, 800) .. "\255\217" end
                if mode == "medium" then data = jpegHeader(756, 504) .. "\255\217" end
                if mode == "camera" then data = jpegHeader(1060, 708) .. "\255\217" end
                if mode == "small" then data = jpegHeader(640, 427) .. "\255\217" end
                if mode == "bad header" then data = "not a JPEG" end
                if mode == "failed" then data = nil end
            end
            callbacks[i](data)
        end
    end
    local data = request()
    check("reverse completion order", data and data[1] == preview(1) and data[3] == preview(3))
    check("request the medium cache tier", requested[1][1] == 740 and requested[1][2] == 740)
    mode = "medium"
    local medium, sizes = request()
    check("keep actual dimensions for the transform", medium and sizes and sizes["2"].width == 756
        and sizes["2"].height == 504 and sizes["1"].width == 808 and sizes["2"].original.width == 6000)
    mode, ticks = "slow", 0
    local slow = request()
    check("finish an actively arriving batch", slow and slow[1] == preview(1) and ticks == 69)
    mode, ticks = "stalled", 0
    check("no extra wait for a stalled cache", request() == nil and ticks == 60)
    mode, ticks = "late stall", 0
    check("bounded grace period for recent progress", request() == nil and ticks > 60 and ticks <= 90)
    for _, problem in ipairs({"failed", "wrong size", "small", "bad header", "timeout"}) do
        mode, ticks = problem, 0
        local previews, dimensions, reason = request()
        check("falls back on " .. problem, previews == nil and dimensions == nil)
        check("explains fallback on " .. problem, type(reason) == "string" and #reason > 0)
        if problem == "timeout" then
            check("logs pending count", reason and reason:find("3 pending", 1, true))
        end
        check("bounded wait", ticks <= 100)
        callbacks[2](preview(2))
    end
    mode, ticks = "camera", 0
    local original = metadata[photos[2]]
    metadata[photos[2]] = { fileFormat = "JPG", isCropped = false, isVirtualCopy = false,
        editCount = 0, width = 4240, height = 2832, path = workDir .. "/camera.JPG" }
    writeBytes(metadata[photos[2]].path, "test")
    local frames, dims = request()
    check("unedited camera JPEG with RAWs", frames and dims and dims["2"].width == 1060
        and dims["2"].height == 708 and dims["2"].original.height == 2832)
    metadata[photos[2]].editCount = 1
    check("edited JPEG forces a fresh export", request() == nil)
    metadata[photos[2]] = original
    mode, ticks = "ok", 0
    for k, v in pairs({editCount = 1, isVirtualCopy = true, isCropped = true, fileFormat = "DNG", path = "missing"}) do
        local row = metadata[photos[2]]
        local old = row[k]
        row[k] = v
        local previews, _, reason = request()
        check("reject " .. k, previews == nil and reason and reason:find(k, 1, true))
        row[k] = old
    end
    orientations["2"] = "BA"
    check("reject mirrored", request() == nil)
    orientations["2"] = "AB"
    options.replaceExistingCrops = true
    check("always export after reset", request() == nil)
    options.replaceExistingCrops = false
    options.fastPreviews = false
    check("can force fresh exports", request() == nil)
    options.fastPreviews = true
    progress.isCanceled = function() return true end
    check("cancel stops waiting", request() == nil and ticks == 0)
    -- On a whole roll Lightroom may deliver the final thumbnails in
    -- another wave after rebuilding previews invalidated by Undo.
    for i = 4, 28 do
        local photo = {localIdentifier = i}
        function photo:requestJpegThumbnail(w, h, done)
            callbacks[i] = done
            return {}
        end
        photos[i], metadata[photo], orientations[tostring(i)] = photo, original, "AB"
    end
    fakes.LrTasks.sleep = function()
        ticks = ticks + 1
        if ticks == 35 then
            for i = 1, 19 do callbacks[i](preview(i)) end
        elseif ticks == 83 and mode ~= "hung" then
            for i = 20, 27 do callbacks[i](preview(i)) end
        elseif ticks == 113 then
            callbacks[28](preview(28))
        end
    end
    progress.isCanceled = function() return false end
    ticks, mode = 0, "waves"
    local roll = request()
    check("wait for a roll arriving in waves", roll and roll[28] == preview(28) and ticks == 113)
    ticks, mode = 0, "hung"
    check("limit the wait after progress stops", request() == nil and ticks <= 125)
    ticks, mode = 0, "waves"
    progress.isCanceled = function() return ticks >= 95 end
    check("cancel during the last wave", request() == nil and ticks == 95)
    fakes.LrTasks.sleep = noop
end)

-- Dialog ----------------------------------------------------------------

local function walk(node, visit)
    if type(node) ~= "table" then return end
    visit(node)
    for key, value in pairs(node) do
        if key ~= "bind_to_object" and type(value) == "table" then walk(value, visit) end
    end
end

local function runDialog(prefs, mutate, count)
    prefsStore = prefs
    local captured = nil
    modalHandler = function(args)
        captured = args
        if mutate then mutate(args.contents.bind_to_object, args.contents) end
        return "ok"
    end
    local Dialog = dofile(pluginPath .. "/Dialog.lua")
    local options = Dialog.show({}, count or 3)
    return options, captured.contents, captured.actionVerb
end

case("automatic crop without setup", function()
    local options, _, action = runDialog({})
    check("direct action for selection", action == "Crop 3 photos", action)
    local _, _, single = runDialog({}, nil, 1)
    check("direct action for one photo", single == "Crop photo", single)
    check("automatic crop", options.format == "auto" and options.target == "inside_image"
        and options.insideCropMode == "auto" and options.autoStraighten and not options.aspectLock)
    check("no diagnostic payload on normal runs", options.saveCandidates == false)
end)

case("crop help tells photographers how to start and protects existing work", function()
    local options, contents = runDialog({})
    local hints, names = {}, {}
    walk(contents, function(node)
        if type(node.title) == "string" then hints[#hints + 1] = node.title end
        if type(node.title) == "table" and node.title.bind then hints[#hints + 1] = contents.bind_to_object[node.title.bind] end
        if type(node.tooltip) == "string" then hints[#hints + 1] = node.tooltip end
        if node.items then
            for _, item in ipairs(node.items) do names[item.value] = item.title end
        end
    end)
    local text = table.concat(hints, "\n")
    check("conversion guidance", text:find("before converting", 1, true))
    check("square name is explicit", names["6x6"] and names["6x6"]:find("square", 1, true))
    check("wider border described without jargon", names.rebate and names.rebate:find("wider border", 1, true))
    check("protect existing crops", not options.replaceExistingCrops and text:find("virtual cop", 1, true))
    check("no developer labels", not text:find("Mask safety") and not text:find("NLP safe") and not text:find("nominal"))
end)

case("the dialog explains replacement and dims settings that cannot affect this crop", function()
    runDialog({}, function(props)
        check("auto inset", props.canTrim and not props.usePixels and not props.usePercent and not props.canClean)
        props:change("insideCropMode", "pixels")
        check("pixels", props.usePixels and not props.usePercent and props.canClean)
        props:change("insideCropMode", "percent")
        check("percent", props.usePercent and not props.usePixels and props.canClean)
        props:change("target", "rebate")
        check("borders", not props.canTrim and not props.canClean and not props.usePixels and not props.usePercent)
        props:change("replaceExistingCrops", true)
        check("reset warning", props.replaceHint and props.replaceHint:find("clears", 1, true))
        props:change("replaceExistingCrops", false)
        check("warning cleared", props.replaceHint and not props.replaceHint:find("clears", 1, true))
        props:change("format", "35mm")
        props:change("target", "inside_image")
        check("honor the chosen format", not props.intro:find("Try Auto", 1, true))
        props:change("target", "rebate")
        props:change("format", "6x6")
        check("borders before square lock", props.intro:find("Border widths", 1, true))
        props:change("target", "inside_image")
        check("square help", props.intro:find("Match the film shape", 1, true))
        props:change("aspectLock", true)
        check("square selected", props.intro:find("square", 1, true) and not props.intro:find("turn on", 1, true))
        props:change("updateNotice", "A test update")
        props:change("updateAvailable", true)
        check("verified notice", props.intro == "A test update")
        props:change("updateAvailable", false)
        check("instructions return", props.intro:find("square", 1, true))
    end)
end)

case("first screen is compact and offers no download without an update", function()
    local _, contents = runDialog({})
    local advanced = false
    local button
    walk(contents, function(node)
        if node.title == "Advanced options" then advanced = true end
        if node.title == "View downloads" then button = node end
    end)
    check("no space reserved for advanced controls", not advanced and not contents.bind_to_object.showAdvanced)
    check("button has its own visibility binding", button and button.visible and button.visible.bind == "updateAvailable")
end)

case("switching views keeps this selection and Cancel saves nothing", function()
    local prefs = { showAdvanced = false, format = "auto" }
    prefsStore = prefs
    local step = 0
    modalHandler = function(args)
        step = step + 1
        local props = args.contents.bind_to_object
        if step == 1 then
            check("more settings", args.otherVerb == "Advanced options")
            props.format, props.replaceExistingCrops = "6x6", true
            return "other"
        elseif step == 2 then
            check("less settings", args.otherVerb == "Fewer options" and props.showAdvanced)
            check("first choices survive", props.format == "6x6" and props.replaceExistingCrops)
            props.saveDebug = true
            return "other"
        end
        check("advanced choices survive", not props.showAdvanced and props.saveDebug)
        return "cancel"
    end
    local Dialog = dofile(pluginPath .. "/Dialog.lua")
    check("cancel after toggling", not Dialog.show({}, 12) and step == 3)
    check("cancel leaves saved preferences alone", prefs.format == "auto" and prefs.showAdvanced == false and prefs.saveDebug == nil)
end)

case("advanced controls fit in two short groups", function()
    local _, contents = runDialog({ showAdvanced = true })
    local advanced
    walk(contents, function(node)
        if node._kind == "group_box" and node.title == "Advanced options" then advanced = node end
    end)
    check("advanced controls can be remembered", advanced and contents.bind_to_object.showAdvanced)
    local crop, catalog = nil, nil
    walk(advanced, function(node)
        if node._kind == "column" then
            walk(node, function(control)
                if control.title == "Reset crop settings" then crop = node end
                if control.title == "Collect photos for review" then catalog = node end
            end)
        end
    end)
    check("crop and catalog options separated", crop and catalog and crop ~= catalog)
end)

case("restore automatic cropping without changing catalog or privacy choices", function()
    local prefs = { showAdvanced = true, format = "6x7", target = "rebate", autoStraighten = false, aspectLock = true,
        minConfidence = 0.55, insideCropMode = "percent", stabilizeRoll = false,
        markOkLabel = true, checkForUpdates = false, createReviewCollection = false }
    local options = runDialog(prefs, function(props, contents)
        props.replaceExistingCrops = true
        walk(contents, function(node)
            if node._kind == "push_button" and node.title == "Reset crop settings" then
                node.action()
            end
        end)
    end)
    check("automatic format and edges restored", options.format == "auto" and options.target == "inside_image"
        and options.insideCropMode == "auto")
    check("automatic checks restored", options.autoStraighten and not options.aspectLock
        and options.stabilizeRoll and options.minConfidence == 0.65)
    check("unrelated options untouched", options.markOkLabel and not options.createReviewCollection
        and not prefs.checkForUpdates and options.replaceExistingCrops)
    local again = runDialog(prefs)
    check("automatic settings remembered", again.format == "auto" and again.insideCropMode == "auto")
    check("replacement remains opt-in", not again.replaceExistingCrops)
end)

case("dialog no longer offers the legacy preview source menu", function()
    local options, contents = runDialog({})
    local sawThumbnail, sawPreviewSource = false, false
    walk(contents, function(node)
        if node.value == "thumbnail" then sawThumbnail = true end
        if node.title == "Preview source" then sawPreviewSource = true end
        if type(node.value) == "table" and node.value.bind == "previewSource" then sawPreviewSource = true end
    end)
    check("no thumbnail item", not sawThumbnail)
    check("no preview source control", not sawPreviewSource)
    check("default preview source", options and options.previewSource == "export", options and options.previewSource)
end)

case("remembered thumbnail preference falls back to export", function()
    local prefs = { previewSource = "thumbnail" }
    local options = runDialog(prefs)
    check("stale pref falls back", options and options.previewSource == "export", options and options.previewSource)
    check("stale pref cleared", prefs.previewSource == nil, prefs.previewSource)
end)

case("fast previews can be disabled persistently", function()
    local prefs = {}
    check("fast by default", runDialog(prefs).fastPreviews == true)
    runDialog(prefs, function(props) props.fastPreviews = false end)
    check("fresh export override", runDialog(prefs).fastPreviews == false)
end)

case("save debug overlays checkbox is wired", function()
    local options, contents = runDialog({ showAdvanced = true })
    local checkbox = nil
    walk(contents, function(node)
        if node._kind == "checkbox" and node.title == "Save previews with crop outlines" then checkbox = node end
    end)
    check("checkbox exists", checkbox ~= nil)
    check("checkbox bound to saveDebug", checkbox and type(checkbox.value) == "table" and checkbox.value.bind == "saveDebug")
    check("saveDebug defaults off", options and options.saveDebug == false, options and tostring(options.saveDebug))

    local enabled = runDialog({}, function(props) props.saveDebug = true end)
    check("saveDebug follows checkbox", enabled and enabled.saveDebug == true)
    check("debug includes full candidate data", enabled and enabled.saveCandidates == true)
end)

case("update check wiring still present", function()
    local _, contents = runDialog({ showAdvanced = true })
    local sawUpdate = false
    walk(contents, function(node)
        if node.title == "Check GitHub for updates daily" then sawUpdate = true end
    end)
    check("update checkbox kept", sawUpdate)
end)

io.write(string.format("lua plugin units: %d passed, %d failed\n", passed, failures))
if failures > 0 then os.exit(1) end
"""


LUA_WORKFLOW_TESTS = r"""
local pluginPath, workDir = arg[1], arg[2]
_PLUGIN = { path = pluginPath }

local failures, passed = 0, 0
local function check(name, condition, detail)
    if condition then
        passed = passed + 1
    else
        failures = failures + 1
        io.stderr:write("FAIL: " .. name .. (detail and (" -- " .. tostring(detail)) or "") .. "\n")
    end
end
local function case(name, fn)
    local ok, err = pcall(fn)
    if not ok then
        failures = failures + 1
        io.stderr:write("ERROR: " .. name .. " -- " .. tostring(err) .. "\n")
    end
end
local function readAll(path)
    local handle = io.open(path, "r")
    if not handle then return "" end
    local content = handle:read("*a")
    handle:close()
    return content
end
local function lines(command)
    local out = {}
    local handle = io.popen(command)
    for line in handle:lines() do out[#out + 1] = line end
    handle:close()
    return out
end
local function exists(path)
    return os.execute("test -e '" .. path .. "'") == 0
end

local tempRoot = workDir .. "/temp"
os.execute("mkdir -p '" .. tempRoot .. "'")

local dialogs = {}
local catalog = nil
local portions = {}
local runFoldersCreated = 0
local canceled = false
local cancelCaption = nil

local function iterate(list)
    local index = 0
    return function()
        index = index + 1
        return list[index]
    end
end

local fakeTime = 0
local fakes = {
    LrApplication = { activeCatalog = function() return catalog end },
    LrDate = { currentTime = function() fakeTime = fakeTime + 0.03125 return fakeTime end },
    LrDialogs = {
        message = function(title, message, kind)
            dialogs[#dialogs + 1] = { title = title, message = title .. "\n" .. message, kind = kind,
                log = readAll(workDir .. "/appdata/RollPrep/RollPrep.log") }
        end,
        confirm = function(title, message) dialogs[#dialogs + 1] = { title = title, message = title .. "\n" .. message, kind = "confirm",
                log = readAll(workDir .. "/appdata/RollPrep/RollPrep.log") } return "cancel" end,
    },
    LrFileUtils = {
        createDirectory = function(path)
            if path:find("/RollPrep-", 1, true) then runFoldersCreated = runFoldersCreated + 1 end
            return os.execute("mkdir -p '" .. path .. "'") == 0
        end,
        exists = function(path) return exists(path) and "file" or false end,
        delete = function(path) return os.remove(path) ~= nil end,
        recursiveFiles = function(path) return iterate(lines("find '" .. path .. "' -type f")) end,
        recursiveDirectoryEntries = function(path) return iterate(lines("find '" .. path .. "' -mindepth 1")) end,
    },
    LrPathUtils = {
        child = function(a, b) return a .. "/" .. b end,
        leafName = function(path) return (path:match("([^/]+)/*$")) end,
        parent = function(path) return (path:match("^(.*)/[^/]+/*$")) end,
        getStandardFilePath = function(key)
            if key == "temp" then return tempRoot .. "/" end
            if key == "appData" then return workDir .. "/appdata" end
            error("unknown standard path " .. tostring(key))
        end,
    },
    LrProgressScope = function()
        return {
            setCaption = function(_, caption)
                if caption == cancelCaption then canceled = true end
            end,
            setPortionComplete = function(_, done) portions[#portions + 1] = done end,
            done = function() end,
            isCanceled = function() return canceled end,
        }
    end,
    LrTasks = { pcall = pcall, sleep = function() end, execute = function(command)
        if command:match("^/bin/rmdir ") then return os.execute(command) end
        return 0
    end },
}
function import(name)
    local fake = fakes[name]
    if not fake then error("unexpected import: " .. tostring(name)) end
    return fake
end

local engineResponse, engineError = nil, nil
local function u16(value)
    return string.char(math.floor(value / 256), value % 256)
end
local function jpegHeader(width, height)
    return "\255\216\255\192" .. u16(17) .. "\8" .. u16(height) .. u16(width) .. "\3\1\34\0\2\17\1\3\17\1"
end
-- What the fake exporter writes as each preview. Not a JPEG unless a case sets it.
local previewBytes = "jpeg"
-- Set by a case to make the fake exporter report that the user cancelled.
local renderCanceled = false
local engineRuns = 0
local realDofile = dofile
dofile = function(path)
    if path:match("PreviewExporter%.lua$") then
        return {
            render = function(_, photos, tempDir, progress, base, span)
                local entries, idToPhoto = {}, {}
                if renderCanceled then
                    return entries, idToPhoto, true
                end
                for index, photo in ipairs(photos) do
                    local id = tostring(index)
                    local target = tempDir .. "/preview-" .. id .. ".jpg"
                    local handle = io.open(target, "wb")
                    handle:write(previewBytes)
                    handle:close()
                    entries[#entries + 1] = { id = id, path = target }
                    idToPhoto[id] = photo
                end
                progress:setPortionComplete(base + span, 100)
                return entries, idToPhoto
            end,
        }
    end
    if path:match("EngineRunner%.lua$") then
        return {
            run = function(_, _, _, _, progress, base, span)
                engineRuns = engineRuns + 1
                progress:setPortionComplete(base, 100)
                progress:setPortionComplete(base + span, 100)
                if engineResponse then return engineResponse end
                return nil, engineError
            end,
        }
    end
    return realDofile(path)
end

local Workflow = dofile(pluginPath .. "/Workflow.lua")

local function makePhoto(id, settings)
    local photo = { localIdentifier = id, settings = settings or {} }
    function photo:getDevelopSettings() return self.settings end
    function photo:applyDevelopSettings(values)
        self.writes = (self.writes or 0) + 1
        for key, value in pairs(values) do self.settings[key] = value end
    end
    function photo:getFormattedMetadata(key)
        self.metadataCalls = (self.metadataCalls or 0) + 1
        if key == "fileName" then return "scan-" .. tostring(id) .. ".dng" end
        return ""
    end
    return photo
end

-- The timeout each catalog write asked for, by its history label.
local writeTimeouts = {}
local function makeCatalog(abortLabels)
    return {
        withWriteAccessDo = function(_, label, fn, timeoutParams)
            writeTimeouts[label] = timeoutParams and timeoutParams.timeout or false
            if abortLabels and abortLabels[label] then return "aborted" end
            fn()
            return "executed"
        end,
        getChildCollections = function() return {} end,
    }
end

local function runTempDirs()
    return lines("ls -1 '" .. tempRoot .. "' | grep '^RollPrep-' || true")
end

local function reset(abortLabels)
    os.execute("rm -rf '" .. tempRoot .. "'/RollPrep-*")
    dialogs = {}
    portions = {}
    runFoldersCreated = 0
    canceled, cancelCaption = false, nil
    catalog = makeCatalog(abortLabels)
    engineResponse, engineError = nil, nil
    previewBytes = "jpeg"
    renderCanceled = false
    engineRuns = 0
end

local baseOptions = { format = "auto", target = "inside_image", minConfidence = 0.65, createReviewCollection = false }
local function options(extra)
    local result = {}
    for k, v in pairs(baseOptions) do result[k] = v end
    for k, v in pairs(extra or {}) do result[k] = v end
    return result
end

case("a stale run directory cannot supply previews or process status", function()
    reset()
    local clock, random = os.time, math.random
    local stamp = clock()
    local old = tempRoot .. "/RollPrep-" .. stamp .. "-123456"
    os.execute("mkdir -p '" .. old .. "'")
    local stale = old .. "/response.json.follow.status"
    local status = assert(io.open(stale, "w"))
    status:write("0")
    status:close()
    os.time = function() return stamp end
    math.random = function() return 123456 end
    engineResponse = { results = { { id = "1", status = "ok", crop = {
        left = 0.1, top = 0.1, right = 0.9, bottom = 0.9,
    } } } }
    local photo = makePhoto(1)
    Workflow.run({}, { photo }, options())
    os.time, math.random = clock, random
    check("new run succeeded", photo.settings.CropLeft == 0.1)
    check("old status untouched", readAll(stale) == "0")
    check("only the original folder remains", #runTempDirs() == 1)
end)

case("clean run removes its temp dir", function()
    reset()
    engineResponse = { results = { { id = "1", status = "ok", crop = { left = 0.1, top = 0.1, right = 0.9, bottom = 0.9, angleDegrees = 0 } } } }
    local photo = makePhoto(1)
    Workflow.run({}, { photo }, options())
    check("crop applied", photo.settings.CropLeft == 0.1, photo.settings.CropLeft)
    check("successful crops skip metadata reads", photo.metadataCalls == nil, photo.metadataCalls)
    for i = 2, #portions do
        check("progress never goes backwards", portions[i] >= portions[i - 1], portions[i])
    end
    check("temp dir removed", #runTempDirs() == 0, table.concat(runTempDirs(), ","))
    check("info dialog", dialogs[1] and dialogs[1].kind == "info", dialogs[1] and dialogs[1].kind)
    check("total duration excludes time reading the summary", dialogs[1].log:find("total seconds=", 1, true))
    local elapsed = dialogs[1].log:match("total seconds=(%d+%.%d%d%d)")
    check("fractional timing in the log", elapsed and tonumber(elapsed) > 0)
    check("outcome before timing", dialogs[1].title == "Cropped 1 photo")
    check("next action for conversion", dialogs[1].message:find("all four edges", 1, true))
    check("no empty counts", not dialogs[1].message:find("0 photos", 1, true))
    check("summary shows duration and source", dialogs[1].message:match("%d+%.%d%d s .-Fresh previews"))
end)

case("only empty Library folders can be cleaned after the result dialog", function()
    for _, late in ipairs({ false, true }) do
        reset()
        local task
        fakes.LrTasks.startAsyncTask = function(action) task = action end
        local photo = makePhoto(1, { orientation = "AB" })
        function photo:requestJpegThumbnail(w, h, done)
            done(jpegHeader(756, 504) .. "\255\217")
            return {}
        end
        function catalog:batchGetRawMetadata()
            return { [photo] = { path = pluginPath .. "/Info.lua", fileFormat = "RAW", width = 6000,
                height = 4000, isCropped = false, isVirtualCopy = false, editCount = 0 } }
        end
        engineResponse = { results = { { id = "1", status = "ok", crop = {
            left = 0.1, top = 0.1, right = 0.9, bottom = 0.9,
        } } } }
        Workflow.run({}, { photo }, options({ fastPreviews = true, insideCropMode = "auto" }))
        fakes.LrTasks.startAsyncTask = nil
        check("reported Library source", dialogs[1].message:find("Library previews", 1, true))
        check("folder removal scheduled", type(task) == "function")
        local name = runTempDirs()[1]
        if name and task then
            local path = tempRoot .. "/" .. name
            check("no previews or manifest pending", #lines("ls -A '" .. path .. "'") == 0)
            if late then
                local handle = assert(io.open(path .. "/unrelated.jpg", "w"))
                handle:write("late")
                handle:close()
            end
            task()
            if late then
                check("late file survives rmdir", readAll(path .. "/unrelated.jpg") == "late")
            else
                check("empty directory did not accumulate", not exists(path))
            end
        end
    end
end)

case("debug overlays keep the temp dir", function()
    reset()
    engineResponse = { results = { { id = "1", status = "ok", crop = { left = 0.1, top = 0.1, right = 0.9, bottom = 0.9 } } } }
    Workflow.run({}, { makePhoto(1) }, options({ saveDebug = true }))
    check("temp dir kept with debug", #runTempDirs() == 1)
end)

case("engine failure explains how to retry and leaves private details in the log", function()
    reset()
    engineError = "Engine failed with exit status 3. See log: /x/RollPrep.log"
    Workflow.run({}, { makePhoto(1) }, options())
    local dirs = runTempDirs()
    check("temp dir kept", #dirs == 1, #dirs)
    local message = dialogs[1] and dialogs[1].message or ""
    check("critical dialog", dialogs[1] and dialogs[1].kind == "critical")
    check("log names diagnostics folder", dirs[1] and message:find("on this Mac", 1, true) and dialogs[1].log:find(dirs[1], 1, true), message)
    check("action instead of a shell error", message:find("one photo", 1, true) and not message:find("exit status", 1, true), message)
    check("technical error in the log", dialogs[1].log:find(engineError, 1, true))
end)

case("invalid engine crop is not written", function()
    reset()
    engineResponse = { results = { { id = "1", status = "ok", crop = { left = 0 / 0, top = 0.1, right = 0.9, bottom = 0.9 } } } }
    local photo = makePhoto(1)
    Workflow.run({}, { photo }, options())
    check("no catalog write", photo.writes == nil, photo.writes)
    local message = dialogs[1] and dialogs[1].message or ""
    check("reported as not changed", message:find("crop didn’t fit", 1, true) and dialogs[1].log:find("Invalid crop", 1, true), message)
    check("review outcome keeps temp dir", #runTempDirs() == 1)
end)

case("mirrored photo is analyzed and cropped", function()
    reset()
    engineResponse = { results = { { id = "1", status = "ok", crop = { left = 0.1, top = 0.2, right = 0.7, bottom = 0.9, angleDegrees = 0 } } } }
    -- BA is what Photo > Flip Horizontal sets on an unrotated photo.
    local photo = makePhoto(1, { orientation = "BA" })
    Workflow.run({}, { photo }, options())
    check("mirrored crop written", photo.writes == 1, photo.writes)
    check("mirrored left edge", photo.settings.CropLeft == 1 - 0.7, photo.settings.CropLeft)
    check("mirrored right edge", photo.settings.CropRight == 1 - 0.1, photo.settings.CropRight)
    check("mirrored top and bottom", photo.settings.CropTop == 0.2 and photo.settings.CropBottom == 0.9)
    local message = dialogs[1] and dialogs[1].message or ""
    check("mirror not reported as unsupported", message:find("Unsupported orientation", 1, true) == nil, message)
    check("mirrored run is clean", #runTempDirs() == 0)
end)

case("straightened crop is written in Lightroom's corner convention", function()
    reset()
    previewBytes = jpegHeader(1600, 1067)
    engineResponse = { results = { { id = "1", status = "ok", crop = { left = 0.2, top = 0.1, right = 0.9, bottom = 0.8, angleDegrees = -3 } } } }
    local photo = makePhoto(1)
    Workflow.run({}, { photo }, options())
    -- The engine rectangle sits on the preview turned about its centre. The
    -- catalog wants the place of its upper-left corner on the unturned photo.
    local rad = math.rad(-3)
    local dx, dy = (0.2 - 0.5) * 1600, (0.1 - 0.5) * 1067
    local wantLeft = 0.5 + (math.cos(rad) * dx + math.sin(rad) * dy) / 1600
    local wantTop = 0.5 + (-math.sin(rad) * dx + math.cos(rad) * dy) / 1067
    check("straightened crop written", photo.writes == 1, photo.writes)
    check("angle sign follows Lightroom", math.abs((photo.settings.CropAngle or 0) - 3) < 1e-9, photo.settings.CropAngle)
    check("upper-left x converted", math.abs((photo.settings.CropLeft or 0) - wantLeft) < 1e-9, photo.settings.CropLeft)
    check("upper-left y converted", math.abs((photo.settings.CropTop or 0) - wantTop) < 1e-9, photo.settings.CropTop)
    check("corner is not the engine value", math.abs((photo.settings.CropLeft or 0.2) - 0.2) > 0.005, photo.settings.CropLeft)
end)

case("locked square uses the original pixel ratio after preview rounding", function()
    for _, dimensions in ipairs({{808, 538, 808, 538}, {1600, 1067, 800, 533}}) do
      local w, h = dimensions[3], dimensions[4]
      for _, angle in ipairs({0, 0.43}) do
        reset()
        previewBytes = jpegHeader(dimensions[1], dimensions[2])
        local crop = { left = 120/w, right = 610/w, top = 20/h, bottom = 510/h, angleDegrees = angle }
        engineResponse = { results = { { id = "1", status = "ok", crop = crop } } }
        local photo = makePhoto(1, { orientation = "AB" })
        function photo:getRawMetadata(key) return ({ width = 6000, height = 4000 })[key] end
        Workflow.run({}, { photo }, options({aspectLock = true}))
        local s = photo.settings
        local dx, dy = 6000*(s.CropRight-s.CropLeft), 4000*(s.CropBottom-s.CropTop)
        local a = math.rad(s.CropAngle or 0)
        local actualW, actualH = dx*math.cos(a)+dy*math.sin(a), dy*math.cos(a)-dx*math.sin(a)
        check("square in full resolution", math.abs(actualW-actualH) < 1e-6, tostring(actualW) .. " x " .. tostring(actualH))
        check("no border added", math.abs(actualW-math.min(6000*490/w,4000*490/h)) < 1e-6)
      end
    end
end)

case("a malformed crop does not stop the other photos", function()
    reset()
    engineResponse = { results = {
        { id = "1", status = "ok", crop = 5 },
        { id = "2", status = "ok", crop = { left = 0.8, top = 0.1, right = 0.3, bottom = 0.9, angleDegrees = 0 } },
        { id = "3", status = "ok", crop = { left = 0.1, top = 0.1, right = 0.9, bottom = 0.9, angleDegrees = 0 } },
    } }
    local first, second, third = makePhoto(1), makePhoto(2), makePhoto(3)
    Workflow.run({}, { first, second, third }, options())
    check("non-table crop not written", first.writes == nil, first.writes)
    check("inverted crop not written", second.writes == nil, second.writes)
    check("valid crop still written", third.writes == 1 and third.settings.CropLeft == 0.1, third.writes)
end)

case("straightened crop without a readable preview goes to review", function()
    reset()
    engineResponse = { results = { { id = "1", status = "ok", crop = { left = 0.2, top = 0.1, right = 0.9, bottom = 0.8, angleDegrees = 1.5 } } } }
    local photo = makePhoto(1)
    Workflow.run({}, { photo }, options())
    check("unplaceable crop not written", photo.writes == nil, photo.writes)
    local message = dialogs[1] and dialogs[1].message or ""
    check("preview size reason shown", message:find("size of the preview", 1, true) and dialogs[1].log:find("Preview size", 1, true), message)
end)

local existing = function() return { CropLeft = 0.2, CropTop = 0.2, CropRight = 0.8, CropBottom = 0.8, CropAngle = 0 } end

local function successfulCrop(id)
    return { id = tostring(id), status = "ok", crop = {
        left = 0.1, top = 0.1, right = 0.9, bottom = 0.9,
    } }
end

case("cancel before reset leaves the original crop untouched", function()
    reset()
    cancelCaption = "Showing the full scans"
    local photo = makePhoto(1, existing())
    engineResponse = { results = { successfulCrop(1) } }
    Workflow.run({}, { photo }, options({ replaceExistingCrops = true }))
    check("no reset and no detection", canceled and not photo.writes and engineRuns == 0)
    check("cancel before reset reported", dialogs[1].kind == "info" and dialogs[1].message:find("Cropping canceled", 1, true))
    check("no leftover run folder", #runTempDirs() == 0)
end)

case("cancel during keyword preparation or while waiting for write access", function()
    for _, step in ipairs({ "Create keyword group", "Set up status keywords", "Apply crops" }) do
        reset()
        local photo = makePhoto(1, existing())
        local insideWrite = false
        local writesAfterCancel = {}
        function catalog:withWriteAccessDo(label, fn)
            assert(not insideWrite, "restore must wait for the canceled write to return")
            if canceled then writesAfterCancel[#writesAfterCancel + 1] = label end
            local chosen = label == "RollPrep: " .. step
            insideWrite = true
            if chosen and step == "Apply crops" then canceled = true end
            fn()
            if chosen then canceled = true end
            insideWrite = false
            return "executed"
        end
        function catalog:getKeywords() return {} end
        function catalog:createKeyword(name)
            return { localIdentifier = name, getChildren = function() return {} end }
        end
        function photo:getRawMetadata() return {} end
        function photo:addKeyword() self.tagged = true end
        engineResponse = { results = { successfulCrop(1) } }
        Workflow.run({}, { photo }, options({ replaceExistingCrops = true, addRollPrepKeywords = true }))
        check(step .. " canceled", canceled and dialogs[1].kind == "info" and dialogs[1].message:find("Cropping canceled", 1, true))
        check(step .. " only restores", table.concat(writesAfterCancel, ",") == "RollPrep: Restore crops")
        check(step .. " reset and restore exactly once", photo.writes == 2 and photo.settings.CropLeft == 0.2 and not photo.tagged)
    end
end)

case("cancel before apply warns if restoration is blocked", function()
    reset({ ["RollPrep: Restore crops"] = true })
    cancelCaption = "Saving crops in Lightroom"
    local photo = makePhoto(1, existing())
    engineResponse = { results = { successfulCrop(1) } }
    Workflow.run({}, { photo }, options({ replaceExistingCrops = true }))
    check("reset never replaced", photo.writes == 1 and photo.settings.CropLeft == 0)
    check("cancel warns to undo", dialogs[1].kind == "critical" and dialogs[1].message:find("Edit → Undo", 1, true))
end)

case("abort before reset never analyzes an already cropped preview", function()
    reset({ ["RollPrep: Show full scans"] = true })
    local photo = makePhoto(1, existing())
    engineResponse = { results = { successfulCrop(1) } }
    Workflow.run({}, { photo }, options({ replaceExistingCrops = true }))
    check("no engine when reset is unavailable", engineRuns == 0, engineRuns)
    check("no write to the original crop", photo.writes == nil, photo.writes)
    check("reset failure reported", dialogs[1].kind == "critical" and dialogs[1].log:find("aborted", 1, true) and not dialogs[1].message:find("aborted", 1, true))
end)

case("a reset that changes a crop before raising is also recovered", function()
    for failedAt = 1, 2 do
        reset()
        local photos = { makePhoto(1, existing()), makePhoto(2, existing()), makePhoto(3, existing()) }
        local failing = photos[failedAt]
        failing.settings.CropAngle = -2
        local write = failing.applyDevelopSettings
        function failing:applyDevelopSettings(values, label)
            write(self, values)
            if label == "RollPrep: Show full scan" then error("reset failed after write") end
        end
        Workflow.run({}, photos, options({ replaceExistingCrops = true }))
        local message = dialogs[1].message
        check("failed reset stops analysis", engineRuns == 0 and dialogs[1].kind == "critical")
        check("failed reset identifies photo", dialogs[1].log:find("Write step failed: reset crop " .. failedAt, 1, true) and message:find("full scans", 1, true))
        check("successful recovery needs no undo", not message:find("Edit → Undo", 1, true))
        for i, photo in ipairs(photos) do
            local crop = photo.settings
            check("original crop on photo " .. i .. " after failure " .. failedAt,
                crop.CropLeft == 0.2 and crop.CropTop == 0.2 and crop.CropRight == 0.8
                and crop.CropBottom == 0.8 and crop.CropAngle == (i == failedAt and -2 or 0))
            check("only attempted resets restored on photo " .. i .. " after failure " .. failedAt,
                photo.writes == (i <= failedAt and 2 or nil), photo.writes)
        end
    end
end)

case("denied recovery after a failed first reset warns to undo", function()
    reset({ ["RollPrep: Restore crops"] = true })
    local photo = makePhoto(1, existing())
    local write = photo.applyDevelopSettings
    function photo:applyDevelopSettings(values)
        write(self, values)
        error("reset failed after write")
    end
    Workflow.run({}, { photo }, options({ replaceExistingCrops = true }))
    check("reset stopped before analysis", engineRuns == 0 and photo.writes == 1)
    check("unrestored reset warns to undo", dialogs[1].kind == "critical"
        and dialogs[1].message:find("Edit → Undo", 1, true))
end)

case("abort before apply restores every reset crop", function()
    reset({ ["RollPrep: Apply crops"] = true })
    local photo = makePhoto(1, existing())
    engineResponse = { results = { successfulCrop(1) } }
    Workflow.run({}, { photo }, options({ replaceExistingCrops = true }))
    check("aborted apply restores the crop", photo.settings.CropLeft == 0.2, photo.settings.CropLeft)
    check("no success on aborted apply", dialogs[1].kind == "critical" and dialogs[1].log:find("aborted", 1, true) and not dialogs[1].message:find("aborted", 1, true))
    check("aborted apply retains diagnostics", #runTempDirs() == 1)
end)

-- Only the apply transaction rolls back. The separate, successful reset
-- left each photo uncropped, even if the callback already replaced it.
local function rollbackOnApplyError(photos)
    local write = catalog.withWriteAccessDo
    function catalog:withWriteAccessDo(label, fn, params)
        if label ~= "RollPrep: Apply crops" then return write(self, label, fn, params) end
        local before = {}
        for i, photo in ipairs(photos) do
            before[i] = {}
            for key, value in pairs(photo.settings) do before[i][key] = value end
        end
        local ok, err = pcall(fn)
        if not ok then
            for i, photo in ipairs(photos) do photo.settings = before[i] end
            error(err)
        end
        return "executed"
    end
end

case("a failed label write rolls back previously applied crops", function()
    reset()
    local photos = { makePhoto(1, existing()), makePhoto(2, existing()) }
    photos[1].settings.CropAngle = 2
    photos[1].setRawMetadata = function() end
    photos[2].setRawMetadata = function() error("label unavailable") end
    rollbackOnApplyError(photos)
    engineResponse = { results = { successfulCrop(1), successfulCrop(2) } }
    Workflow.run({}, photos, options({ replaceExistingCrops = true, markOkLabel = true }))
    check("label error identifies failed step", dialogs[1].log:find("Write step failed: result 2 status ok set label green", 1, true) and dialogs[1].message:find("color label", 1, true))
    check("earlier crop and angle restored", photos[1].settings.CropLeft == 0.2 and photos[1].settings.CropAngle == 2)
    check("failing photo also restored", photos[2].settings.CropLeft == 0.2)
end)

case("collection failure rolls back both the new crop and the in-transaction restore", function()
    reset()
    local photos = { makePhoto(1, existing()), makePhoto(2, existing()) }
    rollbackOnApplyError(photos)
    catalog.createCollection = function() error("collection unavailable") end
    engineResponse = { results = { successfulCrop(1), { id = "2", status = "skipped" } } }
    Workflow.run({}, photos, options({ replaceExistingCrops = true, createReviewCollection = true }))
    check("collection failure identified", dialogs[1].log:find("Write step failed: Update review collection", 1, true) and dialogs[1].message:find("review collection", 1, true))
    check("rolled-back crop restored", photos[1].settings.CropLeft == 0.2)
    check("rolled-back in-transaction restore repeated", photos[2].settings.CropLeft == 0.2)
end)

case("normal replacement commits and restores skipped crops in one apply step", function()
    reset()
    local photos = { makePhoto(1, existing()), makePhoto(2, existing()) }
    local labels = {}
    function catalog:withWriteAccessDo(label, fn)
        labels[#labels + 1] = label
        fn()
        -- Simulate a synchronous SDK callback with no explicit status.
    end
    engineResponse = { results = { successfulCrop(1), { id = "2", status = "skipped" } } }
    Workflow.run({}, photos, options({ replaceExistingCrops = true }))
    check("no extra write transaction", table.concat(labels, ",") == "RollPrep: Show full scans,RollPrep: Apply crops")
    check("new crop retained once", photos[1].writes == 2 and photos[1].settings.CropLeft == 0.1)
    check("skipped crop restored once", photos[2].writes == 2 and photos[2].settings.CropLeft == 0.2)
    check("successful replacement reported", dialogs[1].kind == "info" and dialogs[1].message:find("Cropped 1 of 2 photos", 1, true))
end)

case("fully cropped selection needs no temporary files or engine", function()
    reset()
    local photos = {}
    for i = 1, 26 do photos[i] = makePhoto(i, existing()) end
    Workflow.run({}, photos, options())
    check("no run folder created", runFoldersCreated == 0, runFoldersCreated)
    check("no engine", engineRuns == 0, engineRuns)
    check("summary explains how to crop again", dialogs[1].message:find("Replace existing crops", 1, true))
    check("protected roll summarized by count", dialogs[1].message:find("Kept all 26 existing crops", 1, true))
    check("protected roll does not fill the dialog", not dialogs[1].message:find("scan-1.dng", 1, true))
    local log = readAll(workDir .. "/appdata/RollPrep/RollPrep.log")
    check("photos past the summary limit appear in the log", log:find("scan-26.dng: Existing crop", 1, true))
end)

case("rerunning a roll only sends uncertain scans to review", function()
    reset()
    local kept, uncertain = makePhoto(1, existing()), makePhoto(2)
    local added = {}
    catalog.createCollection = function()
        return { addPhotos = function(_, photos) added = photos end }
    end
    engineResponse = { results = { { id = "1", status = "skipped", reasonCode = "no_boundary" } } }
    Workflow.run({}, { kept, uncertain }, options({ createReviewCollection = true }))
    check("protected crop not written", kept.writes == nil)
    check("review collection has only the uncertain scan", #added == 1 and added[1] == uncertain)
    local message = dialogs[1].message
    check("kept crop summarized separately", message:find("Kept 1 existing crop.", 1, true), message)
    check("review list only shows problems", not message:find("scan-1.dng", 1, true), message)
    check("only one needs review", message:find("1 photo needs a closer look.", 1, true), message)
    check("uncertain scan still listed", message:find("scan-2.dng — Couldn’t find the frame edges", 1, true), message)
end)

case("a long roll gives an action and keeps technical reasons in the private log", function()
    reset()
    engineResponse = { results = {} }
    local photos = {}
    for i = 1, 23 do
        photos[i] = makePhoto(i)
        engineResponse.results[i] = { id = tostring(i), status = i == 23 and "failed" or "skipped",
            reason = "private stderr /secret/path " .. tostring(i), reasonCode = i == 2 and "roll_outlier" or "new_code" }
    end
    Workflow.run({}, photos, options())
    local msg = dialogs[1].message
    check("no raw engine text in user copy", not msg:find("private stderr") and not msg:find("/secret"))
    check("compact on a large roll", not msg:find("scan-13.dng", 1, true) and msg:find("more", 1, true), msg)
    check("show errors even on a long roll", msg:find("scan-23.dng", 1, true), msg)
    check("unknown reason stays readable", msg:find("couldn’t confirm this crop", 1, true), msg)
    check("full list in local log", dialogs[1].log:find("private stderr /secret/path 13", 1, true))
    check("distinguish unreadable photos from uncertain edges", msg:find("Develop", 1, true), msg)
    check("can crop by hand when no collection", msg:find("press R", 1, true) and not msg:find("Open review", 1, true))
end)

case("one clipped scan gets one explanation and a useful next step", function()
    reset()
    engineResponse = { results = { { id = "1", status = "skipped", reasonCode = "boundary_unverified",
        reason = "confidence=0.93" } } }
    Workflow.run({}, { makePhoto(1) }, options())
    local msg = dialogs[1].message
    check("reason first", dialogs[1].title == "An edge is faint or cut off", msg)
    check("leave the selection in place", not msg:find("list below", 1, true) and not msg:find("scan-1.dng", 1, true))
    check("manual or rescan", msg:find("Press R", 1, true) and msg:find("rescan", 1, true))
    check("reason in log only", not msg:find("confidence=") and dialogs[1].log:find("confidence=0.93", 1, true))
end)

case("a mixed roll separates outcomes and gives one clear next step", function()
    reset()
    engineResponse = { results = { successfulCrop(1), { id = "2", status = "skipped", reasonCode = "roll_outlier" } } }
    Workflow.run({}, { makePhoto(1), makePhoto(2), makePhoto(3, existing()) }, options())
    local msg = dialogs[1].message
    check("selected count", dialogs[1].title == "Cropped 1 of 3 photos", msg)
    check("protected edit and skip count", msg:find("Kept 1 existing crop.", 1, true)
        and msg:find("1 photo needs a closer look.", 1, true))
    check("one shortcut", select(2, msg:gsub("[Pp]ress R", "")) == 1, msg)
    check("skip is explicit", msg:find("unchanged", 1, true))
    local named = msg:find("scan-2.dng", 1, true)
    local action = msg:find("Select this photo in Library", 1, true)
    check("identify the one scan before giving directions", named and action and named < action, msg)
    check("a single scan is not a list", not msg:find("list below", 1, true), msg)
    check("review before conversion", msg:find("all four edges", 1, true))
end)

case("one error in a batch gets a singular retry and a bounded filename", function()
    reset()
    engineResponse = { results = { successfulCrop(1), { id = "2", status = "failed", reason = "broken" } } }
    local longName = "Roll 4 " .. string.rep("花", 90) .. " 07.RAW"
    local problem = makePhoto(2)
    function problem:getFormattedMetadata(field) return field == "fileName" and longName or "" end
    Workflow.run({}, { makePhoto(1), problem }, options())
    local msg = dialogs[1].message
    check("one error refers to one photo", msg:find("this photo", 1, true) and not msg:find("each photo", 1, true), msg)
    check("crop stayed safe", msg:find("unchanged", 1, true), msg)
    check("trim long names without splitting characters", msg:find("Roll 4 花", 1, true) and msg:find("花…花", 1, true)
        and msg:find(" 07.RAW", 1, true) and not msg:find(longName, 1, true), msg)
    check("full filename is still available", dialogs[1].log:find(longName, 1, true), msg)
end)

case("a failure to open the collection does not report a crop failure", function()
    reset()
    engineResponse = { results = { successfulCrop(1), { id = "2", status = "skipped", reasonCode = "no_boundary" } } }
    local photos = { makePhoto(1), makePhoto(2) }
    local ask = fakes.LrDialogs.confirm
    fakes.LrDialogs.confirm = function() return "ok" end
    catalog.createCollection = function() return { addPhotos = function() end } end
    function catalog:setActiveSources() error("private navigation failure") end
    Workflow.run({}, photos, options({ createReviewCollection = true }))
    fakes.LrDialogs.confirm = ask
    check("crop applied once", photos[1].writes == 1 and not photos[2].writes)
    check("manual route to collection", dialogs[1].kind == "info"
        and dialogs[1].message:find("RollPrep - Needs Review", 1, true))
    check("navigation error stays private", not dialogs[1].message:find("private navigation", 1, true))
end)

case("an error calls for a retry before manual cropping", function()
    reset()
    engineResponse = { results = { { id = "1", status = "failed", reason = "broken" } } }
    Workflow.run({}, { makePhoto(1) }, options())
    local msg = dialogs[1].message
    check("retry", msg:find("try", 1, true) or msg:find("Try", 1, true), msg)
    check("no crop shortcut if no usable preview", not msg:find("press R", 1, true))
    check("identify one unreadable scan", dialogs[1].title == "Couldn’t read this scan" and msg:find("Develop", 1, true))
    check("retry then report", msg:find("try cropping it again", 1, true) and msg:find("Report a bug", 1, true), msg)
    check("single error confirms the old crop is safe", msg:find("unchanged", 1, true), msg)
    check("no batch wording on one failure", not msg:find("each photo", 1, true) and not msg:find("scan-1.dng", 1, true))
end)

case("a mixed selection with no uncertain scans is a clean run", function()
    reset()
    local kept, fresh = makePhoto(1, existing()), makePhoto(2)
    engineResponse = { results = { { id = "1", status = "ok", crop = { left = 0.1, top = 0.1, right = 0.9, bottom = 0.9 } } } }
    Workflow.run({}, { kept, fresh }, options({ createReviewCollection = true }))
    check("only the uncropped scan changed", kept.writes == nil and fresh.writes == 1)
    check("no review prompt", dialogs[1].kind == "info", dialogs[1].kind)
    check("mixed run cleaned up", #runTempDirs() == 0)
    check("kept count shown", dialogs[1].message:find("Kept 1 existing crop.", 1, true))
end)

case("a disabled review collection is never offered", function()
    reset()
    catalog.getChildCollections = function()
        return { { getName = function() return "RollPrep - Needs Review" end } }
    end
    engineResponse = { results = { { id = "1", status = "skipped", reasonCode = "no_boundary" } } }
    Workflow.run({}, { makePhoto(1) }, options({ createReviewCollection = false }))
    check("do not offer an unrelated collection", dialogs[1].kind == "info", dialogs[1].kind)
end)

case("restore failure keeps pending crops and warns", function()
    reset({ ["RollPrep: Restore crops"] = true })
    engineError = "Engine failed with exit status 3. See log: /x/RollPrep.log"
    local photo = makePhoto(7, existing())
    Workflow.run({}, { photo }, options({ replaceExistingCrops = true }))
    local message = dialogs[1] and dialogs[1].message or ""
    check("warns about restore", message:find("Check your previous crops now", 1, true) ~= nil, message)
    check("crop still reset (restore aborted)", photo.settings.CropLeft == 0, photo.settings.CropLeft)
    local log = readAll(workDir .. "/appdata/RollPrep/RollPrep.log")
    check("log names pending entry", log:find("still pending: 7", 1, true) ~= nil)
end)

case("restore success puts the old crop back", function()
    reset()
    engineError = "Engine failed with exit status 3. See log: /x/RollPrep.log"
    local photo = makePhoto(8, existing())
    Workflow.run({}, { photo }, options({ replaceExistingCrops = true }))
    local message = dialogs[1] and dialogs[1].message or ""
    check("no restore warning", message:find("Check your previous crops now", 1, true) == nil, message)
    check("crop restored", photo.settings.CropLeft == 0.2, photo.settings.CropLeft)
    -- Without a timeout Lightroom fails the write at once when the catalog is
    -- busy, and the old crops would stay reset.
    local timeout = writeTimeouts["RollPrep: Restore crops"]
    check("restore waits for a busy catalog", type(timeout) == "number" and timeout >= 5, timeout)
end)

case("cancel while previews render stops the run and restores crops", function()
    reset()
    renderCanceled = true
    engineResponse = { results = { { id = "1", status = "ok", crop = { left = 0.1, top = 0.1, right = 0.9, bottom = 0.9, angleDegrees = 0 } } } }
    local photo = makePhoto(9, existing())
    Workflow.run({}, { photo }, options({ replaceExistingCrops = true }))
    check("engine not started", engineRuns == 0, engineRuns)
    check("old crop restored", photo.settings.CropLeft == 0.2, photo.settings.CropLeft)
    check("temp dir removed", #runTempDirs() == 0, table.concat(runTempDirs(), ","))
    local message = dialogs[1] and dialogs[1].message or ""
    check("one dialog", #dialogs == 1, #dialogs)
    check("dialog says canceled", message:find("Cropping canceled", 1, true) ~= nil, message)
    check("dialog confirms restoration", message:find("Restored your previous crop.", 1, true) ~= nil, message)
end)

io.write(string.format("lua workflow units: %d passed, %d failed\n", passed, failures))
if failures > 0 then os.exit(1) end
"""


LUA_PREVIEW_EXPORTER_TESTS = r"""
local pluginPath, workDir = arg[1], arg[2]
_PLUGIN = { path = pluginPath }

local passed, failures = 0, 0
local function check(name, condition, detail)
    if condition then
        passed = passed + 1
    else
        failures = failures + 1
        io.stderr:write("FAIL: " .. name .. (detail and (" -- " .. tostring(detail)) or "") .. "\n")
    end
end
local function case(name, fn)
    local ok, err = pcall(fn)
    if not ok then
        failures = failures + 1
        io.stderr:write("ERROR: " .. name .. " -- " .. tostring(err) .. "\n")
    end
end

local tempDir, run = nil, 0

-- What the fake export session did with each rendition.
local waited, skipped = {}, {}
-- The progress bar reports a cancel once this many previews have rendered.
local cancelAfter = nil
-- The arguments the plugin gave to session:renditions.
local renditionParams = nil
-- True once the renditions loop has run out of photos.
local loopFinished = false

local fakes = {
    LrExportSession = function(params)
        local session = {}
        -- As the SDK reference describes it: stopIfCanceled ends the iterator
        -- early when the progress scope is canceled, and is ignored when no
        -- progress scope is supplied.
        function session:renditions(args)
            renditionParams = args or {}
            local index = 0
            return function()
                local scope = renditionParams.progressScope
                if scope and renditionParams.stopIfCanceled and scope:isCanceled() then
                    return nil
                end
                index = index + 1
                local photo = params.photosToExport[index]
                if not photo then
                    loopFinished = true
                    return nil
                end
                local rendition = { photo = photo }
                function rendition:waitForRender()
                    waited[#waited + 1] = photo.name
                    local path = params.exportSettings.LR_export_destinationPathPrefix .. "/" .. photo.name .. ".jpg"
                    local handle = io.open(path, "wb")
                    handle:write(photo.bytes or "jpeg")
                    handle:close()
                    return true, path
                end
                function rendition:skipRender()
                    skipped[#skipped + 1] = photo.name
                end
                return index, rendition
            end
        end
        return session
    end,
    LrFileUtils = {
        createDirectory = function(path) return os.execute("mkdir -p '" .. path .. "'") == 0 end,
        exists = function(path) return os.execute("test -e '" .. path .. "'") == 0 end,
        delete = function(path) return os.remove(path) ~= nil end,
        move = function(from, to) assert(os.rename(from, to)) end,
    },
    LrPathUtils = {
        child = function(a, b) return a .. "/" .. b end,
        extension = function(path) return path:match("%.([^./]+)$") end,
        getStandardFilePath = function() return workDir end,
    },
}
function import(name)
    local fake = fakes[name]
    if not fake then error("unexpected import: " .. tostring(name)) end
    return fake
end
local realDofile = dofile
dofile = function(path)
    if path:match("Logger%.lua$") then
        return { write = function() end }
    end
    return realDofile(path)
end

local PreviewExporter = dofile(pluginPath .. "/PreviewExporter.lua")

local function makeProgress()
    return {
        setCaption = function() end,
        setPortionComplete = function() end,
        isCanceled = function() return cancelAfter ~= nil and #waited >= cancelAfter end,
    }
end
local function photos(count)
    local list = {}
    for index = 1, count do list[index] = { name = "scan-" .. index } end
    return list
end
local function reset(after)
    run = run + 1
    tempDir = workDir .. "/previews-" .. run
    waited, skipped = {}, {}
    cancelAfter = after
    renditionParams = nil
    loopFinished = false
end

case("every preview renders when nobody cancels", function()
    reset(nil)
    local list = photos(4)
    local entries, idToPhoto, canceled = PreviewExporter.render({}, list, tempDir, makeProgress(), 5, 20)
    check("all rendered", #waited == 4, #waited)
    check("none skipped", #skipped == 0, #skipped)
    check("four entries", #entries == 4, #entries)
    check("not canceled", not canceled, canceled)
    check("identity kept", idToPhoto["3"] == list[3])
    check("unique preview name", entries[2].path == tempDir .. "/preview-2.jpg", entries[2].path)
end)

case("source filenames cannot overwrite earlier previews", function()
    reset(nil)
    local list = {
        { name = "negative", bytes = "first" },
        { name = "preview-1", bytes = "second" },
        { name = "negative", bytes = "virtual copy" },
    }
    local entries, idToPhoto = PreviewExporter.render({}, list, tempDir, makeProgress(), 5, 20)
    for index, entry in ipairs(entries) do
        local file = io.open(entry.path, "rb")
        local bytes = file and file:read("*a")
        if file then file:close() end
        check("correct rendering for " .. entry.id, bytes == list[index].bytes and idToPhoto[entry.id] == list[index], bytes)
    end
end)

case("Lightroom is given the progress bar so it can stop on cancel", function()
    reset(nil)
    local progress = makeProgress()
    PreviewExporter.render({}, photos(2), tempDir, progress, 5, 20)
    check("progress scope handed over", renditionParams.progressScope == progress)
    check("stopIfCanceled set", renditionParams.stopIfCanceled == true, renditionParams.stopIfCanceled)
    check("rendering ends at a quarter of the bar", renditionParams.renderProgressPortion == 0.25, renditionParams.renderProgressPortion)
end)

case("cancel stops rendering the remaining previews", function()
    reset(2)
    local entries, _, canceled = PreviewExporter.render({}, photos(6), tempDir, makeProgress(), 5, 20)
    check("reports cancel", canceled == true, canceled)
    check("two rendered before the cancel", #waited == 2, #waited)
    check("entries only for rendered previews", #entries == 2, #entries)
    -- skipRender is only allowed before rendering starts.
    check("skipRender is never called", #skipped == 0, #skipped)
end)

case("cancel during the last preview is still a cancel", function()
    reset(3)
    local entries, _, canceled = PreviewExporter.render({}, photos(3), tempDir, makeProgress(), 5, 20)
    check("all three rendered", #waited == 3 and #entries == 3, #waited)
    check("reports cancel", canceled == true, canceled)
end)

case("an error from the progress bar is not a cancel", function()
    reset(nil)
    local asked = 0
    local progress = {
        setCaption = function() end,
        setPortionComplete = function() end,
        -- Lightroom's own checks during the loop work; the plugin's check
        -- after the loop fails.
        isCanceled = function()
            if loopFinished then
                asked = asked + 1
                error("progress scope is gone")
            end
            return false
        end,
    }
    local entries, _, canceled = PreviewExporter.render({}, photos(2), tempDir, progress, 5, 20)
    check("two entries", #entries == 2, #entries)
    check("not canceled", not canceled, canceled)
    check("the bar was asked after the loop", asked == 1, asked)
end)

io.write(string.format("lua preview exporter units: %d passed, %d failed\n", passed, failures))
if failures > 0 then os.exit(1) end
"""


def find_lua() -> str | None:
    for name in ("lua5.1", "luajit", "lua"):
        path = shutil.which(name)
        if path:
            return path
    return None


def run_lua(lua: str, source: str, label: str) -> None:
    work = Path(tempfile.mkdtemp(prefix="rollprep-lua-units-"))
    try:
        harness = work / "units.lua"
        harness.write_text(source, encoding="utf-8")
        result = subprocess.run(
            [lua, str(harness), str(PLUGIN), str(work)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=120,
        )
        sys.stdout.write(result.stdout)
        sys.stderr.write(result.stderr)
        if result.returncode != 0:
            raise AssertionError("%s Lua tests failed under %s" % (label, lua))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    lua = find_lua()
    if lua is None:
        print("SKIP: no lua5.1/luajit/lua on PATH; Lua plugin unit tests not run")
        return 0
    subprocess.run([lua, str(ROOT / "scripts/lua/test_windows.lua"), str(PLUGIN)], check=True)
    run_lua(lua, LUA_TESTS, "Logger/CatalogActions/Dialog")
    run_lua(lua, LUA_WORKFLOW_TESTS, "Workflow")
    run_lua(lua, LUA_PREVIEW_EXPORTER_TESTS, "PreviewExporter")
    print("Lua plugin unit tests passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
