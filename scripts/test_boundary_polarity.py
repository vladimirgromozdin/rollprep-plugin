#!/usr/bin/env python3
"""A film edge can meet bright rebate or a dark holder, even in one scan."""
import json
import subprocess
import tempfile
from dataclasses import replace
from pathlib import Path

from test_tight_crops import ROOT, frame_image
from test_engine_py import write_bmp
from rollprep.detection import detect_candidate_evaluation
from rollprep.profiles import format_preset
from rollprep.refinement import crop_from_candidate_with_diagnostics


SETTINGS = {"format": "35mm", "target": "inside_image", "insetMode": "auto",
            "aspectLock": False, "minConfidence": .65, "maxRotationDegrees": 3}


def assert_frame(crop, image, truth):
    bounds = [crop[k] * n for k, n in zip(("left", "top", "right", "bottom"),
                                         (image.width, image.height) * 2)]
    inward = [bounds[0]-truth[0], bounds[1]-truth[1], truth[2]-bounds[2], truth[3]-bounds[3]]
    assert all(-.01 <= d <= 4.01 for d in inward), inward


def test_narrow_border_peaks():
    from rollprep.scoring import peak_positions
    profile = [0.] * 96 + [.01, .04, .05, .06]
    assert peak_positions(profile, 32) == [97]
    competing = profile.copy()
    competing[18], competing[70] = .02, .015
    assert peak_positions(competing, 2) == [18, 70, 97]
    assert peak_positions(profile[::-1], 32) == [2]
    assert not peak_positions([v * .1 for v in profile], 32)


def test_backlit_mount():
    from rollprep.boundaries import contains_backlit_mount
    image, _ = frame_image(1.5, margin=24)
    candidate = detect_candidate_evaluation(image, 0, format_preset(SETTINGS)).best
    values = list(image.luma)
    for y in range(candidate.top, candidate.bottom):
        for d in range(28):
            values[y * image.width + candidate.left + d] = .80 + .002 * d
    assert not contains_backlit_mount(candidate, replace(image, luma=values))
    for y in range(candidate.top, candidate.bottom):
        for d in range(28, 33):
            values[y * image.width + candidate.left + d] = .04
    assert contains_backlit_mount(candidate, replace(image, luma=values))


def test_sharp_inner_edges():
    """A strong outer border can occupy all of the stability shortlist."""
    from unittest.mock import patch
    from rollprep.detection import preprocessing_variants, apply_preprocessing_stability_score
    from rollprep.scoring import AngleProfile
    image, _ = frame_image(1.5, margin=48, long_side=600)
    preset = format_preset(SETTINGS)
    best = detect_candidate_evaluation(image, 0, preset).best
    profiles = [AngleProfile(view) for view in (image, *preprocessing_variants(image))]
    with patch("rollprep.detection.cheap_variant_candidates", return_value=[]):
        checked = apply_preprocessing_stability_score(replace(best), profiles, preset, image)
        assert checked.boundary_valid and checked.confidence < best.confidence
        for bad, wrong in ((replace(best, boundary_valid=False), preset),
                           (replace(best, left=best.left+8), preset),
                           (replace(best), format_preset({"format": "6x6"}))):
            assert not apply_preprocessing_stability_score(bad, profiles, wrong, image).boundary_valid
        # A missing lower edge on the gradient view blocks the exception.
        profiles[2].rows[best.bottom-4:best.bottom+5] = [0.] * 9
        assert not apply_preprocessing_stability_score(replace(best), profiles, preset, image).boundary_valid


def main():
    test_sharp_inner_edges()
    test_backlit_mount()
    test_narrow_border_peaks()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        photos, truths = [], {}
        for mode in ("dark", "mixed", "partial_rebate", "faint_rebate", "dark_rim"):
            image, truth = frame_image(1.5, margin=24)
            values = list(image.luma)
            for y in range(image.height):
                for x in range(image.width):
                    if not (truth[0] <= x < truth[2] and truth[1] <= y < truth[3]):
                        values[y*image.width+x] = .88 if mode == "mixed" and truth[1] <= y < truth[3] else .04
                    elif mode in ("partial_rebate", "faint_rebate") and (x < truth[0]+10 or y < truth[1]+10):
                        values[y*image.width+x] = .88 if mode == "partial_rebate" else .80
                    elif mode == "faint_rebate":
                        values[y*image.width+x] = .76 + .02 * (values[y*image.width+x]-.32)
                    if mode == "dark_rim":
                        if not (truth[0] <= x < truth[2] and truth[1] <= y < truth[3]):
                            values[y*image.width+x] = .55
                        elif x < truth[0]+6 or x >= truth[2]-6 or y < truth[1]+6 or y >= truth[3]-6:
                            values[y*image.width+x] = .08
                        else:
                            values[y*image.width+x] = .70 + .10 * values[y*image.width+x]
            if mode in ("partial_rebate", "faint_rebate"):
                truth = (truth[0]+10, truth[1]+10, truth[2], truth[3])
            if mode == "dark_rim":
                truth = (truth[0]+6, truth[1]+6, truth[2]-6, truth[3]-6)
            image = replace(image, luma=values)
            evaluation = detect_candidate_evaluation(image, 3, format_preset(SETTINGS))
            assert evaluation is not None
            assert evaluation.best.boundary_valid and evaluation.best.confidence >= .65, (mode, evaluation.best)
            crop, _, _ = crop_from_candidate_with_diagnostics(evaluation.best, image, SETTINGS)
            assert_frame(crop, image, truth)
            p = tmp / (mode + ".bmp")
            write_bmp(p, image.width, image.height,
                      [[(round(image.px(x, y)*255),)*3 for x in range(image.width)] for y in range(image.height)])
            photos.append({"id": mode, "path": str(p)})
            truths[mode] = (image, truth)
        manifest = tmp / "manifest.json"
        manifest.write_text(json.dumps({"version": 1, "settings": SETTINGS, "photos": photos}))
        response = json.loads(subprocess.check_output([str(ROOT / "engine/target/release/rollprep-engine"), str(manifest)]))
        for r in response["results"]:
            assert r["status"] == "ok", r
            assert_frame(r["crop"], *truths[r["id"]])
    print("Dark-holder and mixed-polarity frame boundaries passed in Python and Rust")


if __name__ == "__main__":
    main()
