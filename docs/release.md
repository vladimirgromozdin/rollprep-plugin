# Release checklist

A release is a reviewed Git tag and one ZIP per supported platform. A Windows-only beta uses a prerelease tag so the existing Mac download remains current. Publishing is manual. CI builds and tests the code with read-only permissions.

## Prepare

1. Start on a reviewed **main** commit. Check the tracked files for secrets, catalogs, photos and build output.
2. Match the version in [Info.lua](../RollPrep.lrplugin/Info.lua), the Rust package and lockfile, and the engine version strings. Update [the changelog](../CHANGELOG.md), download links, [install guide](install.md) and support notes. Run `python3 scripts/release_version.py --check`.
3. If dependencies changed, regenerate `THIRD_PARTY_LICENSES` with `python3 scripts/generate_third_party_licenses.py` and review the diff. Run `scripts/test_all.sh`. Confirm that GitHub's Mac, Windows and Linux checks pass on the same commit.

## Build the Windows ZIP

The **Tests** workflow builds the **windows-build** artifact on Windows x64. To reproduce it in PowerShell, install Rust for MSVC, the Visual C++ build tools and Python 3. Use Lua 5.1 and ImageMagick for the smoke test only. Set the tag to the exact version being released.

```powershell
$tag = "v0.5.1-beta.1"
$env:CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_RUSTFLAGS = "-C target-feature=+crt-static"
$env:PYTHONUTF8 = "1"
cargo test --locked --manifest-path engine/Cargo.toml --target x86_64-pc-windows-msvc
cargo build --locked --release --manifest-path engine/Cargo.toml --target x86_64-pc-windows-msvc
python scripts/package_release.py --windows-x64 engine/target/x86_64-pc-windows-msvc/release/rollprep-engine.exe --expect-tag $tag
python scripts/smoke_windows_zip.py "dist/RollPrep-$($tag.Substring(1))-windows-x64.zip"
```

Check the SHA-256 printed by the smoke test against the ZIP inside the workflow artifact. The test runs the packaged executable and Lua code with simulated Lightroom APIs. Perform the [Windows field test](mvp-test-workflow.md#windows-beta-field-test) before claiming real Lightroom compatibility. List any outstanding validation and the helper's signing status in the release notes.

## Build the Mac ZIP

Use a Mac with both Rust targets available. The build script adds them when rustup is available. It targets macOS 11 and produces separate native engines for Apple silicon and Intel.

```sh
version="$(python3 scripts/release_version.py --print --check)"
scripts/build_release_binaries.sh --expect-tag "v$version"
zip="RollPrep-$version-mac.zip"
(cd dist && shasum -a 256 -c "$zip.sha256")
python3 scripts/smoke_release_zip.py "dist/$zip"
```

The smoke test unpacks the archive and crops a synthetic negative. Intel coverage on an Apple silicon Mac needs Rosetta or a separate Intel test. Read the output for skips. Check the package with Finder, install in Lightroom and run the [manual checks](development.md#check-in-lightroom-classic). Include upgrade and rollback. Say exactly what was tested. Do not describe an unsigned build as notarized.

## Publish and verify

- Tag the reviewed commit with `v` and the three-part version, plus a suffix such as `-beta.1` for prereleases. Wait for the tag build to pass. Prepare release notes with the changes, compatibility, the [installation link](https://rollprep.com/install/), signing status and each published ZIP's SHA-256.
- Create a draft targeting the existing tag. Attach only the verified plugin ZIPs for the platforms being released. GitHub generates source archives automatically. Check each filename, size and digest before publishing. Each ZIP must unpack to just **RollPrep.lrplugin**. Never ship a CI wrapper or replace a published binary.
- Publish Windows-only test builds as prereleases. The plugin checks the latest standard release, skips draft and prerelease tags and expects a matching uploaded platform ZIP with a GitHub SHA-256 digest.
- Serve the identical file on rollprep.com. Update the version, digest, changelog, install instructions and tests there. Download the ZIP from both places signed out, compare their SHA-256 hashes and check Help → Check now.
- If a release is unsafe, pause distribution and investigate. Use a new version for the fix. Keep all signing material outside the repository.
