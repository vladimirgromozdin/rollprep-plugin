local LrApplication = import "LrApplication"
local LrDialogs = import "LrDialogs"
local LrFunctionContext = import "LrFunctionContext"

local CatalogActions = dofile(_PLUGIN.path .. "/CatalogActions.lua")
local Dialog = dofile(_PLUGIN.path .. "/Dialog.lua")
local Logger = dofile(_PLUGIN.path .. "/Logger.lua")
local Workflow = dofile(_PLUGIN.path .. "/Workflow.lua")

local function pluginVersionLabel()
    local ok, info = pcall(dofile, _PLUGIN.path .. "/Info.lua")
    local version = ok and type(info) == "table" and info.VERSION
    if type(version) ~= "table" then
        return "(unknown version)"
    end
    return string.format("v%s.%s.%s", tostring(version.major), tostring(version.minor), tostring(version.revision))
end

Logger.write("AutoCrop script loaded " .. pluginVersionLabel())

local function startCommand()
    LrFunctionContext.callWithContext("RollPrepAutoCropDialog", function(context)
        local catalog = LrApplication.activeCatalog()
        local photos = CatalogActions.selectedPhotos(catalog)

        if #photos == 0 then
            LrDialogs.message(
                "Choose the scans you want to crop",
                "Select one or more photos in Library, then choose Plug-in Extras → Auto Crop Film Scans again."
                    .. "\n\nNothing changed. Without a selection, Lightroom would include the whole filmstrip.",
                "info"
            )
            return
        end

        local options = Dialog.show(context, #photos)
        if not options then
            return
        end

        LrFunctionContext.postAsyncTaskWithContext("RollPrepAutoCropRun", function(runContext)
            Workflow.run(runContext, photos, options)
        end)
    end)
end

local started, startErr = pcall(startCommand)
if not started then
    Logger.write("AutoCrop startup failed:\n" .. tostring(startErr))
    LrDialogs.message(
        "RollPrep couldn’t start",
        "Restart Lightroom Classic and try again. If this keeps happening, open RollPrep Help & Updates and choose Report a bug.",
        "critical"
    )
end
