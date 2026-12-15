local Json = dofile(_PLUGIN.path .. "/Json.lua")

local Manifest = {}

local function write(path, mode, text)
    -- The streaming reader publishes on LF. Windows text mode inserts CR.
    local handle, err = io.open(path, mode .. "b")
    if not handle then
        error("Unable to write manifest: " .. tostring(err))
    end
    local written, writeErr = handle:write(text)
    local closed, closeErr = handle:close()
    if not written or not closed then
        error("Unable to write manifest: " .. tostring(writeErr or closeErr))
    end
end

function Manifest.write(path, photos, settings)
    write(path, "w", Json.encode({ version = 1, settings = settings, photos = photos }))
end

-- A closed file is ordinary v1 JSON, replayable by either engine. While
-- Lightroom renders, each newline publishes one complete, claimed preview.
function Manifest.start(path, settings, first)
    write(path, "w", '{"version":1,"settings":' .. Json.encode(settings)
        .. ',"photos":[\n' .. Json.encode(first) .. "\n")
end

function Manifest.append(path, entry)
    write(path, "a", "," .. Json.encode(entry) .. "\n")
end

function Manifest.finish(path)
    write(path, "a", "]}\n")
end

return Manifest
