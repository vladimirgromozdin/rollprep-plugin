-- Run the Windows branch of the Lightroom adapter on any Lua 5.1 host.
WIN_ENV = true
_PLUGIN = { path = assert(arg[1]) }
local folder = [[C:\Pictures\Prints & Scans (1)\RollPrep.lrplugin]]
local work = [[C:\Users\Renée Page\AppData\Local\Temp\RollPrep-123]]
local function child(root, name) return root .. "\\" .. name end
local exe = child(folder, [[bin\windows-x64\rollprep-engine.exe]])
local manifest = child(work, "manifest.json")
local response = child(work, "response.json")
local log = child(work, "engine.log")
local progress = child(work, "progress.json")
local files = { [exe] = true }
local commands, queue = {}, {}
local cancel, started = false, false
local function tick()
    if queue[1] then table.remove(queue, 1)() end
end
local tasks = {
    pcall = pcall, sleep = tick,
    startAsyncTask = function(fn) queue[#queue+1] = fn end,
    execute = function(command)
        commands[#commands+1] = command
        started = true
        if files[response .. ".cancel"] then return 130 end
        files[response] = '{"version":1,"results":[{"id":"1","status":"ok"}]}'
        return 0
    end,
}
local sdk = {
    LrFileUtils = {
        exists = function(path) if files[path] then return "file" end end,
        createDirectory = function() return true end,
    },
    LrPathUtils = { child = child, getStandardFilePath = function() return nil end },
    LrTasks = tasks,
}
function import(name) return assert(sdk[name], name) end
io.popen = function() error("must not probe uname or launch a POSIX shell") end
io.open = function(path, mode)
    if mode == "wb" or mode == "ab" then
        if mode == "wb" then files[path] = "" end
        return {
            write = function(_, content) files[path] = files[path] .. content return true end,
            close = function() return true end,
        }
    end
    if not files[path] then return nil end
    return {read = function() return files[path] end, close = function() end}
end
local locator = dofile(_PLUGIN.path .. "/EngineLocator.lua")
local paths = locator.checkedPaths(folder)
assert(#commands == 0 and #paths == 1 and paths[1] == exe, "Windows must resolve only the native EXE")
local Runner = dofile(_PLUGIN.path .. "/EngineRunner.lua")
local Manifest = dofile(_PLUGIN.path .. "/Manifest.lua")
local Json = dofile(_PLUGIN.path .. "/Json.lua")
local Windows = dofile(_PLUGIN.path .. "/Windows.lua")
local Copy = dofile(_PLUGIN.path .. "/Copy.lua")
local Catalog = dofile(_PLUGIN.path .. "/CatalogActions.lua")
local rendered
sdk.LrExportSession = function(settings)
    assert(settings.exportSettings.LR_export_destinationPathPrefix == child(work, "incoming"))
    return {renditions = function()
        return ipairs({{photo={}, waitForRender=function() return true, rendered end}})
    end}
end
local Exporter = dofile(_PLUGIN.path .. "/PreviewExporter.lua")
_PLUGIN.path = folder
assert(Runner.native() == exe)
files[exe] = nil
assert(Runner.native() == nil, "no Mac launcher fallback")
files[exe] = true

local entry = { id = "1", path = child(work, "film.jpg") }
Manifest.start(manifest, { format = "auto" }, entry)
Manifest.append(manifest, { id = "2", path = child(work, "film2.jpg") })
Manifest.finish(manifest)
assert(files[manifest]:find(',"photos":[\n', 1, true))
assert(Json.decode(files[manifest]).photos[1].path == entry.path)
local scope = {
    isCanceled = function() return cancel end,
    setCaption = function() end, setPortionComplete = function() end,
}
local function run(options)
    return Runner.run(manifest, response, log, progress, scope, 0, 100, options)
end
local job = assert(Runner.follow(exe, manifest, response, log, 2))
assert(not started, "launch must not block export")
local result = assert(run({running=job, expected={entry}}))
assert(result.results[1].status == "ok")
local function command(follow)
    return '""' .. exe .. '" "' .. manifest .. '"' .. follow
        .. ' --cancel-file "' .. response .. '.cancel" > "' .. response .. '" 2> "' .. log .. '""'
end
assert(commands[1] == command(" --follow 2"), commands[1])
assert(run({libraryPreviews=true, expected={entry}}))
assert(commands[2] == command(""), commands[2])
assert(#commands == 2)

-- Cancel after the process has launched. Poll until the *same* task returns.
local active
local function duringDetection()
    assert(files[response .. ".cancel"], "cancel marker missing")
    active.exitStatus = 130
end
tasks.startAsyncTask = function() queue[1] = duringDetection end
active = assert(Runner.follow(exe, manifest, response, log, 2))
cancel = true
local value, _, problem, stopped = run({running=active})
assert(not value and problem == "canceled" and stopped)
assert(#commands == 2, "never kill by name or by PID")
assert(Runner.stop(active))
cancel = false
tasks.startAsyncTask = function() error("host refused") end
value, _, problem = run()
assert(not value and problem == "launch")
tasks.startAsyncTask = function(fn) fn() end
for _, bad in ipairs({'q" & echo unsafe', "line\nbreak", "%APPDATA%", "!TEMP!"}) do
    local unsafe = child(folder, bad)
    assert(not Runner.follow(unsafe, manifest, response, log, 2))
end
assert(#commands == 2)
files[response .. ".cancel"] = nil
assert(Windows.removeEmptyDirectory(work))
assert(commands[3] == 'rmdir "' .. work .. '" 2>nul')
local incoming = child(work, "incoming")
sdk.LrPathUtils.extension = function(path) return path:match("%.([%w]+)$") end
local source
sdk.LrFileUtils.move = function(from, to)
    source = from
    files[to] = true
    return true
end
local target = child(work, "preview-1.jpg")
local function claim(path)
    rendered, source, files[target] = path, nil, nil
    local entries = Exporter.render({}, {{}}, work, scope)
    return entries[1].path
end
local jpg = child(incoming, "B&W 100%.jpg")
assert(claim(jpg) == target and source == jpg, "native Windows export path")
assert(claim(jpg:gsub("\\", "/"):gsub("^C:", "c:")) == target and source == jpg)
for _, bad in ipairs({[[..\outside.jpg]], [[nested\other.jpg]], "image.jpg:stream", ".", "..", "nul\0.jpg", "file.jpg."}) do
    assert(claim(child(incoming, bad)) == "" and not source, bad)
end
assert(claim(child(incoming .. "-other", "foreign.jpg")) == "" and not source)
local photo = {getRawMetadata=function() return jpg end}
assert(Catalog.photoDisplayName(photo) == "B&W 100%.jpg")
local _, advice = Copy.problem("launch", 0, true)
assert(advice:find("Windows") and not advice:find("Mac"))
assert(Copy.files(work, true):find("File Explorer"))
assert(not Copy.files(work, nil, work):find("Mac"))

-- Simulate a decimal-comma Windows installation on every CI machine.
-- Do not change Lightroom's process-wide locale.
local stringify, parse = tostring, tonumber
tostring = function(value)
    if type(value) == "number" then return (stringify(value):gsub("%.", ",")) end
    return stringify(value)
end
tonumber = function(value, base)
    if type(value) == "string" and not base then
        if value:find("%.") then return nil end
        return parse((value:gsub(",", ".")))
    end
    return parse(value, base)
end
assert(Json.encode({ minConfidence=0.65 }) == '{"minConfidence":0.65}', "manifest must have decimal points")
assert(Json.decode('{"left":0.173,"angleDegrees":-1.6e-1}').left == 0.173)
assert(Json.decode('{"angleDegrees":-1.6e-1}').angleDegrees == -0.16)
tostring, tonumber = stringify, parse
print("Windows launcher, asynchronous status, cancellation and binary manifest passed")
