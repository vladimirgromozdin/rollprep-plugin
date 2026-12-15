-- Exercise the user-facing menu without a catalog, network, or filesystem.
_PLUGIN = { path = assert(arg[1]) }
local info = dofile(_PLUGIN.path .. "/Info.lua")
for _, menu in ipairs({ info.LrLibraryMenuItems, info.LrExportMenuItems }) do
    assert(menu[1].file == "AutoCrop.lua")
    assert(menu[2] and menu[2].file == "Help.lua", "Help must be accessible without running Auto Crop")
end
local root = "https://github.com/vladimirgromozdin/rollprep-plugin"
assert(info.LrPluginInfoUrl == root)
local prefs, props, buttons, urls, requests, messages = {}, {}, {}, {}, {}, {}
local selected, summary
local factory = setmetatable({ control_spacing = function() return 5 end }, {
    __index = function(_, kind)
        return function(_, attributes)
            if kind == "push_button" then buttons[attributes.title] = attributes.action end
            if kind == "edit_field" then summary = attributes.value end
            return attributes
        end
    end,
})
local fakes = {
    LrBinding = { makePropertyTable = function() return props end },
    LrPrefs = { prefsForPlugin = function() return prefs end },
    LrFunctionContext = { callWithContext = function(_, fn) return fn({}) end },
    LrView = { osFactory = function() return factory end, bind = function(key) return key end },
    LrApplication = { versionTable = function() return { major = 15, minor = 4, revision = 1 } end },
    LrDialogs = {
        presentModalDialog = function(t) assert(t.contents) end,
        message = function(msg, detail) messages[#messages + 1] = msg .. detail end,
    },
    LrHttp = {
        get = function(url) requests[#requests + 1] = url return "", { status = 404 } end,
        openUrlInBrowser = function(url) urls[#urls + 1] = url end,
    },
    LrShell = { revealInShell = function(path) selected = path end },
    LrPathUtils = { getStandardFilePath = function() return "/private/location" end,
                    child = function(a,b) return a .. "/" .. b end },
    LrFileUtils = { createDirectory = function() end, exists = function() return "file" end },
    LrTasks = { pcall = pcall, startAsyncTask = function(fn) fn() end },
}
function import(name) return assert(fakes[name], name) end
io.open = function() return nil end
local Diagnostics = dofile(_PLUGIN.path .. "/Diagnostics.lua")
local function help() dofile(_PLUGIN.path .. "/Help.lua") end
help()
assert(summary:find("15.4.1", 1, true) and summary:find("first crop", 1, true), summary)
local version = table.concat({ info.VERSION.major, info.VERSION.minor, info.VERSION.revision }, ".")
io.open = function(path)
    if path == _PLUGIN.path .. "/BUILD.txt" then
        return { read = function() return version .. "-rc.2\n" end, close = function() end }
    end
end
help()
assert(summary:find(version .. "-rc.2", 1, true), summary)
io.open = function() return nil end
local stats = {
    outcome = "completed", stage = "catalog", selected = 7, cropped = 4, skipped = 1, kept = 1, failed = 1,
    source = "library", seconds = 0.547, reason = "private-name.raw", filename = "/private/location",
}
local options = { format = "6x6", target = "inside_image", saveDebug = true, other = "/private" }
Diagnostics.save(stats, options)
assert(prefs.lastRun and prefs.lastRun.selected == 7)
for key, value in pairs(prefs.lastRun) do
    assert(not tostring(value):find("private", 1, true), key)
end
help()
for _, piece in ipairs({ "7 selected", "6×6", "No border", "Library previews", "0.55", "4 cropped", "1 existing crop kept", "1 error" }) do
    assert(summary:find(piece, 1, true), summary)
end
assert(not summary:find("inside_image", 1, true) and not summary:find("(catalog)", 1, true))
local allKept = Diagnostics.text({ lastRun = { outcome = "unchanged", kept = 4, selected = 4 } }, info.VERSION)
assert(allKept:find("4 existing crops kept", 1, true), allKept)
local errorSummary = Diagnostics.text({lastRun = {stage = "previews",outcome = "error"}}, info.VERSION)
assert(errorSummary:find("preparing previews", 1, true) and not errorSummary:find("n/a", 1, true))
assert(#requests == 0 and #urls == 0 and #messages == 0 and not selected)
prefs.lastRun.format, prefs.lastRun.source, prefs.lastRun.cropped = "private", "private", "private"
prefs.lastRun.stage, prefs.lastRun.extra, prefs.lastRun.outcome = "/private", "private", "/private"
prefs.lastRun.seconds = math.huge
help()
assert(not summary:find("private") and not summary:find("inf"))
buttons["Check now"]()
assert(#requests == 1 and requests[1] == "https://api.github.com/repos/vladimirgromozdin/rollprep-plugin/releases/latest")
assert(props.updateStatus:find("public download") and prefs.checkForUpdates == nil)
buttons["View downloads"]()
buttons["Report a bug"]()
buttons["Give feedback"]()
assert(urls[1] == root .. "/releases" and urls[2] == root .. "/issues/new?template=bug_report.yml")
assert(urls[3] == root .. "/discussions")
buttons["How to install"]()
buttons["Troubleshooting"]()
assert(urls[4] == root .. "/blob/main/docs/install.md")
assert(urls[5] == root .. "/blob/main/docs/support.md")
io.open = function(_, mode)
    if mode == "a" then return { close = function() end } end
end
buttons["Show log in Finder"]()
assert(selected == "/private/location/RollPrep/RollPrep.log")
fakes.LrShell.revealInShell = function() error("unavailable") end
buttons["Show log in Finder"]()
assert(#messages == 1 and messages[1]:find("RollPrep.log", 1, true))
io.open = function() return nil end
help()
buttons["Show log in Finder"]()
assert(#messages == 2 and messages[2]:find("save a log", 1, true), "Do not link to an unwritable log")
local Logger = dofile(_PLUGIN.path .. "/Logger.lua")
io.open = function() error("log access denied") end
assert(pcall(Logger.write, "hello"), "Unavailable logs must never interrupt a crop")
WIN_ENV = true
buttons, messages = {}, {}
fakes.LrPathUtils.getStandardFilePath = function() return [[C:\Users\Sam\AppData\Roaming]] end
fakes.LrPathUtils.child = function(a,b) return a .. "\\" .. b end
io.open = function(_, mode)
    if mode == "a" then return { close = function() end } end
end
help()
assert(buttons["Show log in File Explorer"] and not buttons["Show log in Finder"])
buttons["Show log in File Explorer"]()
assert(messages[1]:find([[C:\Users\Sam\AppData\Roaming\RollPrep\RollPrep.log]],1,true))
assert(not messages[1]:find("Finder") and not messages[1]:find("⌘"))
fakes.LrPathUtils.getStandardFilePath = function() return "D:relative" end
assert(dofile(_PLUGIN.path .. "/Logger.lua").path() == nil)
print("Help menu, private diagnostics and log fallback tests passed")
