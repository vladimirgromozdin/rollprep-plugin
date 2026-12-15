# Manual Lightroom checks

Use a test catalog, a local copy of each scan and a catalog backup. Keep the originals out of the test. Record versions, settings and a short description of what you saw. Don't attach raw files or logs to public issues.

## Windows beta field test

1. On a Windows x64 PC, [extract the Windows ZIP](install.md#windows-x64-beta) into a local path with spaces. Record the Windows version, processor type, Lightroom Classic version and build from **RollPrep Help & Updates**. Note any warnings. Leave security protection on.
2. In Plug-in Manager, confirm **Installed and running**. In Library, make a virtual copy of an uncropped negative. Select only the copy. Run **Auto Crop Film Scans…** with **Auto** and **No border**. Leave **Replace existing crops** off. In Develop press **R** to check all four edges and that the crop is editable. Check the original separately.
3. If that works, try a few copies together. Include a hand crop that should stay unchanged. Compare fresh exports with eligible unedited masters using Library previews. Check the counts and the review collection. Try a canceled batch only on disposable copies.
4. Open **Show log in File Explorer**. Confirm that debug overlays show the preview underneath the outlines, including in a path with spaces or accents. Check a decimal-comma locale. Try the Help links and check that **View downloads** includes the Windows beta.
5. [Send feedback](https://github.com/vladimirgromozdin/rollprep-plugin/discussions) or [report a problem](https://github.com/vladimirgromozdin/rollprep-plugin/issues/new?template=bug_report.yml). Include the versions and the first step that failed, or confirm the first crop and batch worked. Review the short summary before sharing. Omit filenames and paths.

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
