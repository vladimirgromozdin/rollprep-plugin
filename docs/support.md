# Troubleshooting

Open **Library > Plug-in Extras > RollPrep Help & Updates…** to see your version, the last run, and the log. You can open Help even if you haven't selected a photo.

## Installation

| What you see | What to try |
| --- | --- |
| A folder of source files | Get the [Mac or Windows ZIP](https://rollprep.com/) and extract it. Look for **RollPrep.lrplugin**. |
| Windows can't start the crop engine | Check that [Extract All](install.md#windows-x64-beta) gave you `RollPrep.lrplugin\bin\windows-x64\rollprep-engine.exe`. Check the plugin and temporary folder paths for `%` and `!`. If Windows blocked the file, stop and report the warning. Keep protection on. |
| Missing menu, disabled plugin, or **No script by the name…** | Open **File > Plug-in Manager**. Check the folder location, enable RollPrep, and restart Lightroom Classic. |
| **Apple could not verify** on the first crop | Follow the [Mac approval steps](install.md#when-macos-cant-verify-the-helper). If Lightroom says **Finding the frame edges took too long** while you read the prompts, finish the steps and try the same photo again. |
| A warning about damage or malware, or a checksum mismatch | Stop. Don't approve the file. [Report it privately](../SECURITY.md). |
| Can't check for updates | Cropping still works offline. Check [Releases](https://github.com/vladimirgromozdin/rollprep-plugin/releases) in a browser. |

## Check a difficult crop

Press **R** in **Develop**. Check all four edges. If there's a bit of film or a sprocket hole in the crop, drag the edge inward. If part of the picture is missing from the original scan, rescan it with all four edges visible.

- **RollPrep skipped a thin negative.** Faint edges are hard to pick out. I'd crop that frame by hand. To try again, pick the exact **Film format** and turn off **Use Library previews when possible** so Lightroom makes fresh previews.
- **The crops vary across rolls.** If you switched cameras or holders, crop the rolls separately or turn off **Compare similar scans for consistent crops** in **Advanced options**.
- **A square crop cuts into the photo.** Turn off **Match the film shape (may trim more)** and check the corners.
- **RollPrep kept my old crop.** Choose **Photo > Create Virtual Copy**. Select only the copy, turn on **Replace existing crops**, and try again.
- **A cropped photo is in the review collection.** A crop can still need a closer look. With **Collect photos for review** on, click **Open review collection** to see **RollPrep - Needs Review**. It can include photos from earlier runs.
- **RollPrep can't read a file.** Check that the drive is connected and Lightroom can open the original in **Develop**.

## Undo and recovery

Open **Edit > Undo** and check the label before you undo anything. One batch can create several undo steps.

**Replace existing crops** resets the crop and angle before RollPrep finds new edges. It tries to restore edits it couldn't replace. A crash or forced quit can interrupt that step. Compare the photo with its **History** in **Develop** or your catalog backup. Use a virtual copy when trying a new crop.

## Logs and diagnostic files

Choose **Show log in Finder** or **Show log in File Explorer** to find `RollPrep.log`. Once it grows past 1 MiB, the next log entry moves the old file to `RollPrep.log.1`. Logs can include filenames and paths. If a batch stops early, needs review, or runs with debugging on, you may also find previews and crop outlines on disk. Keep them private.

When you [report a bug](https://github.com/vladimirgromozdin/rollprep-plugin/issues/new?template=bug_report.yml), include the settings you used and what happened. If a crop is off, say which edge. For a slow roll, include the frame count, time, and preview source. Check the summary in Help before sharing it. Leave out scans and logs.

You can also [ask a question on GitHub](https://github.com/vladimirgromozdin/rollprep-plugin/discussions).
