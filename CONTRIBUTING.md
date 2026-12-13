# Contributing to RollPrep

[Ask a question](https://github.com/vladimirgromozdin/rollprep-plugin/discussions), [report a bug](https://github.com/vladimirgromozdin/rollprep-plugin/issues/new?template=bug_report.yml) or [suggest a change](https://github.com/vladimirgromozdin/rollprep-plugin/issues/new?template=feature_request.yml). For vulnerabilities use [private reporting](SECURITY.md).

For crop problems, describe the film format, holder, visible edges and what the result cut off or left in. Please keep scans, logs, catalog paths and private sharing links out of GitHub. A small generated example is ideal.

## Make a change

1. Fork the repository, clone your fork and create a branch from **main**. [Set up the build](docs/development.md).
2. Add a focused test that fails for the issue. Use synthetic data. Make the smallest change that passes, then refactor with the test green.
3. Keep the Lightroom code compatible with Lua 5.1. Use plugin-relative `dofile` for local modules and `import` for SDK APIs. Keep the Rust engine, Python reference implementation, manifest and tests in sync.
4. Run `scripts/test_all.sh` for code changes. For changes to the Lightroom workflow, follow the [manual checks](docs/development.md#check-in-lightroom-classic) on copies. For documentation changes, verify the links and commands.
5. Review the staged diff and file list. Leave out photos, binaries, caches, personal paths and signing material. Open a pull request describing the impact on photographers, the checks you ran and anything you couldn't verify.

Builds from pull requests have read-only permissions. They don't publish releases. Maintainers follow the [release checklist](docs/release.md).
