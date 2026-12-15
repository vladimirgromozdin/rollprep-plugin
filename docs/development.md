# Build and test

The plugin targets Lightroom Classic on Mac and Windows x64. The full shell suite runs on macOS and Linux. The Windows job tests the engine, adapter and extracted plugin on Windows. Tests use synthetic frames and stubbed Lightroom APIs. They don't need a catalog, personal photos or Adobe's SDK files.

## Tools

- Git, Python 3.9 or later and Lua 5.1 or LuaJIT.
- [Rust stable with Cargo](https://rustup.rs/). Use the committed lockfile.
- On macOS, install the Xcode command line tools. The Python reference engine uses the system `sips` utility for JPEG conversion. That check is skipped on Linux.

```sh
git clone https://github.com/vladimirgromozdin/rollprep-plugin.git
cd rollprep-plugin
scripts/test_all.sh
```

The suite runs the Rust unit and integration tests, the Lightroom harness, synthetic crop comparisons, license checks and packaging tests. For a faster loop, run an individual check from the repository root.

```sh
cargo test --locked --manifest-path engine/Cargo.toml
python3 scripts/test_update_check.py
python3 scripts/test_lua_plugin_units.py
```

## Load a development copy

On a Mac, run `scripts/build_rust_engine.sh` to install the host's native engine inside the local plugin directory. Use **File → Plug-in Manager → Add** to select **RollPrep.lrplugin** from the checkout. The development copy uses the same plugin identifier as the public release. Note the original path before switching versions. Restart Lightroom after changing menu scripts.

Mac launchers can fall back to the Python reference engine. Windows always uses the native executable. On Windows, use the [Windows build instructions](release.md#build-the-windows-zip) and add the extracted plugin. The ZIP includes only the platform's native engines, Mac launchers where applicable, the Lua modules, a build label and license notices.

On Windows, [Windows.lua](../RollPrep.lrplugin/Windows.lua) runs the detector through a separate Lightroom task and waits for its exit code. The workflow can still export, poll or cancel. A per-run marker stops only that invocation. Manifest records use binary writes to preserve LF delimiters across systems. Both platforms use the same v1 JSON and crop logic.

## How a crop reaches the catalog

1. [AutoCrop.lua](../RollPrep.lrplugin/AutoCrop.lua) starts the [workflow](../RollPrep.lrplugin/Workflow.lua). The plugin reads settings, protects existing edits and asks Lightroom for temporary JPEG previews.
2. [LibraryPreviews.lua](../RollPrep.lrplugin/LibraryPreviews.lua) can reuse previews for batches of up to 64 untouched, unrotated landscape RAW or JPEG masters. If a preview is unsuitable, Lightroom exports the batch. During fresh exports the engine can start processing previews as they arrive.
3. [Manifest.lua](../RollPrep.lrplugin/Manifest.lua) writes a version 1 JSON manifest with settings and photo entries. The [Rust engine](../engine/src/main.rs) finds a frame for each preview. [Roll comparison](../engine/src/roll.rs) can check similar scans for inconsistent crops. The [Python implementation](../RollPrep.lrplugin/engine_py/rollprep_engine.py) is a reference for tests.
4. [CropTransform.lua](../RollPrep.lrplugin/CropTransform.lua) handles orientation and straightening. [CatalogActions.lua](../RollPrep.lrplugin/CatalogActions.lua) applies editable Lightroom settings. Failed detections and ambiguous edges need review.

## Check in Lightroom Classic

Use copies in a test catalog. Record your hardware, operating system, Lightroom version and plugin version.

- Start with one uncropped negative. Check all four edges in Develop with **R** and confirm the original file is unchanged.
- Try 35mm, 6×6 and a mixed selection. Include a rotated image, a mirrored image and a frame with weak edges. Inspect actual crops as well as the result counts.
- Confirm an existing crop is kept. Test replacement only on a virtual copy. Check recovery and **Edit → Undo**. Look for unexpected changes to unrelated photos.
- Compare Library and fresh previews, then try canceling a run. Check the review collection and turn off debug output after testing.
- Open **RollPrep Help & Updates**. Check the local summary for identifying data and verify the download, installation, feedback and troubleshooting links. Confirm that cropping works offline.

For a release, also check [rotations, flips, recovery and local files](mvp-test-workflow.md).

When timing a change, separate the detector's time from the total Lightroom run. Use the same scans, settings and preview source. A faster crop that clips the image is still a regression.
