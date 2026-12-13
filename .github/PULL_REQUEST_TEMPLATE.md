## What changes for a photographer?

<!-- Describe the problem, the change and any remaining risk. Link the issue if there is one. -->

## Verification

<!-- Mention the focused test that failed first and passed after the change. Include Rust and scripts/test_all.sh totals and any skips. For documentation-only changes describe link and instruction checks. -->

## Lightroom and crop quality

<!-- If relevant, list Lightroom Classic and macOS versions, catalog safety, actual rendered edge checks and before/after counts. Separate engine timings from Lightroom timings. Say what was not tested. No personal data, photos, logs or private links. -->

## Checklist

- [ ] Reviewed the staged changes for private data, secrets and generated files.
- [ ] Kept Lua, Rust and Python compatible with the JSON contract or documented and tested a coordinated change.
- [ ] Updated user instructions, manual checks and changelog where relevant.
- [ ] For release changes, tested the ZIP and both installation and rollback paths, or described the remaining checks.
