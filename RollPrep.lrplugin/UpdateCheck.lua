local LrHttp = import "LrHttp"
local LrTasks = import "LrTasks"

local Json = dofile(_PLUGIN.path .. "/Json.lua")

-- Opt-in daily checks and explicit requests share one read-only endpoint.
-- The crop dialog only shows verified notices. Help also shows failures.
local UpdateCheck = {}

local API = "https://api.github.com/repos/vladimirgromozdin/rollprep-plugin/releases/latest"
local PAGE_PREFIX = "https://github.com/vladimirgromozdin/rollprep-plugin/"
local INTERVAL = 86400
local ZIP_SUFFIX = WIN_ENV and "-windows-x64.zip" or "-mac.zip"

UpdateCheck.API = API
UpdateCheck.PAGE_PREFIX = PAGE_PREFIX
UpdateCheck.INTERVAL = INTERVAL

-- Replaceable for tests; loads the logger lazily so a logging problem can
-- never break the dialog.
function UpdateCheck.log(message)
    local ok, Logger = pcall(dofile, _PLUGIN.path .. "/Logger.lua")
    if ok and Logger and Logger.write then
        pcall(Logger.write, "UpdateCheck: " .. tostring(message))
    end
end

-- Accepts the Info.lua VERSION table or a tag such as "v0.4.0",
-- "0.4.0" or "v0.4.0-rc.1". Returns { major, minor, revision } or nil.
function UpdateCheck.parseVersion(value)
    if type(value) == "table" then
        local major = tonumber(value.major)
        local minor = tonumber(value.minor)
        local revision = tonumber(value.revision or 0)
        if not major or not minor or not revision then
            return nil
        end
        return { major = major, minor = minor, revision = revision }
    end
    if type(value) ~= "string" then
        return nil
    end
    local major, minor, revision = value:match("^v?(%d+)%.(%d+)%.(%d+)")
    if not major then
        return nil
    end
    return { major = tonumber(major), minor = tonumber(minor), revision = tonumber(revision) }
end

local function versionString(version)
    return tostring(version.major) .. "." .. tostring(version.minor) .. "." .. tostring(version.revision)
end

-- -1, 0 or 1 comparing a to b numerically; nil if either is unparseable.
function UpdateCheck.compare(a, b)
    local left = UpdateCheck.parseVersion(a)
    local right = UpdateCheck.parseVersion(b)
    if not left or not right then
        return nil
    end
    for _, key in ipairs({ "major", "minor", "revision" }) do
        if left[key] < right[key] then
            return -1
        end
        if left[key] > right[key] then
            return 1
        end
    end
    return 0
end

function UpdateCheck.isDue(now, lastCheckedAt, interval)
    if type(lastCheckedAt) ~= "number" then
        return true
    end
    if lastCheckedAt > now then
        return true
    end
    return now - lastCheckedAt >= interval
end

local function isReleasePage(tag, url)
    if type(tag) ~= "string" or not tag:match("^v%d+%.%d+%.%d+$") then return false end
    local version = UpdateCheck.parseVersion(tag)
    return version and tag == "v" .. versionString(version)
        and url == PAGE_PREFIX .. "releases/tag/" .. tag
end

-- Returns { tag, url } from a GitHub "latest release" response body, or nil.
function UpdateCheck.parseRelease(body)
    if type(body) ~= "string" or #body > 1024 * 1024 then
        return nil
    end
    local ok, decoded = pcall(Json.decode, body)
    if not ok or type(decoded) ~= "table" then
        return nil
    end
    if decoded.draft ~= false or decoded.prerelease ~= false
        or not isReleasePage(decoded.tag_name, decoded.html_url)
        or type(decoded.assets) ~= "table" then
        return nil
    end
    -- A new tag can be visible while GitHub is still uploading the files.
    local name = "RollPrep-" .. decoded.tag_name:sub(2) .. ZIP_SUFFIX
    for _, asset in ipairs(decoded.assets) do
        -- GitHub supplies a SHA-256 digest on the ZIP itself. The notice
        -- checks availability only. It never downloads or executes a file.
        if type(asset) == "table" and asset.name == name and asset.state == "uploaded"
            and type(asset.size) == "number" and asset.size > 0
            and type(asset.digest) == "string" and #asset.digest == 71
            and asset.digest:match("^sha256:%x+$") then
            return { tag = decoded.tag_name, url = decoded.html_url }
        end
    end
    return nil
end

function UpdateCheck.noticeFor(versionTable, tag, url)
    if not isReleasePage(tag, url) then
        return nil
    end
    local current = UpdateCheck.parseVersion(versionTable)
    local latest = UpdateCheck.parseVersion(tag)
    if not current or not latest then
        return nil
    end
    local comparison = UpdateCheck.compare(latest, current)
    if comparison == 0 and type(versionTable) == "table" and versionTable.preview then
        return "RollPrep " .. versionString(latest) .. " is out of preview. Choose View downloads to get it."
    end
    if comparison ~= 1 then
        return nil
    end
    return "RollPrep " .. versionString(latest) .. " is ready to download. You have " .. versionString(current) .. "."
end

local function packageLabel()
    local file = io.open(_PLUGIN.path .. "/BUILD.txt", "r")
    if not file then return nil end
    local label = file:read(100)
    file:close()
    return label and label:match("^(%d+%.%d+%.%d+%-%w[%w%.%-]*)%s*$")
end

function UpdateCheck.currentVersion()
    local ok, info = pcall(dofile, _PLUGIN.path .. "/Info.lua")
    if ok and type(info) == "table" and type(info.VERSION) == "table" then
        local read, label = pcall(packageLabel)
        if read and label and UpdateCheck.compare(label, info.VERSION) == 0 then
            info.VERSION.preview = label
        end
        return info.VERSION
    end
    return nil
end

local function clearNotice(props)
    props.updateAvailable = false
    props.updateNotice = ""
    props.updateUrl = nil
end

local function applyNotice(props, version, tag, url)
    local notice = UpdateCheck.noticeFor(version, tag, url)
    if notice then
        props.updateNotice = notice
        props.updateUrl = url
        props.updateAvailable = true
    else
        clearNotice(props)
    end
end

local function requestHeaders(version)
    local parsed = UpdateCheck.parseVersion(version)
    local agentVersion = parsed and versionString(parsed) or "unknown"
    return {
        { field = "User-Agent", value = "RollPrep-Lightroom/" .. agentVersion },
        { field = "Accept", value = "application/vnd.github+json" },
        { field = "X-GitHub-Api-Version", value = "2022-11-28" },
    }
end

local unavailable = "RollPrep couldn’t reach GitHub. You can keep cropping offline and check again later."

local function fetchLatest(props, prefs, version)
    local protectedCall = LrTasks.pcall or pcall
    -- Recorded before the request so offline or rate-limited runs back off
    -- for a full interval instead of retrying on every dialog open.
    prefs.updateCheckedAt = os.time()

    local headers = requestHeaders(version)
    local ok, body, response = protectedCall(LrHttp.get, API, headers, 10)
    if not ok then
        UpdateCheck.log("request failed")
        return unavailable
    end

    local status = type(response) == "table" and response.status or nil
    if body == nil or status ~= 200 then
        UpdateCheck.log("no release info (status " .. tostring(tonumber(status) or "unknown") .. ")")
        if status == 404 then
            return "There’s no public download available right now. You can keep cropping."
        elseif status == 403 or status == 429 then
            return "GitHub is limiting update checks. Try again later. You can keep cropping."
        end
        return unavailable
    end

    local release = UpdateCheck.parseRelease(body)
    if not release then
        UpdateCheck.log("unrecognized release response")
        if WIN_ENV then
            return "No verified Windows download in the latest standard release. Choose View downloads to check for Windows betas."
        end
        return "RollPrep couldn’t verify the Mac download. Try again later or choose View downloads."
    end

    prefs.updateLatestTag = release.tag
    prefs.updateLatestUrl = release.url
    applyNotice(props, version, release.tag, release.url)
    if props.updateAvailable then return props.updateNotice end
    local comparison = UpdateCheck.compare(version, release.tag)
    if comparison == 0 then return "RollPrep is up to date." end
    if comparison == 1 then return "Your version is newer than the latest public download. You’re all set." end
    return "RollPrep couldn’t read your version. Choose View downloads to check the latest one."
end

local function request(props, prefs, version)
    if props.checking then return end
    props.checking = true
    props.updateStatus = "Looking for a new version on GitHub…"
    local function finish(ok, message)
        props.checking = false
        props.updateStatus = ok and message or unavailable
        if not ok then UpdateCheck.log("check failed") end
    end
    local scheduled = pcall(LrTasks.startAsyncTask, function()
        local protectedCall = LrTasks.pcall or pcall
        local ok, message = protectedCall(fetchLatest, props, prefs, version)
        -- The user can close Help before the network response arrives.
        pcall(finish, ok, message)
    end)
    if not scheduled then finish(false) end
end

function UpdateCheck.checkNow(props, prefs)
    if props.checking then return end
    clearNotice(props)
    request(props, prefs, UpdateCheck.currentVersion())
end

-- Shows any cached notice immediately, then refreshes it in the background
-- at most once per INTERVAL. Never raises.
function UpdateCheck.start(props, prefs)
    if not props.checkForUpdates then
        clearNotice(props)
        return
    end

    local version = UpdateCheck.currentVersion()
    applyNotice(props, version, prefs.updateLatestTag, prefs.updateLatestUrl)

    if not UpdateCheck.isDue(os.time(), prefs.updateCheckedAt, INTERVAL) then
        return
    end

    request(props, prefs, version)
end

return UpdateCheck
