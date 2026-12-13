local LrBinding = import "LrBinding"
local LrDialogs = import "LrDialogs"
local LrHttp = import "LrHttp"
local LrPrefs = import "LrPrefs"
local LrView = import "LrView"

-- Loaded defensively: a broken update check must never block the dialog.
local updateCheckLoaded, UpdateCheck = pcall(dofile, _PLUGIN.path .. "/UpdateCheck.lua")

local Dialog = {}

-- Defaults for every option. Remembered values from a previous run override
-- the ones listed in REMEMBERED; per-run safety choices always start fresh.
local DEFAULTS = {
    format = "auto",
    target = "inside_image",
    insideCropMode = "auto",
    maskSafety = "nlp_safe",
    insideCropPercent = 1,
    insideCropPixels = 30,
    aspectLock = false,
    autoStraighten = true,
    fastPreviews = true,
    minConfidence = 0.65,
    stabilizeRoll = true,
    markOkLabel = false,
    markReviewLabel = false,
    markFailedLabel = false,
    addRollPrepKeywords = false,
    createReviewCollection = true,
    showAdvanced = false,
    replaceExistingCrops = false,
    saveDebug = false,
    checkForUpdates = false,
}

local REMEMBERED = {
    fastPreviews = true,
    format = true,
    target = true,
    insideCropMode = true,
    maskSafety = true,
    insideCropPercent = true,
    insideCropPixels = true,
    aspectLock = true,
    autoStraighten = true,
    minConfidence = true,
    stabilizeRoll = true,
    markOkLabel = true,
    markReviewLabel = true,
    markFailedLabel = true,
    addRollPrepKeywords = true,
    createReviewCollection = true,
    showAdvanced = true,
    checkForUpdates = true,
}

-- A single way back from custom cropping. Keep catalog and privacy choices
-- separate, even when the user has already changed them in this dialog.
local function restoreAutomaticCropping(props)
    for _, key in ipairs({
        "format", "target", "insideCropMode", "maskSafety", "insideCropPercent",
        "insideCropPixels", "aspectLock", "autoStraighten", "minConfidence", "stabilizeRoll",
    }) do
        props[key] = DEFAULTS[key]
    end
end

local function loadProps(context)
    local prefs = LrPrefs.prefsForPlugin()
    local props = LrBinding.makePropertyTable(context)
    for key, default in pairs(DEFAULTS) do
        local remembered = prefs[key]
        if REMEMBERED[key] and remembered ~= nil then
            props[key] = remembered
        else
            props[key] = default
        end
    end
    return props, prefs
end

-- Preferences written by older versions for options that no longer exist.
-- They are never read back and are cleared on the next successful run.
-- previewSource: the cached-thumbnail preview source was removed in 0.4.0
-- (see docs/known-issues.md), so a remembered thumbnail value must not survive.
local RETIRED_PREFS = { "previewSource" }

local function saveProps(props, prefs)
    for key, _ in pairs(DEFAULTS) do
        if REMEMBERED[key] then
            prefs[key] = props[key]
        end
    end
    for _, key in ipairs(RETIRED_PREFS) do
        if prefs[key] ~= nil then
            prefs[key] = nil
        end
    end
end

-- Update-check state lives outside DEFAULTS: the prefs cache
-- (updateCheckedAt/updateLatestTag/updateLatestUrl) is owned by UpdateCheck and
-- must never be overwritten by saveProps.
local function startUpdateCheck(props, prefs)
    props.updateAvailable = false
    props.updateNotice = ""
    props.updateUrl = nil
    if updateCheckLoaded and type(UpdateCheck) == "table" then
        pcall(UpdateCheck.start, props, prefs)
    end
end

local function labeledRow(f, label, control)
    return f:row {
        spacing = f:control_spacing(),
        f:static_text {
            title = label,
            width = 110,
        },
        control,
    }
end

-- These hints follow the current choices, including remembered settings.
-- Never overwrite a saved custom trim when a different border is selected.
local function watchOptions(props)
    local function refresh()
        props.canTrim = props.target == "inside_image"
        props.usePixels = props.canTrim and props.insideCropMode == "pixels"
        props.usePercent = props.canTrim and props.insideCropMode == "percent"
        props.canClean = props.usePixels or props.usePercent
        if props.updateAvailable then
            props.intro = props.updateNotice
        elseif props.format == "6x6" and props.canTrim then
            props.intro = props.aspectLock and "RollPrep will aim for a square crop inside each frame."
                or "Want square crops?\nIn Advanced options, turn on Match the film shape."
        elseif not props.canTrim then
            props.intro = "Border widths are approximate.\nFor conversion, try No border first."
        elseif props.format ~= "auto" then
            props.intro = "Use one film format per batch.\nRollPrep skips frames with unclear edges."
        else
            props.intro = "Try Auto and No border before converting.\nRollPrep skips frames with unclear edges."
        end
        props.replaceHint = props.replaceExistingCrops
            and "This clears crops and straightening first.\nTry it on virtual copies to keep your edits."
            or "RollPrep keeps your existing crops and straightening."
        props.trimHint = not props.canTrim and "Choose No border to trim or match the film shape."
            or props.canClean and "Extra trim removes more of the film edge if needed."
            or "Automatic trim follows the edges of each frame."
    end
    for _, key in ipairs({ "target", "format", "aspectLock", "insideCropMode",
        "replaceExistingCrops", "updateAvailable", "updateNotice" }) do
        props:addObserver(key, refresh)
    end
    refresh()
end

local function advancedOptions(f, props)
    local cropOptions = f:column {
        spacing = f:control_spacing(),
        labeledRow(f, "Trim edges", f:popup_menu {
            value = LrView.bind("insideCropMode"),
            enabled = LrView.bind("canTrim"),
            tooltip = "Choose how far to crop inside each edge. Automatic works well for most negatives.",
            items = {
                { title = "Automatic", value = "auto" },
                { title = "By pixels", value = "pixels" },
                { title = "By percentage", value = "percent" },
            },
        }),
        labeledRow(f, "Percentage", f:popup_menu {
            value = LrView.bind("insideCropPercent"),
            enabled = LrView.bind("usePercent"),
            tooltip = "Trim this percentage of the frame from each side.",
            items = {
                { title = "1%", value = 1 },
                { title = "2%", value = 2 },
                { title = "3%", value = 3 },
                { title = "4%", value = 4 },
                { title = "5%", value = 5 },
            },
        }),
        labeledRow(f, "Preview pixels", f:edit_field {
            value = LrView.bind("insideCropPixels"),
            enabled = LrView.bind("usePixels"),
            tooltip = "Trim this many pixels from each side of the preview. The crop scales to fit your original.",
            width_in_chars = 6,
        }),
        labeledRow(f, "Extra trim", f:popup_menu {
            value = LrView.bind("maskSafety"),
            enabled = LrView.bind("canClean"),
            tooltip = "If you still see clear film or the holder, try More. Choose Off to keep more of the image.",
            items = {
                { title = "Off", value = "minimal" },
                { title = "Standard", value = "nlp_safe" },
                { title = "More", value = "aggressive" },
            },
        }),
        f:static_text {
            title = LrView.bind("trimHint"),
            width_in_chars = 34,
            height_in_lines = 2,
        },
        f:checkbox {
            title = "Match the film shape (may trim more)",
            enabled = LrView.bind("canTrim"),
            tooltip = "For square crops, choose 6×6 and No border. Matching the shape can cut off detail.",
            value = LrView.bind("aspectLock"),
        },
        f:checkbox {
            title = "Straighten tilted frames",
            value = LrView.bind("autoStraighten"),
        },
        labeledRow(f, "When unsure", f:popup_menu {
            value = LrView.bind("minConfidence"),
            tooltip = "Skip more photos to check tricky frames yourself. If you try more crops, check the edges carefully.",
            items = {
                { title = "Balanced", value = 0.65 },
                { title = "Skip more photos", value = 0.75 },
                { title = "Try more crops", value = 0.55 },
            },
        }),
        f:checkbox {
            title = "Compare similar scans for consistent crops",
            tooltip = "Turn this off if you used different scanning setups.",
            value = LrView.bind("stabilizeRoll"),
        },
        f:push_button {
            title = "Reset crop settings",
            tooltip = "Go back to Auto and No border. Your photos, review options and update preferences stay as they are.",
            action = function() restoreAutomaticCropping(props) end,
        },
    }

    local catalogOptions = f:column {
        spacing = f:control_spacing(),
        f:checkbox {
            title = "Use Library previews when possible",
            tooltip = "Speed up unedited RAWs and JPEGs. Turn this off to have Lightroom make fresh previews.",
            value = LrView.bind("fastPreviews"),
        },
        f:checkbox {
            title = "Collect photos for review",
            tooltip = "Find tricky frames and errors in RollPrep - Needs Review. Keeping an existing crop won’t add it to the collection.",
            value = LrView.bind("createReviewCollection"),
        },
        f:static_text { title = "These colors replace existing labels." },
        f:checkbox {
            title = "Mark cropped photos green",
            value = LrView.bind("markOkLabel"),
        },
        f:checkbox {
            title = "Mark uncertain frames yellow",
            value = LrView.bind("markReviewLabel"),
        },
        f:checkbox {
            title = "Mark errors red",
            value = LrView.bind("markFailedLabel"),
        },
        f:checkbox {
            title = "Add RollPrep keywords",
            tooltip = "Organize photos by crop result. RollPrep creates these keywords with export turned off.",
            value = LrView.bind("addRollPrepKeywords"),
        },
        f:checkbox {
            title = "Save previews with crop outlines",
            tooltip = "For troubleshooting this time only. The folder can contain private photos and filenames.",
            value = LrView.bind("saveDebug"),
        },
        f:checkbox {
            title = "Check GitHub for updates daily",
            tooltip = "Check when you open this dialog, at most once a day. You choose when to install an update.",
            value = LrView.bind("checkForUpdates"),
        },
    }

    return f:group_box {
        title = "Advanced options",
        fill_horizontal = 1,
        f:row {
            spacing = f:control_spacing(),
            cropOptions,
            catalogOptions,
        },
    }
end

local function buildContents(f, props)
    local intro = f:row {
        spacing = f:control_spacing(),
        f:static_text {
            title = LrView.bind("intro"),
            width_in_chars = 35,
            height_in_lines = 2,
        },
        f:push_button {
            title = "View downloads",
            visible = LrView.bind("updateAvailable"),
            action = function()
                local url = props.updateUrl
                if type(url) == "string" and url ~= "" then
                    LrHttp.openUrlInBrowser(url)
                end
            end,
        },
    }

    return f:column {
        bind_to_object = props,
        spacing = f:control_spacing(),
        intro,
        labeledRow(f, "Film format", f:popup_menu {
            value = LrView.bind("format"),
            tooltip = "Choose 6×6 for a square roll. For a panorama, pick its format from the list.",
            items = {
                { title = "Auto", value = "auto" },
                { title = "35mm", value = "35mm" },
                { title = "Half-frame", value = "half_frame" },
                { title = "6×4.5", value = "6x4.5" },
                { title = "6×6 (square)", value = "6x6" },
                { title = "6×7", value = "6x7" },
                { title = "6×8", value = "6x8" },
                { title = "6×9", value = "6x9" },
                { title = "XPan 65×24", value = "65x24" },
                { title = "6×12", value = "6x12" },
                { title = "6×17", value = "6x17" },
            },
        }),
        labeledRow(f, "Border", f:popup_menu {
            value = LrView.bind("target"),
            tooltip = "No border crops inside the image. Border widths are approximate. You can widen a crop after conversion.",
            items = {
                { title = "No border", value = "inside_image" },
                { title = "Keep a thin border", value = "thin_border" },
                { title = "Keep a wider border", value = "rebate" },
            },
        }),
        f:checkbox {
            title = "Replace existing crops",
            tooltip = "To keep your edits, try this on a virtual copy. A crash during cropping can leave the old crop reset.",
            value = LrView.bind("replaceExistingCrops"),
        },
        f:static_text {
            title = LrView.bind("replaceHint"),
            width_in_chars = 46,
            height_in_lines = 2,
        },
        props.showAdvanced and advancedOptions(f, props) or nil,
    }
end

function Dialog.show(context, count)
    local props, prefs = loadProps(context)
    watchOptions(props)
    startUpdateCheck(props, prefs)
    local f = LrView.osFactory()

    -- Lightroom reserves space for hidden groups. Rebuild only the views,
    -- keeping one set of choices and one update check for the whole dialog.
    local result
    repeat
        result = LrDialogs.presentModalDialog {
            title = "RollPrep · Crop film scans",
            contents = buildContents(f, props),
            actionVerb = count == 1 and "Crop photo" or "Crop " .. tostring(count) .. " photos",
            otherVerb = props.showAdvanced and "Fewer options" or "Advanced options",
        }
        if result == "other" then props.showAdvanced = not props.showAdvanced end
    until result ~= "other"

    if result == "ok" then
        saveProps(props, prefs)
        return {
            saveDebug = props.saveDebug == true,
            -- The normal workflow only consumes the crop and review reason.
            -- Keep the larger candidate payload for inspecting debug runs.
            saveCandidates = props.saveDebug == true,
            autoStraighten = props.autoStraighten,
            minConfidence = props.minConfidence,
            markOkLabel = props.markOkLabel,
            markReviewLabel = props.markReviewLabel,
            markFailedLabel = props.markFailedLabel,
            addRollPrepKeywords = props.addRollPrepKeywords,
            createReviewCollection = props.createReviewCollection,
            format = props.format,
            target = props.target,
            maskSafety = props.maskSafety,
            aspectLock = props.aspectLock,
            insideCropMode = props.insideCropMode,
            insideCropPercent = props.insideCropPercent,
            insideCropPixels = props.insideCropPixels,
            stabilizeRoll = props.stabilizeRoll,
            fastPreviews = props.fastPreviews,
            previewSource = "export",
            replaceExistingCrops = props.replaceExistingCrops,
        }
    end

    return nil
end

return Dialog
