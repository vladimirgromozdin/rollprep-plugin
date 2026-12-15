# Troubleshooting

Open **Library → Plug-in Extras → RollPrep Help & Updates…** even when you haven't selected a photo. It shows the version, a summary of the last run and a button to reveal the local log.

## Installation

| What you see | Next step |
| --- | --- |
| A folder of source files | Download the **Mac** or **Windows x64** ZIP from [rollprep.com](https://rollprep.com/) or [Releases](https://github.com/vladimirgromozdin/rollprep-plugin/releases). Extract it to get one **RollPrep.lrplugin**. |
| Windows can't start the detector | Check the [Windows steps](install.md#windows-x64-beta). Confirm **Extract All** produced a folder containing `bin\windows-x64\rollprep-engine.exe`. Check the plugin and temporary paths for `%` or `!`. If security software blocked the file, stop and report the warning. Keep protection enabled. |
| No menu, a disabled plugin or “No script by the name…” | Check the plugin location in **File → Plug-in Manager**. Add the right folder, enable the plugin and restart Lightroom Classic. |
| “Apple could not verify” or “Finding the frame edges took too long” during approval | Follow the [Mac approval steps](install.md#when-macos-cant-verify-the-helper). Lightroom can time out while you read the prompts. Run the crop again after approval. |
| A warning about damage or malware, or a checksum mismatch | Stop. Do not approve the file. [Report it privately](../SECURITY.md). |
| Can't check for updates | Cropping works offline. Check [Releases](https://github.com/vladimirgromozdin/rollprep-plugin/releases) in a browser. |

## Check a difficult crop

- Press **R** in Develop and look at all four edges. Clear film, a sprocket hole or a second exposure can affect conversion. Drag the handles to fix a crop. If part of the frame is missing from the scan, try rescanning with all four edges visible.
- Try **Photo → Create Virtual Copy**. Select just the copy. If it already has a crop, enable **Replace existing crops** for the test. Choose the exact format. A square crop can cost some image area.
- For inconsistent scans, turn off **Compare similar scans for consistent crops**. For faint edges, try turning off **Use Library previews when possible**. Lightroom will export fresh previews. A slight change in size or compression can affect detection.
- **Open review collection** takes you to **RollPrep - Needs Review** when **Collect photos for review** is on. This collection can include earlier runs. A photo can need review even if it has a crop.
- If RollPrep can't read a file, check that its drive is connected and that Lightroom can open the original.

## Undo and recovery

**Replace existing crops** resets previous crops and straightening before detection. RollPrep tries to restore anything it couldn't replace. A crash or forced quit can interrupt this. Keep a catalog backup and try a virtual copy first.

If an edit is wrong, stop and check **Edit → Undo**. One run can create several steps. Check each label before undoing. If Lightroom crashed after a reset, compare against Develop history or your catalog backup.

## Logs and diagnostic files

**Show log in Finder** or **Show log in File Explorer** opens the folder containing `RollPrep.log`. If it grows past 1 MiB, a later write rotates it to `RollPrep.log.1`. Logs can include filenames and paths. Review, interrupted or debug runs can retain JPEG previews, manifests, crop outlines and result files. Keep them private.

For [bug reports](https://github.com/vladimirgromozdin/rollprep-plugin/issues/new?template=bug_report.yml), say what happened and which setting you used. If a crop is off, describe the affected edge. For a slow roll, include the frame count, time and preview source. You can paste the short summary from Help after reviewing it. Leave out scans and full logs. [Ask a question](https://github.com/vladimirgromozdin/rollprep-plugin/discussions)
