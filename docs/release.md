# Release checklist

A release is a reviewed Git tag and one Mac ZIP. Publishing is manual. CI builds and tests the code with read-only permissions. It never signs in to Apple or publishes on a maintainer's behalf.

## Prepare

1. Start on a reviewed **main** commit. Check the tracked files for secrets, catalogs, photos and build output.
2. Match the version in [Info.lua](../RollPrep.lrplugin/Info.lua), the Rust package and lockfile, and the engine version strings. Update [the changelog](../CHANGELOG.md), Mac download links, [install guide](install.md) and support notes. Run `python3 scripts/release_version.py --check`.
3. If dependencies changed, regenerate `THIRD_PARTY_LICENSES` with `python3 scripts/generate_third_party_licenses.py` and review the diff. Run `scripts/test_all.sh`. Confirm that GitHub's Mac and Linux checks pass on the same commit.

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

- Tag the reviewed commit with `v` and the three-part version. Push the tag. Wait for the tag build to pass. Prepare release notes with the changes, compatibility, the [installation link](https://rollprep.com/install/), signing status and the ZIP's SHA-256 from the local checksum file.
- Create a draft release targeting the existing tag. Attach only the verified Mac ZIP. GitHub generates source archives automatically. Check the filename, size and digest before publishing. The ZIP must unpack to just **RollPrep.lrplugin**. Never ship a CI wrapper or replace a published binary.
- Publish the release. The plugin checks the latest public release, skips draft and prerelease tags and expects a matching uploaded Mac ZIP with a GitHub SHA-256 digest. The plugin can still be described as a beta while using a numbered public release.
- Serve the identical file on rollprep.com. Update the version, digest, changelog, install instructions and tests there. Download the ZIP from both places signed out, compare their SHA-256 hashes and check Help → Check now.
- If a release is unsafe, pause distribution and investigate. Use a new version for the fix. Keep all signing material outside the repository.
