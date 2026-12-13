#!/usr/bin/env python3
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AUTO_CROP = ROOT / "RollPrep.lrplugin" / "AutoCrop.lua"
WORKFLOW_MODULES = [
    AUTO_CROP,
    ROOT / "RollPrep.lrplugin" / "Dialog.lua",
    ROOT / "RollPrep.lrplugin" / "PreviewExporter.lua",
    ROOT / "RollPrep.lrplugin" / "LibraryPreviews.lua",
    ROOT / "RollPrep.lrplugin" / "CatalogActions.lua",
    ROOT / "RollPrep.lrplugin" / "Workflow.lua",
    ROOT / "RollPrep.lrplugin" / "CropTransform.lua",
]
DIALOG = ROOT / "RollPrep.lrplugin" / "Dialog.lua"
PREVIEW_EXPORTER = ROOT / "RollPrep.lrplugin" / "PreviewExporter.lua"
CROP_TRANSFORM = ROOT / "RollPrep.lrplugin" / "CropTransform.lua"
PLUGIN_LUA = sorted((ROOT / "RollPrep.lrplugin").glob("*.lua"))
ENGINE_RUNNER = ROOT / "RollPrep.lrplugin" / "EngineRunner.lua"
ENGINE_LOCATOR = ROOT / "RollPrep.lrplugin" / "EngineLocator.lua"
LOGGER = ROOT / "RollPrep.lrplugin" / "Logger.lua"


LONG_BRACKET_START = re.compile(r"\[(=*)\[")
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def find_long_bracket_end(source, index, equals):
    return source.find("]" + equals + "]", index)


def blank_lua_comments_and_strings(source):
    chars = list(source)
    index = 0
    length = len(source)
    while index < length:
        if source.startswith("--", index):
            long_match = LONG_BRACKET_START.match(source, index + 2)
            if long_match:
                end = find_long_bracket_end(source, long_match.end(), long_match.group(1))
                stop = length if end == -1 else end + len(long_match.group(1)) + 2
            else:
                newline = source.find("\n", index + 2)
                stop = length if newline == -1 else newline
            for pos in range(index, stop):
                chars[pos] = " "
            index = stop
        elif source[index] in ("'", '"'):
            quote = source[index]
            stop = index + 1
            while stop < length:
                if source[stop] == "\\":
                    stop += 2
                elif source[stop] == quote:
                    stop += 1
                    break
                else:
                    stop += 1
            for pos in range(index, min(stop, length)):
                chars[pos] = " "
            index = stop
        else:
            long_match = LONG_BRACKET_START.match(source, index)
            if long_match:
                end = find_long_bracket_end(source, long_match.end(), long_match.group(1))
                stop = length if end == -1 else end + len(long_match.group(1)) + 2
                for pos in range(index, stop):
                    chars[pos] = " "
                index = stop
            else:
                index += 1
    return "".join(chars)


def lua_identifier_tokens(source):
    code = blank_lua_comments_and_strings(source)
    return set(IDENTIFIER.findall(code))


def require_literal(tokens, literal):
    if literal not in tokens:
        raise AssertionError("AutoCrop.lua missing literal: %s" % literal)


def workflow_source():
    return "\n".join(path.read_text(encoding="utf-8") for path in WORKFLOW_MODULES if path.exists())


def require_function_body(source, name):
    match = re.search(
        r"(?:local\s+function\s+" + re.escape(name) + r"\b|function\s+[A-Za-z_][A-Za-z0-9_]*\." + re.escape(name) + r"\b)",
        source,
    )
    if not match:
        return ""

    next_match = re.search(r"\n(?:local\s+function\s+|function\s+[A-Za-z_][A-Za-z0-9_]*\.)", source[match.end() :])
    end = len(source) if not next_match else match.end() + next_match.start()
    return source[match.start() : end]


def test_logger_uses_standard_location_with_rotation():
    source = LOGGER.read_text(encoding="utf-8")
    if "/.context" in source or "lightroom-plugin.log" in source:
        raise AssertionError("Logger.lua must not write a hidden .context log next to the plugin")
    for literal in (
        "createDirectory",
        "getStandardFilePath",
        '"appData"',
        '"temp"',
        '"RollPrep"',
        '"RollPrep.log"',
        "MAX_LOG_BYTES",
        '".1"',
    ):
        if literal not in source:
            raise AssertionError("Logger.lua missing standard-location/rotation literal: %s" % literal)
    for path in PLUGIN_LUA:
        text = path.read_text(encoding="utf-8")
        if ".context" in text or "lightroom-plugin.log" in text:
            raise AssertionError("%s still references the old .context log path" % path.name)


def test_logger_uses_local_timestamp():
    source = LOGGER.read_text(encoding="utf-8")
    if 'os.date("!' in source:
        raise AssertionError("Logger.lua must use local timestamps, not UTC os.date")
    if "%z" not in source:
        raise AssertionError("Logger.lua timestamps must include the local timezone offset")


def test_keyword_creation_not_in_per_photo_marking_path(source):
    add_keyword_body = require_function_body(source, "addKeyword")
    mark_photo_body = require_function_body(source, "markPhoto")

    if "catalog:createKeyword" in add_keyword_body:
        raise AssertionError("Per-photo keyword marking must reuse pre-created LrKeyword objects")
    if "addKeyword(photo" in mark_photo_body:
        raise AssertionError("markPhoto must not call a helper that creates keywords per photo")


def test_color_labels_use_color_name_metadata(source):
    mark_photo_body = require_function_body(source, "markPhoto")
    if 'setRawMetadata("label"' in mark_photo_body or "setRawMetadata('label'" in mark_photo_body:
        raise AssertionError("Color labels must use the colorNameForLabel raw metadata key")

    for color in ("green", "yellow", "red"):
        if '"' + color + '"' not in source:
            raise AssertionError("AutoCrop.lua missing lowercase color label: %s" % color)


def test_catalog_write_has_step_logging(source):
    for literal in (
        "currentWriteStep",
        "Write step begin:",
        "Write step end:",
        "Write step failed:",
        "Preparing RollPrep keyword root",
        "Preparing RollPrep keyword children",
        "Saving crops in Lightroom",
    ):
        if literal not in source:
            raise AssertionError("AutoCrop.lua missing write diagnostic: %s" % literal)
    if "pcall(action)" in source:
        raise AssertionError("writeStep must not use plain pcall around Lightroom SDK calls")


def test_run_logs_timing_and_paths(source):
    for literal in (
        "Run temp dir:",
        "Rendered preview count:",
        "Engine duration seconds:",
        "Catalog write duration seconds:",
    ):
        if literal not in source:
            raise AssertionError("AutoCrop.lua missing run diagnostic: %s" % literal)


def test_keyword_creation_uses_empty_synonyms_table(source):
    if "catalog:createKeyword(name, nil" in source:
        raise AssertionError("createKeyword must pass an empty synonyms table, not nil")


def test_keyword_root_and_children_are_prepared_separately(source):
    if "Preparing RollPrep keyword root" not in source:
        raise AssertionError("AutoCrop.lua must prepare the RollPrep root keyword in its own step")
    if "Preparing RollPrep keyword children" not in source:
        raise AssertionError("AutoCrop.lua must prepare child keywords after the root transaction commits")

    root_body = require_function_body(source, "ensureRollPrepKeywordRoot")
    if "getChildren" in root_body:
        raise AssertionError("Root keyword creation must not inspect children in the same transaction")


def test_lightroom_progress_is_fractional_and_engine_backed():
    auto_source = workflow_source()
    runner_source = ENGINE_RUNNER.read_text(encoding="utf-8")

    for literal in (
        "setPortionComplete",
        "progressPath",
        "EngineRunner.run(manifestPath, responsePath, logPath, progressPath, progress",
    ):
        if literal not in auto_source:
            raise AssertionError("AutoCrop.lua missing progress wiring: %s" % literal)

    for literal in (
        "LrTasks.sleep",
        "statusPath",
        "updateProgressFromFile",
        "Engine progress:",
    ):
        if literal not in runner_source:
            raise AssertionError("EngineRunner.lua missing progress polling: %s" % literal)

    if "LrTasks.execute(command)" in runner_source:
        raise AssertionError("EngineRunner.lua must launch the engine asynchronously so progress can be polled")
    # Both launch paths must receive the same detached group. In particular,
    # the child cannot hold the pipe open while Lightroom waits for the shell.
    if not re.search(r'"\)",\s*">",\s*"/dev/null",\s*"2>&1",\s*"&",\s*\}', runner_source):
        raise AssertionError("The engine group must detach and redirect both streams")
    for literal in (
        "startBackground(launchCommand, libraryPreviews)",
        'pcall(io.popen, launchCommand .. " echo $?", "r")',
        "LrTasks.execute(launchCommand)",
    ):
        if literal not in runner_source:
            raise AssertionError("Missing background launcher wiring: %s" % literal)


def test_engine_lookup_is_architecture_aware():
    runner_source = ENGINE_RUNNER.read_text(encoding="utf-8")
    if "mac-arm64" in runner_source:
        raise AssertionError("EngineRunner.lua must not hard-code the mac-arm64 engine path")

    if not ENGINE_LOCATOR.exists():
        raise AssertionError("EngineLocator.lua must hold architecture-aware engine path selection")

    locator_source = ENGINE_LOCATOR.read_text(encoding="utf-8")
    for literal in (
        "mac-arm64",
        "mac-x64",
        "uname -m",
        "checkedPaths",
        "RollPrep engine is missing",
    ):
        if literal not in locator_source:
            raise AssertionError("EngineLocator.lua missing architecture lookup literal: %s" % literal)


def test_engine_runner_has_timeout_and_cancel_polling():
    auto_source = workflow_source()
    runner_source = ENGINE_RUNNER.read_text(encoding="utf-8")

    for literal in (
        "timeoutSeconds",
        "60 + #validEntries * 30",
        "120",
        "3600",
    ):
        if literal not in auto_source:
            raise AssertionError("AutoCrop.lua missing timeout option wiring: %s" % literal)

    for literal in (
        "timeoutSeconds",
        "isCanceled",
        "Engine run canceled",
        "Engine timed out after",
        "lastProgressCaption",
        "elapsed",
    ):
        if literal not in runner_source:
            raise AssertionError("EngineRunner.lua missing timeout/cancel polling literal: %s" % literal)


def test_dialog_simplifies_debug_and_dry_run_controls(source):
    for removed in (
        "dryRun",
        "Dry run: do not apply crops",
        "Save candidate diagnostics",
    ):
        if removed in source:
            raise AssertionError("AutoCrop.lua should not expose removed dialog/control text: %s" % removed)

    dialog = DIALOG.read_text(encoding="utf-8")
    defaults = re.search(r"local DEFAULTS = \{(.*?)\n\}", dialog, re.S)
    if not defaults or "saveDebug = false" not in defaults.group(1):
        raise AssertionError("Debug overlays must default off in Dialog DEFAULTS")
    if "Save previews with crop outlines" not in dialog or 'LrView.bind("saveDebug")' not in dialog:
        raise AssertionError("Dialog must expose a Save debug overlays checkbox bound to saveDebug")
    if "saveDebug = props.saveDebug" not in dialog:
        raise AssertionError("Dialog must pass the Save debug overlays choice through options.saveDebug")
    if "debugPath = debugDir" not in source:
        raise AssertionError("saveDebug must keep feeding the manifest debugPath field")
    if "saveCandidates = props.saveDebug" not in dialog or "saveCandidates = options.saveCandidates" not in source:
        raise AssertionError("Only debug runs should request the full candidate payload")
    if "options.autoStraighten and 10.0 or 0.0" not in source:
        raise AssertionError("Auto straighten should allow up to 10 degrees")


def test_inside_crop_settings_are_written_to_manifest(source):
    for literal in (
        "insideCropMode",
        "insideCropPixels",
        "insetMode = options.insideCropMode",
        "insetPercent = clamp",
        "insetPixels =",
        "maskSafety = options.maskSafety",
        "aspectLock = options.aspectLock",
    ):
        if literal not in source:
            raise AssertionError("AutoCrop.lua missing manifest wiring: %s" % literal)


def test_mask_safety_is_written_to_manifest(source):
    for literal in (
        "maskSafety",
        'maskSafety = "nlp_safe"',
        "maskSafety = options.maskSafety",
    ):
        if literal not in source:
            raise AssertionError("AutoCrop.lua missing mask safety wiring: %s" % literal)


def test_aspect_lock_is_written_to_manifest(source):
    for literal in (
        "aspectLock",
        "aspectLock = false",
        "aspectLock = options.aspectLock",
    ):
        if literal not in source:
            raise AssertionError("AutoCrop.lua missing aspect lock wiring: %s" % literal)


def test_dead_settings_are_not_written_to_manifest(source):
    for literal in ("source" + "Kind", "confidence" + "Mode"):
        if literal in source:
            raise AssertionError("AutoCrop.lua should not generate unused manifest setting: %s" % literal)


def test_selection_requires_an_explicit_target(source):
    body = require_function_body(source, "selectedPhotos")
    target_single = body.find("getTargetPhoto()")
    target_many = body.find("getTargetPhotos()")
    if target_single == -1:
        raise AssertionError("selectedPhotos must check catalog:getTargetPhoto(), which is nil when nothing is selected")
    if target_many != -1 and target_many < target_single:
        raise AssertionError("selectedPhotos must not call getTargetPhotos() before confirming a selection exists; it returns the whole filmstrip when nothing is selected")
    if "Select one or more photos" not in source or "Nothing changed." not in source or "whole filmstrip" not in source:
        raise AssertionError("The empty-selection message must explain the safeguard and how to start")


def test_preview_identity_is_per_rendition_and_unique():
    exporter = PREVIEW_EXPORTER.read_text(encoding="utf-8")
    if "photos[index]" in exporter:
        raise AssertionError("PreviewExporter must map results through rendition.photo, not the loop index")
    for literal in ("rendition.photo", "LrFileUtils.move", "preview-"):
        if literal not in exporter:
            raise AssertionError("PreviewExporter missing unique preview identity literal: %s" % literal)


def test_apply_crop_writes_only_crop_keys(source):
    body = require_function_body(source, "applyCrop")
    if "getDevelopSettings" in body:
        raise AssertionError("applyCrop must not round-trip the whole develop settings table")
    for key in ("CropLeft", "CropTop", "CropRight", "CropBottom", "CropAngle"):
        if key not in body:
            raise AssertionError("applyCrop missing crop key: %s" % key)
    if "applyDevelopSettings(" not in body:
        raise AssertionError("applyCrop must call photo:applyDevelopSettings with a partial table")


def test_existing_crops_and_orientation_are_handled_explicitly(source):
    if not CROP_TRANSFORM.exists():
        raise AssertionError("CropTransform.lua must hold the pure orientation/existing-crop helpers")
    transform = CROP_TRANSFORM.read_text(encoding="utf-8")
    for literal in (
        '"AB"', '"BC"', '"CD"', '"DA"',
        # Mirrored orientations: film scans are routinely flipped.
        '"BA"', '"CB"', '"DC"', '"AD"',
        "hasExistingCrop", "toCatalogCrop",
    ):
        if literal not in transform:
            raise AssertionError("CropTransform.lua missing literal: %s" % literal)
    for literal in (
        "replaceExistingCrops",
        "Existing crop",
        "Unsupported orientation",
        "CropTransform.hasExistingCrop",
        "CropTransform.toCatalogCrop",
        # A straightened crop needs the preview's pixel shape.
        "PreviewSize.read",
    ):
        if literal not in source:
            raise AssertionError("Workflow missing existing-crop/orientation handling literal: %s" % literal)


def test_keywords_are_not_exported(source):
    if re.search(r"createKeyword\([^\n]*,\s*true\s*,", source):
        raise AssertionError("Plugin keywords must be created with includeOnExport = false")
    if "createKeyword(" in source and not re.search(r"createKeyword\([^\n]*,\s*false\s*,", source):
        raise AssertionError("Plugin keywords must pass includeOnExport = false explicitly")


def test_catalog_mutating_markers_default_off(source):
    for literal in (
        "markOkLabel = false",
        "markReviewLabel = false",
        "markFailedLabel = false",
        "addRollPrepKeywords = false",
        "createReviewCollection = true",
        "replaceExistingCrops = false",
    ):
        if literal not in source:
            raise AssertionError("Dialog defaults must include: %s" % literal)


def test_no_mvp_wording_in_plugin():
    for path in PLUGIN_LUA:
        if "MVP" in path.read_text(encoding="utf-8"):
            raise AssertionError("%s still contains MVP wording" % path.name)


def test_review_lifecycle_is_repaired(source):
    for literal in (
        "removePhotos",
        "removeKeyword",
        "setActiveSources",
        "Open review collection",
        "reasonCode",
        "findReviewCollection",
    ):
        if literal not in source:
            raise AssertionError("Workflow missing review lifecycle literal: %s" % literal)


def test_dialog_is_simple_and_remembered():
    dialog = DIALOG.read_text(encoding="utf-8")
    for literal in (
        "LrPrefs",
        "prefsForPlugin",
        "showAdvanced",
        'format = "auto"',
        "Keep a thin border",
        "Keep a wider border",
        '"65x24"',
        '"6x12"',
        '"6x17"',
    ):
        if literal not in dialog:
            raise AssertionError("Dialog.lua missing literal: %s" % literal)
    for removed in ('"sprockets"', "NLP-safe inside crop", "Mask safety"):
        if removed in dialog and removed == '"sprockets"':
            raise AssertionError("Dialog must not offer the fixed sprocket outset as if it detected sprockets")


def test_cached_thumbnail_preview_source_is_removed(source):
    exporter = PREVIEW_EXPORTER.read_text(encoding="utf-8")
    dialog = DIALOG.read_text(encoding="utf-8")
    if "requestJpegThumbnail" in blank_lua_comments_and_strings(exporter):
        raise AssertionError("PreviewExporter must not use the removed cached-thumbnail preview path")
    if "removed in 0.4.0" not in exporter:
        raise AssertionError("PreviewExporter must explain why the cached-thumbnail path was removed")
    for removed in ('"thumbnail"', "Cached thumbnails", "Preview source"):
        if removed in dialog:
            raise AssertionError("Dialog must not offer the removed cached-thumbnail preview source: %s" % removed)
    remembered = re.search(r"local REMEMBERED = \{(.*?)\n\}", dialog, re.S)
    if remembered and "previewSource" in remembered.group(1):
        raise AssertionError("A remembered previewSource preference must not be restored")
    for literal in ("previewSource", "Preview render seconds:"):
        if literal not in source:
            raise AssertionError("Workflow missing preview source logging literal: %s" % literal)


def test_run_temp_dir_is_removed_on_success_and_kept_on_failure():
    workflow = (ROOT / "RollPrep.lrplugin" / "Workflow.lua").read_text(encoding="utf-8")
    body = require_function_body(workflow, "removeRunTempDir")
    if not body:
        raise AssertionError("Workflow.lua must define removeRunTempDir to clean up the run temp dir")
    for literal in ("LrFileUtils.delete", "RUN_TEMP_PREFIX", "LrFileUtils.exists", "getStandardFilePath(\"temp\")"):
        if literal not in body:
            raise AssertionError("removeRunTempDir missing literal: %s" % literal)
    if 'local RUN_TEMP_PREFIX = "RollPrep-"' not in workflow:
        raise AssertionError("Workflow.lua must only clean up its own RollPrep- temp folders")
    for literal in (
        "Removed run temp dir:",
        "Kept run temp dir for diagnostics:",
        "Copy.files(",
    ):
        if literal not in workflow:
            raise AssertionError("Workflow.lua missing temp-dir lifecycle literal: %s" % literal)


def test_restore_pending_checks_write_access_result():
    workflow = (ROOT / "RollPrep.lrplugin" / "Workflow.lua").read_text(encoding="utf-8")
    body = require_function_body(workflow, "restorePending")
    if not body:
        raise AssertionError("Workflow.lua must define restorePending")
    if '"executed"' not in body:
        raise AssertionError("restorePending must check withWriteAccessDo returned \"executed\"")
    executed = body.find('"executed"')
    cleared = body.find("pendingRestore = {}")
    if cleared == -1 or cleared < executed:
        raise AssertionError("restorePending must clear the pending list only after a confirmed restore")
    if "still pending" not in body:
        raise AssertionError("restorePending must log the entries it could not restore")


def test_crops_are_validated_before_catalog_write(source):
    if "CatalogActions.validateCrop" not in source:
        raise AssertionError("Workflow must validate engine crops before writing them to the catalog")
    body = require_function_body(source, "applyCrop")
    if "validateCrop" not in body:
        raise AssertionError("applyCrop must refuse invalid crops instead of clamping them")


def test_engine_errors_are_short_and_point_to_log():
    runner = ENGINE_RUNNER.read_text(encoding="utf-8")
    for line in runner.splitlines():
        if "return nil," in line and re.search(r"\.\.\s*(log|raw)\b", line):
            raise AssertionError("EngineRunner must not put raw stderr or response bodies into error messages: %s" % line.strip())
    if "See log: " not in runner:
        raise AssertionError("EngineRunner errors must point at the plugin log")


def main():
    source = workflow_source()
    assert 'insideCropMode = "auto"' in source, "Tight automatic crop must be the default"
    assert 'value = "6x8"' in source
    for arch in ("mac-arm64", "mac-x64"):
        launcher = (ROOT / "RollPrep.lrplugin" / "bin" / arch / "rollprep-engine").read_bytes()
        assert launcher.startswith(b"#!/bin/sh"), "Launcher must load the rebuilt native engine"
        assert b'rollprep-engine-native' in launcher

    tokens = lua_identifier_tokens(source)
    for literal in (
        "markOkLabel",
        "markReviewLabel",
        "markFailedLabel",
        "addRollPrepKeywords",
        "createReviewCollection",
        "saveCandidates",
    ):
        require_literal(tokens, literal)
    test_logger_uses_standard_location_with_rotation()
    test_logger_uses_local_timestamp()
    test_keyword_creation_not_in_per_photo_marking_path(source)
    test_color_labels_use_color_name_metadata(source)
    test_catalog_write_has_step_logging(source)
    test_run_logs_timing_and_paths(source)
    test_keyword_creation_uses_empty_synonyms_table(source)
    test_keyword_root_and_children_are_prepared_separately(source)
    test_lightroom_progress_is_fractional_and_engine_backed()
    test_engine_lookup_is_architecture_aware()
    test_engine_runner_has_timeout_and_cancel_polling()
    test_dialog_simplifies_debug_and_dry_run_controls(source)
    test_inside_crop_settings_are_written_to_manifest(source)
    test_mask_safety_is_written_to_manifest(source)
    test_aspect_lock_is_written_to_manifest(source)
    test_dead_settings_are_not_written_to_manifest(source)
    test_selection_requires_an_explicit_target(source)
    test_preview_identity_is_per_rendition_and_unique()
    test_apply_crop_writes_only_crop_keys(source)
    test_existing_crops_and_orientation_are_handled_explicitly(source)
    test_keywords_are_not_exported(source)
    test_catalog_mutating_markers_default_off(source)
    test_no_mvp_wording_in_plugin()
    test_review_lifecycle_is_repaired(source)
    test_dialog_is_simple_and_remembered()
    test_cached_thumbnail_preview_source_is_removed(source)
    test_run_temp_dir_is_removed_on_success_and_kept_on_failure()
    test_restore_pending_checks_write_access_result()
    test_crops_are_validated_before_catalog_write(source)
    test_engine_errors_are_short_and_point_to_log()
    print("Lua workflow static checks passed")


if __name__ == "__main__":
    main()
