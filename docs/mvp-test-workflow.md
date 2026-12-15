# Manual Lightroom checks

Use a test catalog, a local copy of each scan and a catalog backup. Keep the originals out of the test. Record versions, settings and a short description of what you saw. Don't attach raw files or logs to public issues.

## Windows beta field test

If you have time for one check, I'd like to know whether Lightroom loads the plugin and crops one photo on your PC.

1. [Install the Windows x64 beta](install.md#windows-x64-beta) in a local folder with spaces in its name. If Windows blocks it, stop and leave your security settings in place.
2. In **Plug-in Manager**, check for **Installed and running**. [Try one virtual copy](install.md#try-one-negative) in a test catalog.
3. Press **R** in **Develop**. Check all four edges and drag one handle to confirm you can adjust the crop. Check that the original still looks the same.
4. [Tell me how it went](https://github.com/vladimirgromozdin/rollprep-plugin/discussions) or [report a problem](https://github.com/vladimirgromozdin/rollprep-plugin/issues/new?template=bug_report.yml). Include your Windows version, processor, Lightroom Classic version, and build from **RollPrep Help & Updates**. If a step failed, say which one. Leave out scans, filenames, paths, and logs.

### Extra checks for a release

- Try a few copies together. Include one you've already cropped and confirm that RollPrep leaves it alone. Compare fresh exports with Library previews on unedited originals in the test catalog. Check the counts and the review collection.
- Cancel a batch of disposable copies. Check which edits Lightroom kept.
- Choose **Show log in File Explorer**. Check that the debug outlines appear over the preview, including when the path contains spaces or accents.
- Try a system that uses a decimal comma. Open the Help links and confirm that **View downloads** lists the Windows beta.

## Orientation and crop geometry

1. Pick a negative with an asymmetric detail near a corner and a slightly tilted frame. Use a fresh virtual copy for each rotation and flip. Cover all four quarter turns, then repeat them with a horizontal flip.
2. Run **Auto Crop Film Scans…** with **No border** and straightening enabled. Press **R** in Develop. Confirm that the same corner is retained in each orientation. The crop must stay inside the exposed area and the straightening must follow the actual film edge.
3. Compare the rendered result with the scan at 1:1. Record any clipping, clear film, holder, or adjacent exposure. For a square negative, test with the shape lock on and off.
4. Repeat on a set of unedited masters and compare Library previews with fresh exports. Check both the source and elapsed time in the result. Inspect the first and last image in each group.

## Plugin robustness

- Leave **Replace existing crops** off and confirm a hand crop survives. On a disposable copy, enable replacement and check the undo steps. Try a canceled batch and review any reported restoration failures.
- Try a scan with an incomplete edge and one that Lightroom can't read. Check the counts and review collection. Confirm that unrelated images haven't changed.
- Verify that the run works offline. A clean run should remove its own temporary images. A debug run should keep its outlines. **Show log** should find the log in Finder or File Explorer or explain why it isn't available.
- With a decimal-comma locale, check straightening, decimal trim and a manual format. The engines must still receive valid JSON.
- Run the [install and upgrade checks](install.md) after packaging. Try **Check now** and all the Help links. Keep daily checks off unless testing them specifically.

See [known limitations](known-issues.md) and [automated checks](development.md).
