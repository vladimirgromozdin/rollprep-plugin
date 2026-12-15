# RollPrep

RollPrep is a free Lightroom Classic plugin for Mac and Windows. Select a roll of film and it crops and straightens each frame separately.

I started scanning about 60 rolls, mostly family photos, and realized how much I hate cropping every frame by hand. In my case [the frames don't line up](https://rollprep.com/guides/crop-film-scans-lightroom/#comparison), so I can't use the same crop for the whole roll.

| Download | Computer | Setup and checksums |
| --- | --- | --- |
| **[Mac 0.5.0](https://github.com/vladimirgromozdin/rollprep-plugin/releases/download/v0.5.0/RollPrep-0.5.0-mac.zip)** | Apple silicon and Intel | [Install](https://rollprep.com/install/#mac) · [Release notes](https://github.com/vladimirgromozdin/rollprep-plugin/releases/tag/v0.5.0) |
| **[Windows 0.5.1 beta 1](https://github.com/vladimirgromozdin/rollprep-plugin/releases/download/v0.5.1-beta.1/RollPrep-0.5.1-beta.1-windows-x64.zip)** | x64 (Intel or AMD) | [Install](https://rollprep.com/install/#windows) · [Release notes](https://github.com/vladimirgromozdin/rollprep-plugin/releases/tag/v0.5.1-beta.1) |

The cloud-based Lightroom app and mobile apps can't load the plugin. The Mac beta isn't notarized. [Help if your Mac blocks the first crop](docs/install.md#when-macos-cant-verify-the-helper)

**Trying it on Windows?** The unsigned beta passed automated tests with a simulated catalog. I don't have a Windows laptop to test it in Lightroom Classic. If you [try a virtual copy](docs/install.md#windows-x64-beta), [let me know how it went](https://github.com/vladimirgromozdin/rollprep-plugin/discussions). Keep scans and logs private.

## Try a roll

1. [Install RollPrep](docs/install.md). Leave the whole **RollPrep.lrplugin** folder in **Pictures** so Lightroom can find it.
2. Select three uncropped scans in **Library**. Use one exposure per file, with a little film visible around all four edges.
3. Choose **Library > Plug-in Extras > Auto Crop Film Scans…**
4. Start with **Auto** and **No border**. Leave **Replace existing crops** off and click **Crop 3 photos**.
5. Press **R** in **Develop** and check the edges. If the crops look good, run RollPrep on the rest of the roll.

RollPrep can miss very thin negatives. If you see **Open review collection**, click it to check the photos in **RollPrep - Needs Review**.

To turn the negatives into positives, use [Negative Lab Pro](https://rollprep.com/guides/crop-film-scans-lightroom/) or any other converter you like.

## Which film formats work?

| Film | Format |
| --- | --- |
| 35mm | Full frame and half-frame |
| 120 | 6×4.5, 6×6, 6×7, 6×8, and 6×9 |
| Panoramic | Choose XPan 65×24, 6×12, or 6×17 under **Film format** |

For an exact square, choose **6×6 (square)**, **No border**, and **Match the film shape (may trim more)**. Check the corners for lost detail.

Split strips and contact sheets into individual frames first. You can select several rolls at once. If you switched cameras or holders, open **Advanced options** and turn off **Compare similar scans for consistent crops**.

## What changes in Lightroom?

RollPrep uses temporary previews and saves the crops in your catalog. It leaves the original scans alone. Lightroom's own metadata settings still apply.

By default, RollPrep keeps existing crops and straightening. To try a different crop, choose **Photo > Create Virtual Copy** and select only the copy before turning on **Replace existing crops**.

Cropping works offline. Optional update checks send the plugin version to GitHub. Scans, filenames, and catalog details stay on your computer. [Privacy and security](SECURITY.md)

## Help and development

- [Install, update, or remove RollPrep](docs/install.md) · [Troubleshooting](docs/support.md) · [Known limitations](docs/known-issues.md) · [What's new](CHANGELOG.md)
- [Ask a question](https://github.com/vladimirgromozdin/rollprep-plugin/discussions) · [Report a bug](https://github.com/vladimirgromozdin/rollprep-plugin/issues/new?template=bug_report.yml) · [Suggest a feature](https://github.com/vladimirgromozdin/rollprep-plugin/issues/new?template=feature_request.yml)
- [Build from source](docs/development.md) · [Contribute](CONTRIBUTING.md) · [Release checklist](docs/release.md)

This is an independent project. Adobe and Negative Lab Pro have no affiliation with RollPrep. The code is available under the [MIT license](LICENSE). See [third-party notices](THIRD_PARTY_LICENSES) for the engine's dependencies.
