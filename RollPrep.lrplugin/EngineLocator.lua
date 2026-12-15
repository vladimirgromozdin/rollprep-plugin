local LrFileUtils = import "LrFileUtils"
local LrPathUtils = import "LrPathUtils"
local LrTasks = import "LrTasks"

local EngineLocator = {}

local function trim(value)
    return tostring(value or ""):gsub("^%s+", ""):gsub("%s+$", "")
end

local function readCommand(command)
    if not io or not io.popen then
        return nil
    end

    local ok, handle = pcall(function()
        return io.popen(command)
    end)
    if not ok or not handle then
        return nil
    end

    local output = handle:read("*a")
    handle:close()
    return trim(output)
end

local function detectedMachine()
    local machine = readCommand("/usr/bin/uname -m")
    if machine and machine ~= "" then
        return machine
    end
    machine = readCommand("uname -m")
    if machine and machine ~= "" then
        return machine
    end

    -- Some Lightroom runtimes disable io.popen. Both launchers exist
    -- in a release, so their presence alone cannot identify an Intel Mac.
    local protectedCall = LrTasks.pcall or pcall
    local ok, status = protectedCall(function()
        return LrTasks.execute('case "$(/usr/bin/uname -m)" in x86_64|amd64) exit 0 ;; *) exit 1 ;; esac')
    end)
    if ok and status == 0 then
        return "x86_64"
    end
    return nil
end

local function preferredSubdir(machine)
    local value = tostring(machine or ""):lower()
    if value == "arm64" or value == "aarch64" then
        return "mac-arm64"
    end
    if value == "x86_64" or value == "amd64" then
        return "mac-x64"
    end
    return nil
end

local function candidateSubdirs(machine)
    local preferred = preferredSubdir(machine)
    if preferred == "mac-x64" then
        return { "mac-x64", "mac-arm64" }
    end
    return { "mac-arm64", "mac-x64" }
end

function EngineLocator.checkedPaths(pluginPath, machine)
    if WIN_ENV then
        local bin = LrPathUtils.child(pluginPath, "bin")
        return { LrPathUtils.child(LrPathUtils.child(bin, "windows-x64"), "rollprep-engine.exe") }
    end
    local paths = {}
    for _, subdir in ipairs(candidateSubdirs(machine or detectedMachine())) do
        paths[#paths + 1] = LrPathUtils.child(
            LrPathUtils.child(
                LrPathUtils.child(pluginPath, "bin"),
                subdir
            ),
            "rollprep-engine"
        )
    end
    return paths
end

function EngineLocator.resolve(pluginPath, machine)
    local checkedPaths = EngineLocator.checkedPaths(pluginPath, machine)
    for _, path in ipairs(checkedPaths) do
        if LrFileUtils.exists(path) then
            return path
        end
    end

    error("RollPrep engine is missing; checked paths: " .. table.concat(checkedPaths, ", "))
end

return EngineLocator
