local LrBinding = import "LrBinding"
local LrDialogs = import "LrDialogs"
local LrFunctionContext = import "LrFunctionContext"
local LrHttp = import "LrHttp"
local LrPrefs = import "LrPrefs"
local LrShell = import "LrShell"
local LrView = import "LrView"

local Diagnostics = dofile(_PLUGIN.path .. "/Diagnostics.lua")
local Logger = dofile(_PLUGIN.path .. "/Logger.lua")
local UpdateCheck = dofile(_PLUGIN.path .. "/UpdateCheck.lua")
local root = UpdateCheck.PAGE_PREFIX

local function revealLog()
    local path = Logger.path()
    if not path then
        LrDialogs.message("RollPrep couldn’t save a log", "Check that your Mac has free space and restart Lightroom. You can still report a bug with the summary in Help.", "info")
    elseif not pcall(LrShell.revealInShell, path) then
        LrDialogs.message("Finder couldn’t show the log", "In Finder, press ⇧⌘G and paste this path. Keep the log private.\n\n" .. path, "info")
    end
end

-- This command also works with no photos selected. Opening Help never
-- contacts GitHub. All support links are fixed and have no report data.
LrFunctionContext.callWithContext("RollPrepHelp", function(context)
    local f = LrView.osFactory()
    local props = LrBinding.makePropertyTable(context)
    local prefs = LrPrefs.prefsForPlugin()
    props.updateStatus = "Check for a new version on GitHub. You decide when to download and install it."

    local function link(title, path)
        return f:push_button {
            title = title,
            action = function() LrHttp.openUrlInBrowser(root .. path) end,
        }
    end

    local contents = f:column {
        bind_to_object = props,
        spacing = f:control_spacing(),
        f:static_text { title = LrView.bind("updateStatus"), width_in_chars = 52, height_in_lines = 2 },
        f:row {
            spacing = f:control_spacing(),
            f:push_button {
                title = "Check now",
                action = function() UpdateCheck.checkNow(props, prefs) end,
            },
            link("View downloads", "releases"),
            link("How to install", "blob/main/docs/install.md"),
        },
        f:static_text { title = "Reporting a problem? You can include this summary.", font = "<system/bold>" },
        f:static_text { title = "Click inside the box. Press ⌘A to select everything, then ⌘C to copy." },
        f:edit_field { value = Diagnostics.text(prefs, UpdateCheck.currentVersion()), width_in_chars = 54, height_in_lines = 5 },
        f:static_text { title = "GitHub posts may be public. Keep photos, file paths and logs private." },
        f:row {
            spacing = f:control_spacing(),
            link("Report a bug", "issues/new?template=bug_report.yml"),
            link("Give feedback", "discussions"),
            link("Troubleshooting", "blob/main/docs/support.md"),
        },
        f:row {
            spacing = f:control_spacing(),
            f:push_button { title = "Show log in Finder", action = revealLog },
            f:static_text { title = "The log stays on your Mac and may include filenames." },
        },
    }
    LrDialogs.presentModalDialog {
        title = "RollPrep Help & Updates", contents = contents, actionVerb = "Done", cancelVerb = "< exclude >",
    }
end)
