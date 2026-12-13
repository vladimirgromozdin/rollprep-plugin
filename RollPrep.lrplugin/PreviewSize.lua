-- Reads the pixel size of a rendered JPEG preview from its header. No
-- Lightroom imports. The size is what the engine analysed, so it is the right
-- shape for turning a straightened crop back onto the photo.
local PreviewSize = {}

local function isFrameHeader(marker)
    -- Start-of-frame markers are 0xC0..0xCF except the three table markers.
    return marker >= 0xC0 and marker <= 0xCF and marker ~= 0xC4 and marker ~= 0xC8 and marker ~= 0xCC
end

local function hasNoLength(marker)
    -- Start of image, temporary marker, and restart markers carry no payload.
    return marker == 0xD8 or marker == 0x01 or (marker >= 0xD0 and marker <= 0xD7)
end

local function readNumber(handle)
    local bytes = handle:read(2)
    if not bytes or #bytes < 2 then
        return nil
    end
    return bytes:byte(1) * 256 + bytes:byte(2)
end

local function readHeader(handle)
    local function fail(reason)
        handle:close()
        return nil, nil, reason
    end

    if handle:read(2) ~= "\255\216" then
        return fail("preview is not a JPEG")
    end

    while true do
        local byte = handle:read(1)
        if not byte then
            return fail("JPEG ended before its frame header")
        end
        if byte:byte() ~= 0xFF then
            return fail("JPEG segment marker expected")
        end
        -- Any number of 0xFF fill bytes may precede the marker code.
        local marker = 0xFF
        while marker == 0xFF do
            byte = handle:read(1)
            if not byte then
                return fail("JPEG ended before its frame header")
            end
            marker = byte:byte()
        end

        if marker == 0xDA or marker == 0xD9 then
            return fail("JPEG has no frame header before its image data")
        end
        if not hasNoLength(marker) then
            local length = readNumber(handle)
            if not length or length < 2 then
                return fail("JPEG segment is truncated")
            end
            if isFrameHeader(marker) then
                -- Length, precision, height, width and a component count.
                if length < 8 then
                    return fail("JPEG frame header is truncated")
                end
                local precision = handle:read(1)
                local height = readNumber(handle)
                local width = readNumber(handle)
                if not precision or not height or not width then
                    return fail("JPEG frame header is truncated")
                end
                if width <= 0 or height <= 0 then
                    return fail("JPEG frame header has no size")
                end
                handle:close()
                return width, height
            end
            local payload = handle:read(length - 2)
            if length > 2 and (not payload or #payload < length - 2) then
                return fail("JPEG segment is truncated")
            end
        end
    end
end

-- Returns width, height. On failure returns nil, nil and a reason.
function PreviewSize.read(path)
    local handle, openErr = io.open(tostring(path or ""), "rb")
    if not handle then
        return nil, nil, "cannot open preview: " .. tostring(openErr)
    end
    return readHeader(handle)
end

function PreviewSize.fromBytes(data)
    local nextByte = 1
    return readHeader({
        read = function(_, length)
            if nextByte > #data then return nil end
            local start = nextByte
            nextByte = nextByte + length
            return data:sub(start, nextByte - 1)
        end,
        close = function() end,
    })
end

return PreviewSize
