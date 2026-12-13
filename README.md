# RollPrep

Crop a roll of film in Lightroom Classic on your Mac. RollPrep finds each frame, straightens it and saves an editable Lightroom crop. Your negatives stay negative. You can convert them later with any tool you like.

**[Download the Mac ZIP](https://github.com/vladimirgromozdin/rollprep-plugin/releases/download/v0.5.0/RollPrep-0.5.0-mac.zip)** · [Install with screenshots](https://rollprep.com/install/) · [Release notes and checksum](https://github.com/vladimirgromozdin/rollprep-plugin/releases/tag/v0.5.0)

RollPrep is free and open source. This Mac beta runs on Apple silicon and Intel. You need **Lightroom Classic**. The cloud Lightroom app, mobile and Windows aren't supported. The Mac build hasn't been notarized by Apple. [What to do if macOS blocks the first crop](docs/install.md#when-macos-cant-verify-the-helper).

## Try a roll

1. Unzip the download. Move **RollPrep.lrplugin** to **Pictures**. In Lightroom Classic choose **File → Plug-in Manager → Add** and select it.
2. Select your scans in Library, one exposure per photo. Choose **Library → Plug-in Extras → Auto Crop Film Scans…**.
3. Start with **Auto** and **No border**. Leave **Replace existing crops** off. Click **Crop photo** or **Crop 12 photos** if you selected 12.
4. Check the edges in Develop. Press **R** to adjust any crop. Open **RollPrep - Needs Review** to see frames that need a closer look.

You can select several rolls at once. For different holders or cameras, turn off **Compare similar scans for consistent crops** under **Advanced options**.

| Film | Format |
| --- | --- |
| 35mm | Full frame and half-frame |
| 120 | 6×4.5, 6×6, 6×7, 6×8 and 6×9 |
| Panoramic | Choose XPan 65×24, 6×12 or 6×17 explicitly |

Leave enough film around all four edges for the detector to see. It can miss faint boundaries and it won't split a contact sheet. For square rolls, choose **6×6 (square)**. To keep the shape exact, try **No border** and **Match the film shape (may trim more)**.

## What changes in Lightroom?

RollPrep uses temporary previews on your Mac. It writes crop settings in the catalog and can collect frames for review. It doesn't overwrite the original scan. Lightroom's own metadata settings still apply. Existing crops and straightening are protected by default. Try a virtual copy before replacing important edits.

Cropping works offline. Optional update checks contact GitHub with the plugin version. Scans, filenames and catalog details stay on your Mac. [Privacy and security](SECURITY.md)

## Help and development

- [Install, update or remove RollPrep](docs/install.md) · [Troubleshooting](docs/support.md) · [Known limitations](docs/known-issues.md) · [What's new](CHANGELOG.md)
- [Ask a question](https://github.com/vladimirgromozdin/rollprep-plugin/discussions) · [Report a bug](https://github.com/vladimirgromozdin/rollprep-plugin/issues/new?template=bug_report.yml) · [Suggest a feature](https://github.com/vladimirgromozdin/rollprep-plugin/issues/new?template=feature_request.yml)
- [Build from source](docs/development.md) · [Contribute](CONTRIBUTING.md) · [Release checklist](docs/release.md)

This is an independent project. Adobe and Negative Lab Pro have no affiliation with RollPrep. The code is available under the [MIT license](LICENSE). See [third-party notices](THIRD_PARTY_LICENSES) for the engine's dependencies.
