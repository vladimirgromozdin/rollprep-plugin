local LrTasks = import "LrTasks"

local Windows = {}

-- LrTasks.execute uses cmd /c. Quotes protect spaces, parentheses and &,
-- but cmd can expand environment variables even inside quotes. Reject
-- these paths before launching. Scan filenames travel only in JSON.
local function quote(path)
    if type(path) ~= "string" or path == "" or path:find('["%%!%c]') then
        error("Unsupported character in the Windows plugin or temporary folder path.")
    end
    return '"' .. path .. '"'
end

function Windows.removeEmptyDirectory(path)
    -- No /s. A late export must make this operation fail.
    return LrTasks.execute("rmdir " .. quote(path) .. " 2>nul") == 0
end

function Windows.start(engine, manifest, response, log, count)
    local job = { cancelPath = response .. ".cancel" }
    if count then assert(type(count) == "number" and count > 0 and count == math.floor(count)) end
    -- cmd strips the outer pair. Keep every filename separately quoted.
    local command = '"' .. quote(engine) .. " " .. quote(manifest)
        .. (count and (" --follow " .. tostring(count)) or "")
        .. " --cancel-file " .. quote(job.cancelPath)
        .. " > " .. quote(response) .. " 2> " .. quote(log) .. '"'
    LrTasks.startAsyncTask(function()
        -- Wait for the process in this task only. The caller continues
        -- exporting or polling and never cleans up until execute returns.
        local ok, status = LrTasks.pcall(LrTasks.execute, command)
        job.exitStatus = ok and tonumber(status) or 127
    end)
    return job
end

function Windows.cancel(job)
    local marker = io.open(job.cancelPath, "wb")
    if marker then marker:close() end
end

return Windows
