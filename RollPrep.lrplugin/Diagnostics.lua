-- The shareable summary never reads logs or photos. Only retain these
-- enumerated settings and aggregate numbers, and filter again on display.
local Diagnostics = {}

local choices = {
    outcome = { "completed", "canceled", "error", "unchanged" },
    stage = { "selection", "reset", "previews", "engine", "catalog" },
    source = { "library", "export" },
    format = { "auto", "35mm", "half_frame", "6x4.5", "6x6", "6x7", "6x8", "6x9", "65x24", "6x12", "6x17" },
    target = { "inside_image", "thin_border", "rebate" },
}

local function clean(stats, options)
    local safe = {}
    for key, allowed in pairs(choices) do
        local value = stats[key] or options[key]
        for _, name in ipairs(allowed) do
            if value == name then safe[key] = name end
        end
    end
    for _, key in ipairs({ "selected", "cropped", "skipped", "kept", "failed", "seconds" }) do
        local value = stats[key]
        if type(value) == "number" and value >= 0 and value <= 10000000 then
            safe[key] = key == "seconds" and value or math.floor(value)
        end
    end
    return safe
end

function Diagnostics.save(stats, options)
    local LrPrefs = import "LrPrefs"
    local prefs = LrPrefs.prefsForPlugin()
    prefs.lastRun = clean(stats, options)
end

local function version(value)
    if type(value) ~= "table" then return "unknown" end
    local numbers = {}
    for _, name in ipairs({ "major", "minor", "revision" }) do
        local n = tonumber(value[name] or (name == "revision" and 0))
        if not n or not (n >= 0 and n < 10000 and n == math.floor(n)) then return "unknown" end
        numbers[#numbers + 1] = tostring(n)
    end
    return table.concat(numbers, ".")
end

-- Translate only allowlisted values. A saved run may come from another
-- catalog or an older version, so omit anything that isn't available.
local stageNames = {
    selection = "checking photos",
    reset = "resetting crops",
    previews = "preparing previews",
    engine = "finding frame edges",
    catalog = "updating Lightroom",
}
local outcomes = {
    canceled = "Canceled", error = "Stopped", completed = "Finished", unchanged = "No new crops",
}
local formats = { auto = "Auto", half_frame = "Half-frame", ["65x24"] = "XPan 65×24" }
local borders = { inside_image = "No border", thin_border = "Thin border", rebate = "Wider border" }
local sources = { library = "Library previews", export = "Fresh previews" }

function Diagnostics.text(prefs, installed)
    local LrApplication = import "LrApplication"
    local ok, host = pcall(LrApplication.versionTable)
    local label = installed and installed.preview or version(installed)
    local lines = { "RollPrep " .. label .. "  ·  Lightroom Classic " .. version(ok and host) }
    local last = prefs.lastRun
    local run = clean(type(last) == "table" and last or {}, {})
    if run.outcome then
        local status = outcomes[run.outcome]
        if (run.outcome == "error" or run.outcome == "canceled") and stageNames[run.stage] then
            status = status .. " while " .. stageNames[run.stage]
        end
        local duration = run.seconds and string.format(" in %.2f s", run.seconds) or ""
        lines[#lines + 1] = "Last run  ·  " .. status .. duration
        local settings = {}
        if run.format then settings[#settings + 1] = formats[run.format] or run.format:gsub("x", "×") end
        if run.target then settings[#settings + 1] = borders[run.target] end
        if run.source then settings[#settings + 1] = sources[run.source] end
        if #settings > 0 then lines[#lines + 1] = table.concat(settings, "  ·  ") end
        local counts = {}
        for _, key in ipairs({ "selected", "cropped", "skipped", "kept", "failed" }) do
            local n = run[key]
            if n and n > 0 then
                local word = key
                if key == "failed" then word = n == 1 and "error" or "errors" end
                if key == "kept" then word = n == 1 and "existing crop kept" or "existing crops kept" end
                counts[#counts + 1] = tostring(n) .. " " .. word
            end
        end
        if #counts > 0 then lines[#lines + 1] = table.concat(counts, ", ") end
    else
        lines[#lines + 1] = "After your first crop, you’ll see a summary here."
    end
    return table.concat(lines, "\n")
end

return Diagnostics
