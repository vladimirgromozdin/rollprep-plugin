# What's new

## [0.5.1-beta.1](https://github.com/vladimirgromozdin/rollprep-plugin/releases/tag/v0.5.1-beta.1) · December 15, 2026

The first Windows x64 beta is available for Intel and AMD PCs. It passed automated tests, but I haven't tried it in Lightroom Classic on Windows yet. [Try one virtual copy](docs/install.md#windows-x64-beta) and [tell me how it worked](https://github.com/vladimirgromozdin/rollprep-plugin/discussions). The Mac version is still 0.5.0.

- Windows uses the same crop engine as Mac. Press **R** to adjust the crop in Lightroom.
- You can cancel a batch and open the log folder in File Explorer.
- RollPrep reads crop settings correctly on computers that use a comma as the decimal separator.

## [0.5.0](https://github.com/vladimirgromozdin/rollprep-plugin/releases/tag/v0.5.0) · December 13, 2026

I published the source code and the first Mac beta.

- RollPrep crops 35mm, half-frame, and 120 scans. **Auto** can find a square frame even when part of the next shot is visible.
- RollPrep reuses Library previews when it can. It starts finding frames while Lightroom prepares the rest.
- RollPrep keeps existing crops by default. Check **RollPrep - Needs Review** for frames with unclear edges.
- Open **RollPrep Help & Updates** to check for updates or report a problem without sharing your scans.

[Download the ZIP and install it](docs/install.md). This build hasn't been notarized by Apple.
