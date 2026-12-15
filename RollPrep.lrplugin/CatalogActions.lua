local LrTasks = import "LrTasks"
local Logger = dofile(_PLUGIN.path .. "/Logger.lua")

local CatalogActions = {}
local currentWriteStep = nil

local function clamp(value, minValue, maxValue)
    if value < minValue then
        return minValue
    end
    if value > maxValue then
        return maxValue
    end
    return value
end

-- Returns the explicitly selected photos, or an empty table when nothing is
-- selected. catalog:getTargetPhotos() alone is not safe here: Lightroom returns
-- the entire filmstrip when there is no selection, and getTargetPhoto() is nil
-- in exactly that case.
function CatalogActions.selectedPhotos(catalog)
    local activePhoto = catalog:getTargetPhoto()
    if not activePhoto then
        return {}
    end

    local photos = catalog:getTargetPhotos()
    if photos and #photos > 0 then
        return photos
    end

    return { activePhoto }
end

function CatalogActions.photoDisplayName(photo)
    local name = nil
    -- Lightroom metadata calls can yield. Plain pcall can silently turn
    -- every filename into an internal catalog ID.
    local ok, fileName = LrTasks.pcall(function()
        return photo:getFormattedMetadata("fileName")
    end)
    if ok and fileName and fileName ~= "" then
        name = tostring(fileName)
    else
        local hasPath, path = LrTasks.pcall(function()
            return photo:getRawMetadata("path")
        end)
        name = hasPath and type(path) == "string" and path:match(WIN_ENV and "([^/\\]+)$" or "([^/]+)$")
            or ("photo " .. tostring(photo.localIdentifier))
    end

    local okCopy, copyName = LrTasks.pcall(function()
        return photo:getFormattedMetadata("copyName")
    end)
    if okCopy and copyName and copyName ~= "" then
        name = name .. " (" .. tostring(copyName) .. ")"
    end
    return name
end

function CatalogActions.currentWriteStep()
    return currentWriteStep
end

function CatalogActions.clearWriteStep()
    currentWriteStep = nil
end

function CatalogActions.writeStep(label, action)
    currentWriteStep = label
    Logger.write("Write step begin: " .. label)
    action()
    Logger.write("Write step end: " .. label)
    currentWriteStep = nil
end

-- Edges may overshoot [0, 1] by float noise only; anything further out is a
-- broken result, not something to clamp into the catalog.
local EDGE_TOLERANCE = 0.001
-- Lightroom's crop angle range.
local MAX_CROP_ANGLE = 45

local function isFiniteNumber(value)
    return type(value) == "number" and value == value and value ~= math.huge and value ~= -math.huge
end

-- Returns a sanitized copy of a normalized crop, or nil plus a reason when the
-- crop is not safe to write (non-finite, far out of range, inverted, or an
-- angle Lightroom cannot represent).
function CatalogActions.validateCrop(crop)
    if type(crop) ~= "table" then
        return nil, "Invalid crop: not a table"
    end
    local edges = {}
    for _, key in ipairs({ "left", "top", "right", "bottom" }) do
        local value = crop[key]
        if not isFiniteNumber(value) then
            return nil, "Invalid crop: " .. key .. " is " .. tostring(value)
        end
        if value < -EDGE_TOLERANCE or value > 1 + EDGE_TOLERANCE then
            return nil, "Invalid crop: " .. key .. " " .. tostring(value) .. " is outside 0..1"
        end
        edges[key] = clamp(value, 0, 1)
    end
    if edges.left >= edges.right then
        return nil, "Invalid crop: left " .. tostring(edges.left) .. " is not before right " .. tostring(edges.right)
    end
    if edges.top >= edges.bottom then
        return nil, "Invalid crop: top " .. tostring(edges.top) .. " is not above bottom " .. tostring(edges.bottom)
    end
    local angle = crop.angleDegrees
    if angle == nil then
        angle = 0
    end
    if not isFiniteNumber(angle) or math.abs(angle) > MAX_CROP_ANGLE then
        return nil, "Invalid crop: angle " .. tostring(angle)
    end
    return {
        left = edges.left,
        top = edges.top,
        right = edges.right,
        bottom = edges.bottom,
        angleDegrees = angle,
    }
end

-- Writes only the five crop keys. Round-tripping the full develop settings
-- table is avoided so unrelated settings (tone curves, profiles, masks) are
-- never rewritten by this plugin. Returns false plus a reason, without
-- writing, when the crop fails validation.
function CatalogActions.applyCrop(photo, crop)
    local valid, validationErr = CatalogActions.validateCrop(crop)
    if not valid then
        Logger.write("Refusing to apply crop: " .. tostring(validationErr))
        return false, validationErr
    end
    photo:applyDevelopSettings({
        CropLeft = valid.left,
        CropTop = valid.top,
        CropRight = valid.right,
        CropBottom = valid.bottom,
        CropAngle = valid.angleDegrees,
    }, "RollPrep")
    return true
end

-- Resets the crop so the exported preview shows the whole scan. Used only when
-- the user opted to replace existing crops.
function CatalogActions.clearCrop(photo)
    photo:applyDevelopSettings({
        CropLeft = 0,
        CropTop = 0,
        CropRight = 1,
        CropBottom = 1,
        CropAngle = 0,
    }, "RollPrep: Show full scan")
end

-- Puts back a crop captured before analysis when no new crop was applied.
function CatalogActions.restoreCrop(photo, saved)
    photo:applyDevelopSettings({
        CropLeft = saved.CropLeft,
        CropTop = saved.CropTop,
        CropRight = saved.CropRight,
        CropBottom = saved.CropBottom,
        CropAngle = saved.CropAngle,
    }, "RollPrep: Restore crop")
end

function CatalogActions.markPhoto(photo, label, keyword, stepPrefix)
    if label then
        CatalogActions.writeStep(stepPrefix .. " set label " .. label, function()
            photo:setRawMetadata("colorNameForLabel", label)
        end)
    end
    if keyword then
        CatalogActions.writeStep(stepPrefix .. " add keyword", function()
            photo:addKeyword(keyword)
        end)
    end
end

CatalogActions.REVIEW_COLLECTION_NAME = "RollPrep - Needs Review"

function CatalogActions.findReviewCollection(catalog)
    for _, collection in ipairs(catalog:getChildCollections() or {}) do
        if collection:getName() == CatalogActions.REVIEW_COLLECTION_NAME then
            return collection
        end
    end
    return nil
end

-- Keeps exactly one RollPrep status keyword on the photo so reruns cannot leave
-- contradictory OK / Needs Review / Failed keywords behind.
function CatalogActions.syncStatusKeyword(photo, keywords, wanted, stepPrefix)
    if not next(keywords) then
        return
    end
    -- Read Lightroom's keyword list once while holding catalog write access.
    -- Only the other statuses can be removed before checking the wanted one.
    local attached = {}
    for _, existing in ipairs(photo:getRawMetadata("keywords") or {}) do
        local id = existing.localIdentifier
        if id ~= nil then
            attached[id] = true
        end
    end
    for _, name in ipairs({ "ok", "review", "failed" }) do
        local keyword = keywords[name]
        if keyword and name ~= wanted and attached[keyword.localIdentifier] then
            CatalogActions.writeStep(stepPrefix .. " remove keyword " .. name, function()
                photo:removeKeyword(keyword)
            end)
        end
    end
    local keep = keywords[wanted]
    if keep and not attached[keep.localIdentifier] then
        CatalogActions.writeStep(stepPrefix .. " add keyword " .. wanted, function()
            photo:addKeyword(keep)
        end)
    end
end

function CatalogActions.findRootKeyword(catalog, name)
    for _, keyword in ipairs(catalog:getKeywords() or {}) do
        if keyword:getName() == name then
            return keyword
        end
    end

    return nil
end

-- Plugin status keywords are bookkeeping, not photo content, so they are
-- created with includeOnExport = false and never leak into exported files.
function CatalogActions.ensureRollPrepKeywordRoot(catalog)
    local existing = CatalogActions.findRootKeyword(catalog, "RollPrep")
    if existing then
        return existing
    end

    return catalog:createKeyword("RollPrep", {}, false, nil, false)
end

local function childKeywordsByName(root)
    local result = {}
    if not root then
        return result
    end

    for _, child in ipairs(root:getChildren() or {}) do
        result[child:getName()] = child
    end

    return result
end

function CatalogActions.ensureRollPrepKeywordChildren(catalog, root)
    if not root then
        return {}
    end

    local existing = childKeywordsByName(root)

    if not existing.OK then
        existing.OK = catalog:createKeyword("OK", {}, false, root, false)
    end
    if not existing["Needs Review"] then
        existing["Needs Review"] = catalog:createKeyword("Needs Review", {}, false, root, false)
    end
    if not existing.Failed then
        existing.Failed = catalog:createKeyword("Failed", {}, false, root, false)
    end

    return {
        ok = existing.OK,
        review = existing["Needs Review"],
        failed = existing.Failed,
    }
end

return CatalogActions
