# Known limitations

## Scans and crops

- Give RollPrep one image per photo. It can't split a strip or a contact sheet. Use an explicit format for panoramas. Two half-frames in one scan stay together.
- Film with a faint boundary, a bowed edge or an incomplete frame may need a manual crop. A locked square can trim part of the picture if the holder covers the top or bottom. Compare all four corners in Develop.
- Preview size and compression can affect a crop. **Use Library previews when possible** can reuse untouched landscape masters. RollPrep requests fresh exports for a batch if a preview isn't suitable. A cold cache can make that first attempt slower. The old thumbnail preference is ignored.
- Different setups in one selection can confuse roll comparison. Turn off **Compare similar scans for consistent crops** or run the groups separately.

## Lightroom and desktop platforms

- The Windows x64 beta is unsigned and awaits [real Lightroom validation](mvp-test-workflow.md#windows-beta-field-test). No native Windows ARM build is available. If Windows blocks the detector, leave protection enabled and report the warning.
- Windows launches the local helper through Lightroom's command interface. Avoid `%` and `!` in the plugin and temporary folder paths. The original scan names stay out of the command. Windows beta updates are listed under **View downloads**.

- The Mac beta hasn't been notarized. The first crop can trigger an [approval prompt](install.md#when-macos-cant-verify-the-helper). A fresh copy may trigger it again.
- After an update, old menu items can stick around until you restart Lightroom. Check the installed path in Plug-in Manager.
- One run can create multiple undo steps. Replacing crops temporarily resets existing edits to the crop and angle. An interruption can leave an edit unrestored. Try a virtual copy first. [Undo and recovery](support.md#undo-and-recovery)
- Some review, debug or interrupted runs leave previews and diagnostics on disk. A later run leaves earlier folders alone. [Find local logs](support.md#logs-and-diagnostic-files)

## For contributors

The lightweight JSON module handles the plugin's data contract. It has limitations with escaped Unicode, null entries in arrays and non-finite numbers. Validate changes against both engines. Check coordinate transforms and locale-specific behavior in [Lightroom](mvp-test-workflow.md).
