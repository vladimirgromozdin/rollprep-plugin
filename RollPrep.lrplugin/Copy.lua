-- Photographer-facing text for a crop run. Keep technical reasons and
-- exceptions in the local log. Never build user instructions from them.
local Copy = {}
Copy.logButton = WIN_ENV and "Show log in File Explorer" or "Show log in Finder"
local computer = WIN_ENV and "PC" or "Mac"

local function count(n, word)
    return tostring(n) .. " " .. word .. (n == 1 and "" or "s")
end

local reasons = {
    no_boundary = "Couldn’t find the frame edges",
    boundary_unverified = "An edge is faint or cut off",
    low_confidence = "The crop might cut into the photo",
    roll_outlier = "The frame looks different from the others",
    preview_missing = "No preview. Check that the original is available.",
    engine_error = "Couldn’t read this scan",
    orientation = "Couldn’t tell which way the scan faces",
    size = "Couldn’t read the size of the preview",
    invalid = "The crop didn’t fit the photo",
    missing = "Couldn’t match this preview to a photo",
}

function Copy.issue(name, reason)
    return { name = name:gsub("[\r\n]+", " "), reason = reason, text = reasons[reason] or "RollPrep couldn’t confirm this crop" }
end

function Copy.progress(caption, completed, total)
    if caption == "Stabilizing similar scans" then return "Comparing frames from this roll" end
    if caption == "Detection complete" then return "Finished checking frames" end
    if caption == "Starting detection" then return "Finding frame edges" end
    if completed > 0 and total > 1 and caption:find("^Detecting film frame ") then
        return "Checked " .. tostring(completed) .. " of " .. tostring(total) .. " frames"
    end
    return "Checking a preview"
end

local function heading(stats)
    if stats.kept == stats.selected then
        if stats.kept == 1 then return "Kept your existing crop" end
        return "Kept all " .. count(stats.kept, "existing crop")
    end
    if stats.cropped == 0 then return "No new crops" end
    if stats.cropped < stats.selected then
        return "Cropped " .. stats.cropped .. " of " .. count(stats.selected, "photo")
    end
    return stats.cropped == 1 and "Cropped 1 photo" or "Cropped all " .. count(stats.cropped, "photo")
end

-- Preserve the roll name and frame number in narrow Lightroom alerts.
-- Lua 5.1 counts bytes, so cut only between UTF-8 characters.
local function shortName(name)
    if #name <= 52 then return name end
    local chars = {}
    for c in name:gmatch("[^\128-\191][\128-\191]*") do chars[#chars + 1] = c end
    if #chars <= 52 then return name end
    return table.concat(chars, "", 1, 26) .. "…" .. table.concat(chars, "", #chars - 22)
end

local function addDetails(parts, errors, skipped, logAvailable)
    -- Fit the common case in one Lightroom alert, even for a long roll.
    local limit = 3
    local examples = {}
    for _, list in ipairs({ errors, skipped }) do
        for _, item in ipairs(list) do
            if #examples == limit then break end
            local name = logAvailable and shortName(item.name) or item.name
            examples[#examples + 1] = name .. " — " .. item.text
        end
    end
    local more = #errors + #skipped - #examples
    if more > 0 then
        examples[#examples + 1] = "…and " .. tostring(more) .. " more."
            .. (logAvailable and " See the full list in the RollPrep log." or "")
    end
    if #examples > 0 then parts[#parts + 1] = table.concat(examples, "\n") end
end

function Copy.result(stats, errors, skipped, offerReview, logAvailable)
    local parts, counts = {}, {}
    local timing
    if stats.seconds then
        local source = stats.source == "library" and "Library previews" or "Fresh previews"
        timing = string.format("%.2f s  ·  %s", stats.seconds, source)
    end
    if stats.selected == 1 and skipped[1] then
        local issue = skipped[1]
        local action = "RollPrep left the crop unchanged. Press R to crop by hand."
        if issue.reason == "no_boundary" or issue.reason == "boundary_unverified" then
            action = "RollPrep left the crop unchanged. Press R to crop by hand, or rescan with all four edges in view."
        end
        return issue.text, action .. (timing and "\n\n" .. timing or "")
    end
    if stats.selected == 1 and errors[1] then
        local action = "The crop is unchanged. Open the original in Develop, then try cropping it again."
            .. "\n\nStill stuck? Choose Report a bug in RollPrep Help & Updates."
        return errors[1].text, action .. (timing and "\n\n" .. timing or "")
    end
    if stats.kept > 0 and stats.kept < stats.selected then
        counts[#counts + 1] = "Kept " .. count(stats.kept, "existing crop") .. "."
    end
    if stats.skipped > 0 then
        counts[#counts + 1] = count(stats.skipped, "photo")
            .. (stats.skipped == 1 and " needs" or " need") .. " a closer look."
    end
    if stats.failed > 0 then
        counts[#counts + 1] = "Couldn’t process " .. count(stats.failed, "photo") .. "."
    end
    if #counts > 0 then parts[#parts + 1] = table.concat(counts, " ") end
    if stats.kept == stats.selected then
        parts[#parts + 1] = "Want to try a different crop? Choose Photo → Create Virtual Copy. Select the copy and turn on “Replace existing crops” in RollPrep."
    else
        addDetails(parts, errors, skipped, logAvailable)
        if stats.skipped > 0 and stats.failed > 0 then
            parts[#parts + 1] = "These crops are unchanged. For errors, check that the original opens in Develop."
                .. " For unclear edges, press R to crop by hand."
        elseif stats.skipped > 0 then
            local one = stats.skipped == 1
            local where = offerReview and "Open the review collection"
                or one and "Select this photo in Library" or "Select one of these photos in Library"
            local framing = one and "The crop is unchanged. " or "These crops are unchanged. "
            parts[#parts + 1] = framing .. where .. " and press R to crop by hand."
        elseif stats.failed == 1 then
            parts[#parts + 1] = "The crop is unchanged. Check that this photo opens in Develop and try again."
        elseif stats.failed > 1 then
            parts[#parts + 1] = "These crops are unchanged. Check that the originals open in Develop, then try each photo on its own."
        end
        if stats.cropped > 0 then
            local check = stats.target == "inside_image" and "Check all four edges before converting."
                or "Check the border on all four sides."
            parts[#parts + 1] = check .. (stats.skipped + stats.failed == 0 and " Press R to adjust a crop." or "")
        end
    end
    if timing then parts[#parts + 1] = timing end
    return heading(stats), table.concat(parts, "\n\n")
end

-- Actions must still make sense with no catalog changes, a partial write,
-- an unavailable log or an interrupted recovery.
local problems = {
    canceled = { "Cropping canceled", "No new crops were applied." },
    selection = { "RollPrep couldn’t check the selection", "Select one photo in Library and try again." },
    folder = { "RollPrep couldn’t set up a temporary folder", "Check that your computer has free space and try again." },
    reset = { "Lightroom couldn’t show the full scans", "Wait for Lightroom to finish other edits, then try again." },
    previews = { "Lightroom couldn’t prepare the previews", "Check that Lightroom can open the originals and try again." },
    allPreviews = { "Lightroom couldn’t make any previews", "Check that the drive with your originals is connected. Open one photo in Develop and try again." },
    mismatch = { "RollPrep couldn’t match the previews to your photos", "No new crops were applied. Select one photo in Library and try again." },
    launch = { "RollPrep couldn’t start cropping", WIN_ENV
        and "Extract the Windows ZIP into a permanent folder. Check that rollprep-engine.exe is present and the folder path has no % or ! characters. See How to install in RollPrep Help & Updates."
        or "Open RollPrep Help & Updates and choose How to install. Check that you added the Mac download in Plug-in Manager." },
    timeout = { "Finding the frame edges took too long", "Try again with fewer photos. Start with one to see if Lightroom can open it." },
    engine = { "RollPrep couldn’t finish checking the frames", "Try one photo on its own. If it happens again, choose Report a bug in RollPrep Help & Updates." },
    catalog = { "Lightroom couldn’t finish saving the changes", "Check the selected photos before trying again. Some edits may already be in the catalog." },
    labels = { "Lightroom couldn’t set a color label", "Check the crops first. You can turn off color labels in Advanced options and try again." },
    keywords = { "Lightroom couldn’t update the keywords", "Check the crops first. You can turn off Add RollPrep keywords and try again." },
    collection = { "Lightroom couldn’t update the review collection", "Check the selected photos in Library. In Collections, look for RollPrep - Needs Review before trying again." },
    openReview = { "Lightroom couldn’t open the review collection", "RollPrep finished checking your photos. In Library, open Collections and choose RollPrep - Needs Review." },
}

function Copy.problem(key, restored, stopped)
    local problem = problems[key] or problems.engine
    local title, action = problem[1], problem[2]
    local parts = {}
    if restored == false then
        parts[1] = "Some earlier crops may still be reset. Check them in Develop before making more edits. If a crop is missing, choose Edit → Undo one RollPrep step at a time. Stop when the crop is back."
        parts[2] = title .. "."
        title = "Check your previous crops now"
    elseif restored > 0 then
        parts[1] = restored == 1 and "Restored your previous crop."
            or "Restored " .. count(restored, "previous crop") .. "."
    end
    if stopped == false then
        parts[#parts + 1] = "RollPrep couldn’t confirm it stopped checking previews. "
            .. (key == "timeout" and "Wait before trying again with fewer photos." or "Wait before you try again.")
    elseif restored ~= false and (key ~= "canceled" or restored == 0) then
        parts[#parts + 1] = action
    end
    return title, table.concat(parts, "\n\n")
end

function Copy.files(folder, logAvailable, debugFolder)
    if debugFolder then return "\n\nFind your crop outlines here on this " .. computer .. "\n" .. debugFolder end
    if not folder then return "" end
    if logAvailable then
        return "\n\nRollPrep kept temporary files on this " .. computer .. ". For details, open Help & Updates → " .. Copy.logButton .. "."
    end
    return "\n\nRollPrep couldn’t save a log. The temporary files are here on this " .. computer .. "\n" .. folder
end

return Copy
