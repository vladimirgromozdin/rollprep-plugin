-- Pure helpers for reasoning about Lightroom crop settings. No Lightroom
-- imports so the logic stays inspectable and portable.
local CropTransform = {}

local EPSILON = 0.0005
-- Both engines downsample in complete blocks before measuring a crop.
-- Keep this in sync with MAX_WORKING_DIMENSION in the two profiles.
local MAX_WORKING_DIMENSION = 1200

-- Lightroom keeps crop settings in the stored pixel array, before the photo's
-- `orientation` is applied. The exported preview shows the photo with the
-- orientation applied, so every detected point has to be mapped back.
--
-- Label the corners of the stored array A bottom-left, B bottom-right, C
-- top-right, D top-left. The orientation code names the stored corners found
-- at the bottom-left and bottom-right of the displayed photo:
--   AB unrotated, BC rotated 90 degrees clockwise, CD rotated 180 degrees,
--   DA rotated 90 degrees counter-clockwise.
-- Reversed letters are the same photo flipped left to right: BA is Flip
-- Horizontal, DC is Flip Vertical, CB and AD are a flip plus a quarter turn.
-- Film is often scanned through the base, so mirrored photos are normal.
--
-- Each entry gives the stored x and y of a displayed point (x, y), both in
-- 0..1 with y pointing down. Source: John R. Ellis, "SDK: Computing the
-- corners of a crop rectangle" (Adobe community). The mapping is checked by
-- scripts/test_crop_geometry.py; the Lightroom check is in
-- docs/mvp-test-workflow.md.
local ORIENTATIONS = {
    ["AB"] = { x = "x", y = "y", mirrored = false },
    ["BC"] = { x = "y", y = "1-x", mirrored = false },
    ["CD"] = { x = "1-x", y = "1-y", mirrored = false },
    ["DA"] = { x = "1-y", y = "x", mirrored = false },
    ["BA"] = { x = "1-x", y = "y", mirrored = true },
    ["CB"] = { x = "y", y = "x", mirrored = true },
    ["DC"] = { x = "x", y = "1-y", mirrored = true },
    ["AD"] = { x = "1-y", y = "1-x", mirrored = true },
}

local function pick(selector, x, y)
    if selector == "x" then
        return x
    end
    if selector == "1-x" then
        return 1 - x
    end
    if selector == "y" then
        return y
    end
    return 1 - y
end

local function number(value, default)
    local numeric = tonumber(value)
    if numeric == nil then
        return default
    end
    return numeric
end

function CropTransform.normalizeOrientation(value)
    if value == nil or value == "" then
        return "AB"
    end
    return tostring(value)
end

function CropTransform.isSupportedOrientation(value)
    return ORIENTATIONS[CropTransform.normalizeOrientation(value)] ~= nil
end

-- Returns the five crop keys from a develop settings table, with Lightroom's
-- defaults filled in for missing values.
function CropTransform.cropSettings(settings)
    settings = settings or {}
    return {
        CropLeft = number(settings.CropLeft, 0),
        CropTop = number(settings.CropTop, 0),
        CropRight = number(settings.CropRight, 1),
        CropBottom = number(settings.CropBottom, 1),
        CropAngle = number(settings.CropAngle, 0),
    }
end

-- True when the photo already has any crop or straighten applied. Such a crop is
-- baked into the exported preview, so detected coordinates cannot be written
-- back directly.
function CropTransform.hasExistingCrop(settings)
    if type(settings) ~= "table" then
        return false
    end
    local crop = CropTransform.cropSettings(settings)
    return crop.CropLeft > EPSILON
        or crop.CropTop > EPSILON
        or crop.CropRight < 1 - EPSILON
        or crop.CropBottom < 1 - EPSILON
        or math.abs(crop.CropAngle) > EPSILON
end

-- How far a turned corner may overshoot the photo, as a fraction of its size.
-- Matches the edge tolerance in CatalogActions.validateCrop.
local CORNER_TOLERANCE = 0.001

local function isFinite(value)
    return value == value and value ~= math.huge and value ~= -math.huge
end

-- Converts a crop detected in the exported (displayed) preview into the values
-- Lightroom stores.
--
-- `crop` is the engine result: left/top/right/bottom in 0..1 and angleDegrees.
-- The engine measures that rectangle on the preview after turning the preview
-- about its centre by angleDegrees. Lightroom instead stores where the
-- upper-left and lower-right corners of the turned rectangle lie on the
-- unturned stored array, plus CropAngle, which is positive when the rectangle
-- is turned clockwise. So the four corners are turned back onto the preview,
-- mapped through the orientation, and the two corners Lightroom wants are
-- picked out.
--
-- `previewWidth` and `previewHeight` are the preview's pixel size. They are
-- needed only for a straightened crop, because a turn must be computed in
-- pixels, not in 0..1 fractions.
--
-- Returns the catalog crop, or nil plus a reason.
function CropTransform.toCatalogCrop(crop, orientation, previewWidth, previewHeight, squareSource)
    local value = CropTransform.normalizeOrientation(orientation)
    local mapping = ORIENTATIONS[value]
    if mapping == nil then
        return nil, "Unsupported orientation " .. value
    end
    if type(crop) ~= "table" then
        return nil, "Invalid crop: not a table"
    end

    local edges = {}
    for _, key in ipairs({ "left", "top", "right", "bottom" }) do
        local edge = tonumber(crop[key])
        if edge == nil then
            return nil, "Invalid crop: " .. key .. " is missing"
        end
        if not isFinite(edge) then
            return nil, "Invalid crop: " .. key .. " is " .. tostring(edge)
        end
        edges[key] = edge
    end
    -- An inverted rectangle is a broken result. Picking corners below would
    -- quietly turn it the right way round, so it is refused here.
    if edges.left >= edges.right then
        return nil, "Invalid crop: left " .. tostring(edges.left) .. " is not before right " .. tostring(edges.right)
    end
    if edges.top >= edges.bottom then
        return nil, "Invalid crop: top " .. tostring(edges.top) .. " is not above bottom " .. tostring(edges.bottom)
    end
    local angle = 0
    if crop.angleDegrees ~= nil then
        angle = tonumber(crop.angleDegrees)
        if angle == nil or not isFinite(angle) then
            return nil, "Invalid crop: angle is " .. tostring(crop.angleDegrees)
        end
    end

    local width = tonumber(previewWidth)
    local height = tonumber(previewHeight)
    if not (width and height and width > 0 and height > 0) then
        if angle ~= 0 then
            return nil, "Preview size unknown: cannot place a straightened crop"
        end
        width, height = 1, 1
    end

    -- Only correct a square actually returned by the engine. A 490 x 490
    -- crop on an 808 x 538 preview is no longer square on a 6000 x 4000
    -- original. Inscribe it at the same centre, never including extra film.
    local quarterTurn = mapping.x == "y" or mapping.x == "1-y"
    -- For example, a 1600 x 1067 export is measured at 800 x 533.
    -- Test the measured dimensions so a discarded row cannot break 1:1.
    local step = math.ceil(math.max(width, height) / MAX_WORKING_DIMENSION)
    if squareSource and width > 1 and height > 1
        and math.abs((edges.right - edges.left) * math.floor(width / step)
                   - (edges.bottom - edges.top) * math.floor(height / step)) < 0.01 then
        local w, h = tonumber(squareSource.width), tonumber(squareSource.height)
        if quarterTurn then w, h = h, w end
        if w and h and w > 0 and h > 0 and math.abs(height - width * h / w) <= 1.01 then
            width, height = w, h
            local side = math.min((edges.right - edges.left) * w, (edges.bottom - edges.top) * h)
            local cx, cy = (edges.left + edges.right) / 2, (edges.top + edges.bottom) / 2
            edges.left, edges.right = cx - side / (2 * w), cx + side / (2 * w)
            edges.top, edges.bottom = cy - side / (2 * h), cy + side / (2 * h)
        end
    end

    -- Stored pixel size: a quarter turn swaps width and height.
    local storedWidth, storedHeight = width, height
    if quarterTurn then
        storedWidth, storedHeight = height, width
    end

    local radians = math.rad(angle)
    local cos, sin = math.cos(radians), math.sin(radians)
    local corners = {
        { edges.left, edges.top },
        { edges.right, edges.top },
        { edges.right, edges.bottom },
        { edges.left, edges.bottom },
    }
    local points = {}
    for index, corner in ipairs(corners) do
        local x, y = corner[1], corner[2]
        if angle ~= 0 then
            -- Same turn the engine applied to the preview, about the centre.
            local dx = (x - 0.5) * width
            local dy = (y - 0.5) * height
            x = 0.5 + (cos * dx + sin * dy) / width
            y = 0.5 + (-sin * dx + cos * dy) / height
            -- Lightroom stores only two of the four corners, so the catalog
            -- check cannot see the other two. A turned corner that leaves the
            -- photo means the frame is cut off by the photo's edge.
            if x < -CORNER_TOLERANCE or x > 1 + CORNER_TOLERANCE
                or y < -CORNER_TOLERANCE or y > 1 + CORNER_TOLERANCE then
                return nil, "Invalid crop: a corner of the straightened crop falls outside the photo"
            end
        end
        local storedX = pick(mapping.x, x, y)
        local storedY = pick(mapping.y, x, y)
        points[index] = {
            x = storedX,
            y = storedY,
            pixelX = storedX * storedWidth,
            pixelY = storedY * storedHeight,
        }
    end

    -- On the preview the rectangle is turned clockwise by -angle. Rotating the
    -- photo keeps that direction; mirroring reverses it.
    local catalogAngle = mapping.mirrored and angle or -angle
    if catalogAngle == 0 then
        catalogAngle = 0
    end

    -- Level the rectangle in the stored array to learn which corner is its
    -- upper-left and which its lower-right.
    local centreX, centreY = 0, 0
    for _, point in ipairs(points) do
        centreX = centreX + point.pixelX / 4
        centreY = centreY + point.pixelY / 4
    end
    local levelRadians = math.rad(catalogAngle)
    local levelCos, levelSin = math.cos(levelRadians), math.sin(levelRadians)
    local upperLeft, lowerRight = nil, nil
    local lowest, highest = nil, nil
    for _, point in ipairs(points) do
        local dx = point.pixelX - centreX
        local dy = point.pixelY - centreY
        local levelX = levelCos * dx + levelSin * dy
        local levelY = -levelSin * dx + levelCos * dy
        local sum = levelX + levelY
        if lowest == nil or sum < lowest then
            lowest = sum
            upperLeft = point
        end
        if highest == nil or sum > highest then
            highest = sum
            lowerRight = point
        end
    end

    return {
        left = upperLeft.x,
        top = upperLeft.y,
        right = lowerRight.x,
        bottom = lowerRight.y,
        angleDegrees = catalogAngle,
    }
end

return CropTransform
