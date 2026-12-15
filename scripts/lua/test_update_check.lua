-- Unit tests for RollPrep.lrplugin/UpdateCheck.lua outside Lightroom.
--
-- Usage: lua5.1 scripts/lua/test_update_check.lua <path-to-RollPrep.lrplugin>
--
-- Stubs the Lightroom `import` global with fake LrHttp/LrTasks/LrFileUtils so
-- the module's pure helpers and its start() glue can run synchronously.

local pluginPath = arg and arg[1]
if not pluginPath then
    io.stderr:write("usage: test_update_check.lua <plugin-path>\n")
    os.exit(2)
end

_PLUGIN = { path = pluginPath }

local httpCalls = {}
local httpResponder = nil

local fakes = {
    LrHttp = {
        get = function(url, headers, timeout)
            httpCalls[#httpCalls + 1] = { url = url, headers = headers, timeout = timeout }
            return httpResponder(url, headers, timeout)
        end,
    },
    LrTasks = {
        startAsyncTask = function(fn)
            fn()
        end,
        pcall = pcall,
    },
    LrFileUtils = {
        createDirectory = function() end,
    },
    LrPathUtils = {
        child = function(a, b) return a .. "/" .. b end,
    },
}

function import(name)
    local fake = fakes[name]
    if not fake then
        error("unexpected import in UpdateCheck test: " .. tostring(name))
    end
    return fake
end

local UpdateCheck = dofile(pluginPath .. "/UpdateCheck.lua")
local logged = {}
UpdateCheck.log = function(message)
    logged[#logged + 1] = tostring(message)
end

local info = dofile(pluginPath .. "/Info.lua")
local V = info.VERSION
local currentString = string.format("%d.%d.%d", V.major, V.minor, V.revision)
local newerString = string.format("%d.%d.%d", V.major + 1, 0, 0)
local PAGE = "https://github.com/vladimirgromozdin/rollprep-plugin/releases/tag/"
-- Source trees and stable ZIPs have no prerelease suffix. A tagged beta
-- should offer a verified stable release with the same numeric version.
local buildFile = io.open(pluginPath .. "/BUILD.txt", "r")
local label = buildFile and buildFile:read("*l") or currentString
if buildFile then buildFile:close() end
local preview = label ~= currentString

local failures = 0
local passed = 0

local function check(name, condition, detail)
    if condition then
        passed = passed + 1
    else
        failures = failures + 1
        io.stderr:write("FAIL: " .. name .. (detail and (" -- " .. tostring(detail)) or "") .. "\n")
    end
end

local function case(name, fn)
    local ok, err = pcall(fn)
    if not ok then
        failures = failures + 1
        io.stderr:write("ERROR: " .. name .. " -- " .. tostring(err) .. "\n")
    end
end

local function releaseBody(tag, url)
    local name = "RollPrep-" .. tag:sub(2) .. "-mac.zip"
    local function asset(filename)
        return '{"state":"uploaded","size":1000,"name":"' .. filename .. '","digest":"sha256:' .. string.rep("a", 64) .. '"}'
    end
    return '{"tag_name":"' .. tag .. '","html_url":"' .. url .. '","draft":false,"prerelease":false,'
        .. '"assets":[' .. asset(name) .. ']}'
end

local function reset(responder)
    httpCalls = {}
    logged = {}
    httpResponder = responder or function()
        error("HTTP must not be called in this case")
    end
end

local function checkSameVersion(name, props)
    if preview then
        check(name .. ": stable available", props.updateAvailable == true)
        check(name .. ": stable notice", props.updateNotice:find("out of preview", 1, true))
        check(name .. ": stable URL", props.updateUrl == PAGE .. "v" .. currentString)
    else
        check(name .. ": hidden", props.updateAvailable == false)
        check(name .. ": notice cleared", props.updateNotice == "")
    end
end

-- constants ----------------------------------------------------------------

case("Windows checks verify their own archive", function()
    WIN_ENV = true
    local win = dofile(pluginPath .. "/UpdateCheck.lua")
    local tag = "v" .. newerString
    local mac = releaseBody(tag, PAGE .. tag)
    local body = mac:gsub("%-mac%.zip", "-windows-x64.zip")
    check("no Mac-only updates", not win.parseRelease(mac))
    check("recognizes Windows x64", win.parseRelease(body))
    check("checks the Windows digest", not win.parseRelease(body:gsub("sha256:", "missing:")))
    check("Mac ignores Windows-only release", not UpdateCheck.parseRelease(body))
    reset(function() return mac, { status = 200 } end)
    local props = {}
    win.checkNow(props, {})
    check("no Mac copy on Windows", props.updateStatus:find("Windows") and not props.updateAvailable, props.updateStatus)
    check("installed Windows label", win.currentVersion().preview == (preview and label or nil))
    local stable = "v" .. currentString
    local windows = releaseBody(stable, PAGE .. stable):gsub("%-mac%.zip", "-windows-x64.zip")
    reset(function() return windows, { status = 200 } end)
    win.checkNow(props, {})
    checkSameVersion("Windows same version", props)
    WIN_ENV = nil
end)

case("constants", function()
    check("API", UpdateCheck.API == "https://api.github.com/repos/vladimirgromozdin/rollprep-plugin/releases/latest")
    check("PAGE_PREFIX", UpdateCheck.PAGE_PREFIX == "https://github.com/vladimirgromozdin/rollprep-plugin/")
    check("INTERVAL", UpdateCheck.INTERVAL == 86400)
end)

-- parseVersion -------------------------------------------------------------

case("parseVersion", function()
    local p = UpdateCheck.parseVersion
    local t = p({ major = 0, minor = 4, revision = 0, build = 1 })
    check("table", t and t.major == 0 and t.minor == 4 and t.revision == 0)
    local a = p("v0.4.0")
    check("v-prefixed", a and a.major == 0 and a.minor == 4 and a.revision == 0)
    local b = p("0.10.3")
    check("bare", b and b.major == 0 and b.minor == 10 and b.revision == 3)
    local c = p("v0.4.0-rc.1")
    check("suffixed", c and c.major == 0 and c.minor == 4 and c.revision == 0)
    check("garbage", p("latest") == nil)
    check("empty", p("") == nil)
    check("partial", p("v1.2") == nil)
    check("nil", p(nil) == nil)
    check("number", p(5) == nil)
    check("table missing fields", p({ major = 1 }) == nil)
    check("leading junk", p("release-1.2.3") == nil)
end)

-- compare ------------------------------------------------------------------

case("compare", function()
    local c = UpdateCheck.compare
    check("numeric minor", c("0.10.0", "0.9.9") == 1)
    check("numeric minor reversed", c("0.9.9", "0.10.0") == -1)
    check("equal", c("v1.2.3", "1.2.3") == 0)
    check("major", c("2.0.0", "1.99.99") == 1)
    check("revision", c("1.2.3", "1.2.4") == -1)
    check("suffixed equals base", c("v0.4.0-rc.1", "0.4.0") == 0)
    check("table vs string", c({ major = 0, minor = 4, revision = 0 }, "v0.5.0") == -1)
    check("garbage is nil", c("nope", "1.0.0") == nil)
end)

-- isDue --------------------------------------------------------------------

case("isDue", function()
    local d = UpdateCheck.isDue
    check("never checked", d(1000000, nil, 86400) == true)
    check("recent", d(1000000, 1000000 - 100, 86400) == false)
    check("exactly interval", d(1000000, 1000000 - 86400, 86400) == true)
    check("stale", d(1000000, 1000000 - 90000, 86400) == true)
    check("clock went backwards", d(1000000, 1000000 + 5, 86400) == true)
    check("non-number last", d(1000000, "yesterday", 86400) == true)
end)

-- parseRelease -------------------------------------------------------------

case("parseRelease", function()
    local r = UpdateCheck.parseRelease
    local ok = r(releaseBody("v0.5.0", PAGE .. "v0.5.0"))
    check("valid", ok and ok.tag == "v0.5.0" and ok.url == PAGE .. "v0.5.0")
    check("malformed json", r("{not json") == nil)
    check("trailing garbage", r(releaseBody("v0.5.0", PAGE .. "v0.5.0") .. "x") == nil)
    check("missing tag", r('{"html_url":"' .. PAGE .. 'v1.0.0"}') == nil)
    check("numeric tag", r('{"tag_name":5,"html_url":"' .. PAGE .. 'v1.0.0"}') == nil)
    check("missing url", r('{"tag_name":"v1.0.0"}') == nil)
    check("foreign url", r(releaseBody("v9.0.0", "https://evil.example/rollprep/")) == nil)
    check("lookalike url", r(releaseBody("v9.0.0", "https://github.com/vladimirgromozdin/rollprep-plugin-evil/x")) == nil)
    check("array body", r("[1,2]") == nil)
    check("nil body", r(nil) == nil)
end)

-- noticeFor ----------------------------------------------------------------

case("noticeFor", function()
    local n = UpdateCheck.noticeFor
    local version = { major = 0, minor = 4, revision = 0, build = 1 }
    check("newer", n(version, "v0.5.0", PAGE .. "v0.5.0") == "RollPrep 0.5.0 is ready to download. You have 0.4.0.",
        n(version, "v0.5.0", PAGE .. "v0.5.0"))
    check("same", n(version, "v0.4.0", PAGE .. "v0.4.0") == nil)
    version.preview = true
    check("preview can upgrade to matching stable", n(version, "v0.4.0", PAGE .. "v0.4.0") ~= nil)
    version.preview = false
    check("older", n(version, "v0.3.9", PAGE .. "v0.3.9") == nil)
    check("garbage tag", n(version, "nightly", PAGE) == nil)
    check("nil tag", n(version, nil, nil) == nil)
    check("foreign url", n(version, "v0.5.0", "https://evil.example/") == nil)
end)

-- start: disabled ----------------------------------------------------------

case("start disabled", function()
    reset()
    local props = {
        checkForUpdates = false,
        updateAvailable = true,
        updateNotice = "stale",
        updateUrl = PAGE .. "v9.0.0",
    }
    local prefs = { updateLatestTag = "v" .. newerString, updateLatestUrl = PAGE .. "v" .. newerString }
    UpdateCheck.start(props, prefs)
    check("disabled: no http", #httpCalls == 0)
    check("disabled: hidden", props.updateAvailable == false)
    check("disabled: notice cleared", props.updateNotice == "")
    check("disabled: url cleared", props.updateUrl == nil)
    check("disabled: no timestamp", prefs.updateCheckedAt == nil)
end)

-- start: fresh cache -------------------------------------------------------

case("start fresh cache", function()
    reset()
    local props = { checkForUpdates = true }
    local prefs = {
        updateCheckedAt = os.time() - 60,
        updateLatestTag = "v" .. newerString,
        updateLatestUrl = PAGE .. "v" .. newerString,
    }
    UpdateCheck.start(props, prefs)
    check("cache: no http", #httpCalls == 0)
    check("cache: shown", props.updateAvailable == true)
    check("cache: notice", props.updateNotice == "RollPrep " .. newerString .. " is ready to download. You have " .. currentString .. ".",
        props.updateNotice)
    check("cache: url", props.updateUrl == PAGE .. "v" .. newerString)
end)

case("start fresh cache already current", function()
    reset()
    local props = { checkForUpdates = true, updateAvailable = true, updateNotice = "old" }
    local prefs = {
        updateCheckedAt = os.time() - 60,
        updateLatestTag = "v" .. currentString,
        updateLatestUrl = PAGE .. "v" .. currentString,
    }
    UpdateCheck.start(props, prefs)
    check("current cache: no http", #httpCalls == 0)
    checkSameVersion("current cache", props)
end)

-- start: due + newer -------------------------------------------------------

case("start due newer", function()
    reset(function()
        return releaseBody("v" .. newerString, PAGE .. "v" .. newerString), { status = 200 }
    end)
    local props = { checkForUpdates = true }
    local prefs = {}
    local before = os.time()
    UpdateCheck.start(props, prefs)
    check("newer: one request", #httpCalls == 1, #httpCalls)
    local call = httpCalls[1] or {}
    check("newer: api url", call.url == UpdateCheck.API)
    check("newer: timeout", call.timeout == 10)
    local fields = {}
    for _, header in ipairs(call.headers or {}) do
        fields[header.field] = header.value
    end
    check("newer: user agent", fields["User-Agent"] == "RollPrep-Lightroom/" .. currentString, fields["User-Agent"])
    check("newer: accept", fields["Accept"] == "application/vnd.github+json")
    check("newer: api version", fields["X-GitHub-Api-Version"] == "2022-11-28")
    check("newer: checked at", type(prefs.updateCheckedAt) == "number" and prefs.updateCheckedAt >= before)
    check("newer: tag saved", prefs.updateLatestTag == "v" .. newerString)
    check("newer: url saved", prefs.updateLatestUrl == PAGE .. "v" .. newerString)
    check("newer: shown", props.updateAvailable == true)
    check("newer: notice", props.updateNotice == "RollPrep " .. newerString .. " is ready to download. You have " .. currentString .. ".")
    check("newer: url", props.updateUrl == PAGE .. "v" .. newerString)
end)

-- start: due + same --------------------------------------------------------

case("start due same", function()
    reset(function()
        return releaseBody("v" .. currentString, PAGE .. "v" .. currentString), { status = 200 }
    end)
    local props = { checkForUpdates = true }
    local prefs = { updateCheckedAt = os.time() - 2 * 86400 }
    UpdateCheck.start(props, prefs)
    check("same: one request", #httpCalls == 1)
    checkSameVersion("same", props)
    check("same: tag saved", prefs.updateLatestTag == "v" .. currentString)
end)

-- start: failures ----------------------------------------------------------

case("start 403", function()
    reset(function()
        return '{"message":"API rate limit exceeded"}', { status = 403 }
    end)
    local props = { checkForUpdates = true }
    local prefs = {}
    UpdateCheck.start(props, prefs)
    check("403: one request", #httpCalls == 1)
    check("403: hidden", props.updateAvailable == false)
    check("403: checked at recorded", type(prefs.updateCheckedAt) == "number")
    check("403: no tag", prefs.updateLatestTag == nil)
end)

case("start 403 with release-shaped body", function()
    reset(function()
        return releaseBody("v" .. newerString, PAGE .. "v" .. newerString), { status = 500 }
    end)
    local props = { checkForUpdates = true }
    local prefs = {}
    UpdateCheck.start(props, prefs)
    check("500: not parsed", props.updateAvailable == false and prefs.updateLatestTag == nil)
end)

case("start nil body", function()
    reset(function()
        return nil, { error = { errorCode = "networkConnectionLost", name = "offline" } }
    end)
    local props = { checkForUpdates = true }
    local prefs = {}
    UpdateCheck.start(props, prefs)
    check("offline: one request", #httpCalls == 1)
    check("offline: hidden", props.updateAvailable == false)
    check("offline: checked at recorded", type(prefs.updateCheckedAt) == "number")
end)

case("start nil body keeps cached notice", function()
    reset(function()
        return nil, nil
    end)
    local props = { checkForUpdates = true }
    local prefs = {
        updateCheckedAt = os.time() - 2 * 86400,
        updateLatestTag = "v" .. newerString,
        updateLatestUrl = PAGE .. "v" .. newerString,
    }
    UpdateCheck.start(props, prefs)
    check("offline cache: shown", props.updateAvailable == true)
    check("offline cache: tag kept", prefs.updateLatestTag == "v" .. newerString)
end)

case("start malformed 200", function()
    reset(function()
        return "<html>oops</html>", { status = 200 }
    end)
    local props = { checkForUpdates = true }
    local prefs = {}
    local ok = pcall(UpdateCheck.start, props, prefs)
    check("malformed: no escape", ok)
    check("malformed: hidden", props.updateAvailable == false)
    check("malformed: checked at recorded", type(prefs.updateCheckedAt) == "number")
end)

case("start http throws", function()
    reset(function()
        error("socket exploded")
    end)
    local props = { checkForUpdates = true }
    local prefs = {}
    local ok, err = pcall(UpdateCheck.start, props, prefs)
    check("throw: nothing escapes", ok, err)
    check("throw: hidden", props.updateAvailable == false)
    check("throw: checked at recorded", type(prefs.updateCheckedAt) == "number")
    check("throw: logged", #logged >= 1)
end)

case("only completed releases from the project", function()
    local valid = releaseBody("v1.2.3", PAGE .. "v1.2.3")
    for _, field in ipairs({"draft", "prerelease"}) do
        local body = valid:gsub('"' .. field .. '":false', '"' .. field .. '":true')
        check("reject " .. field, not UpdateCheck.parseRelease(body))
    end
    for _, suffix in ipairs({"-beta.1", ".9", "garbage", "?next=foo", "/../../issues"}) do
        local t = "v1.2.3" .. suffix
        check("unofficial tag " .. suffix, not UpdateCheck.parseRelease(releaseBody(t, PAGE .. t)))
        check("unofficial cache " .. suffix, not UpdateCheck.noticeFor("0.1.0", t, PAGE .. t))
    end
    for _, page in ipairs({PAGE .. "v2.0.0", PAGE .. "v1.2.3/../other", UpdateCheck.PAGE_PREFIX .. "issues/1"}) do
        check("wrong link", not UpdateCheck.parseRelease(releaseBody("v1.2.3", page)))
        check("wrong cached link", not UpdateCheck.noticeFor("0.1.0", "v1.2.3", page))
    end
    for _, s in ipairs({"uploaded", "sha256", "mac.zip", "1000"}) do
        local body = valid:gsub(s, s == "1000" and "0" or "missing", 1)
        check("incomplete asset " .. s, not UpdateCheck.parseRelease(body))
    end
    for _, bad in ipairs({"", string.rep("a", 63), string.rep("a", 65), string.rep("x", 64)}) do
        check("reject invalid digest", not UpdateCheck.parseRelease((valid:gsub(string.rep("a", 64), bad))))
    end
    check("source-only release", not UpdateCheck.parseRelease((valid:gsub('%[.*%]', '[]'))))
    check("accept more assets", UpdateCheck.parseRelease((valid:gsub('%[{', '[{"name":"notes.txt"},{'))) ~= nil)
end)

case("manual check works even with automatic checks off", function()
    local tag = "v" .. newerString
    reset(function() return releaseBody(tag, PAGE .. tag), {status = 200} end)
    local prefs = {checkForUpdates = false, updateCheckedAt = os.time()}
    local props = {}
    UpdateCheck.checkNow(props, prefs)
    check("one explicit check", #httpCalls == 1 and not prefs.checkForUpdates)
    check("available", props.updateAvailable and props.updateUrl == PAGE .. tag)
    check("ready again", props.checking == false and props.updateStatus:find(newerString, 1, true))
    reset(function()
        return releaseBody("v" .. currentString, PAGE .. "v" .. currentString), {status = 200}
    end)
    UpdateCheck.checkNow(props, prefs)
    checkSameVersion("manual", props)
    check("current", props.updateStatus:find(preview and "out of preview" or "up to date", 1, true))
    reset(function() return nil, {status = 404} end)
    UpdateCheck.checkNow(props, prefs)
    check("no releases or private", props.updateStatus:find("public download", 1, true))
    reset(function() return nil, {status = 403} end)
    UpdateCheck.checkNow(props, prefs)
    check("rate limited", props.updateStatus:find("later", 1, true) and not props.checking)
    reset(function() error("private path must not be sent") end)
    UpdateCheck.checkNow(props, prefs)
    check("temporary failure", props.updateStatus:find("offline", 1, true) and not props.checking)
    check("no raw network errors", not table.concat(logged):find("private path", 1, true))
end)

case("rapid clicks only start one check", function()
    local orig, queue = fakes.LrTasks.startAsyncTask, {}
    fakes.LrTasks.startAsyncTask = function(fn) queue[#queue+1] = fn end
    local props, prefs = {}, {}
    reset(function() return "bad body", {status = 200} end)
    UpdateCheck.checkNow(props, prefs)
    UpdateCheck.checkNow(props, prefs)
    fakes.LrTasks.startAsyncTask = orig
    check("in flight", props.checking and #queue == 1)
    queue[1]()
    check("unexpected response", not props.checking and props.updateStatus:find("verify", 1, true))
end)

if failures > 0 then
    io.stderr:write(string.format("%d check(s) failed, %d passed\n", failures, passed))
    os.exit(1)
end

print(string.format("UpdateCheck Lua tests passed (%d checks)", passed))
