return {
    LrSdkVersion = 6.0,
    LrSdkMinimumVersion = 6.0,

    LrToolkitIdentifier = "com.rollprep.lightroom",
    LrPluginName = "RollPrep (beta)",

    LrPluginInfoUrl = "https://github.com/vladimirgromozdin/rollprep-plugin",

    LrExportMenuItems = {
        {
            title = "Auto Crop Film Scans...",
            file = "AutoCrop.lua",
        },
        {
            title = "RollPrep Help & Updates...",
            file = "Help.lua",
        },
    },

    LrLibraryMenuItems = {
        {
            title = "Auto Crop Film Scans...",
            file = "AutoCrop.lua",
        },
        {
            title = "RollPrep Help & Updates...",
            file = "Help.lua",
        },
    },

    VERSION = { major = 0, minor = 5, revision = 0, build = 1 },
}
