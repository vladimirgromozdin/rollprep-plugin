# Security and privacy

## Report a security issue privately

Use [GitHub's private reporting form](https://github.com/vladimirgromozdin/rollprep-plugin/security/advisories/new) or email [hey@vladimirgromozdin.com](mailto:hey@vladimirgromozdin.com). Please keep security issues out of public discussions. Include the affected version, what could happen and the smallest steps to reproduce it with synthetic data. Leave out scans, detailed logs, access tokens and catalogs.

Fixes target the current Mac and Windows downloads. If a download looks wrong, stop and report the version and its checksum.

## Data on your computer

The engine reads temporary previews. The plugin applies Lightroom edits and can add a review collection, keywords and labels. It does not write image files back to the source location. Lightroom's own metadata and sync settings still apply.

Successful runs normally remove their temporary files. Review, interrupted and debug runs can retain JPEGs, paths, manifests, diagnostics and overlays. Treat those folders and the [local log](docs/support.md#logs-and-diagnostic-files) like photographs. Preferences can retain settings and a summary of the last run. Check the summary before pasting it anywhere.

## Network access

Cropping runs locally without telemetry or automatic crash reports. **Check now** and optional daily checks contact the [GitHub Releases API](https://docs.github.com/en/rest/releases/releases#get-the-latest-release). New installs start with daily checks off. Upgrades can retain an earlier choice. GitHub receives the plugin version in the user agent and standard connection information. The request contains no image data, filenames, catalog identifiers or diagnostic summaries. Links you open use your browser.

Update notices require a standard release, its exact project URL and an uploaded ZIP for the current platform with a SHA-256 digest. Check **View downloads** for prereleases. The plugin never downloads or executes an update automatically. A digest helps identify identical files. It cannot prove who published a build.

## Windows verification

The x64 helper is unsigned. Use the [Windows installation guide](docs/install.md#windows-x64-beta) to check the ZIP against the published SHA-256. Stop if Windows blocks the helper or the checksum differs. Leave security controls in place.

## Mac verification

The current binary release is a beta without Apple Developer ID signing or notarization. Read the [installation guide](docs/install.md) before approving the helper. Leave system-wide security settings unchanged. You can [build from source](docs/development.md) instead.

The test workflow has read-only access. Only use the [official releases](https://github.com/vladimirgromozdin/rollprep-plugin/releases) for installation. Treat artifacts from forks or unreviewed changes as untrusted. [Release checklist](docs/release.md)
