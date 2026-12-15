# Known limitations

## Scans and crops

- **One exposure per file.** RollPrep can't split strips or contact sheets. Two half-frames in one scan stay together. For panoramas, choose the exact **Film format**.
- **Thin negatives and bowed film.** If the edge is faint, curved, or missing, you may need to crop by hand. A square crop can cut into the photo when the holder covers part of it. Press **R** in **Develop** to check all four edges.
- **Previews.** Size and compression can affect a crop. With **Use Library previews when possible** on, RollPrep can reuse previews for unedited landscape RAW and JPEG originals. If one doesn't qualify, Lightroom makes fresh previews for the batch. The first run can take longer. The old thumbnail setting has no effect.
- **Multiple cameras or holders.** Crop each group separately or turn off **Compare similar scans for consistent crops**.

## Lightroom and desktop platforms

- **Windows x64.** The first beta is unsigned. It passed automated tests with a simulated catalog. I haven't tried it in Lightroom Classic on Windows yet. [Try one photo in a test catalog](mvp-test-workflow.md#windows-beta-field-test). There's no native Windows ARM build. If Windows blocks the crop engine, stop and leave protection on.
- **Windows folder names.** The plugin and temporary folder paths can't contain `%` or `!`. This restriction doesn't apply to scan filenames. Find Windows betas under **View downloads**.
- **Mac.** The beta isn't notarized. macOS can [ask for approval on the first crop](install.md#when-macos-cant-verify-the-helper). It may ask again if you download another copy.
- **Updates.** If you still see old menu items, check the installed folder in **Plug-in Manager** and restart Lightroom Classic.
- **Undo.** A batch can take several steps to undo. Replacing crops resets existing crops and angles first. A crash can interrupt recovery. Try a virtual copy and keep a catalog backup. [Undo and recovery](support.md#undo-and-recovery)
- **Local files.** Some runs leave previews and diagnostics on disk. A later run won't clean up older folders. [Find local logs](support.md#logs-and-diagnostic-files)

## For contributors

The lightweight JSON module has limitations with escaped Unicode, null entries in arrays, and non-finite numbers. Validate changes against both engines. Check coordinate transforms and locale-specific behavior in [Lightroom](mvp-test-workflow.md).
