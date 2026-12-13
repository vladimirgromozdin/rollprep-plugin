#!/usr/bin/env python3
"""Mask cleanup on a tilted frame (Python development engine).

The manual inside-crop modes (percent and pixels, with a mask safety level
other than minimal) look for holder shadow just inside each frame edge and
move that edge further in. The frame's edges are measured on the preview after
it has been turned level, so the shadow must be looked for on the turned
preview as well. Looking on the unturned preview reads across the tilted edge
into the border and over-crops the frame.

The Rust engine has the same test in engine/src/detect/refinement.rs.
"""
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "RollPrep.lrplugin" / "engine_py"))

from rollprep.geometry import Candidate, WorkingImage  # noqa: E402
from rollprep.refinement import crop_from_candidate_with_diagnostics  # noqa: E402

WIDTH, HEIGHT = 640, 440
FRAME = (80, 60, 560, 380)  # left, top, right, bottom of the level frame
SHADOW = 14  # pixels of holder shadow inside the left edge

SETTINGS = {
    "format": "35mm",
    "target": "inside_image",
    "insetMode": "percent",
    "insetPercent": 1.0,
    "maskSafety": "nlp_safe",
    "aspectLock": False,
}


def scene(x, y):
    left, top, right, bottom = FRAME
    if not (left <= x < right and top <= y < bottom):
        return 0.90
    if x < left + SHADOW:
        return 0.75
    return 0.35 + 0.10 * math.sin(x * 0.21) * math.cos(y * 0.17)


def tilted_image(angle_degrees):
    """The scene with the frame tilted so that turning the image by
    `angle_degrees`, in the engine's convention, makes the frame level."""
    centre_x, centre_y = (WIDTH - 1) / 2.0, (HEIGHT - 1) / 2.0
    cos_a = math.cos(math.radians(angle_degrees))
    sin_a = math.sin(math.radians(angle_degrees))
    luma = []
    for y in range(HEIGHT):
        for x in range(WIDTH):
            dx, dy = x - centre_x, y - centre_y
            luma.append(scene(centre_x + cos_a * dx - sin_a * dy, centre_y + sin_a * dx + cos_a * dy))
    return WorkingImage(WIDTH, HEIGHT, luma, "synthetic")


def cleanup(angle_degrees):
    left, top, right, bottom = FRAME
    candidate = Candidate(left, top, right, bottom, angle_degrees, 0.9, 0.9, 0.9, 0.9, 0.9, 0.9, 0.9)
    crop, mask_cleanup, _ = crop_from_candidate_with_diagnostics(candidate, tilted_image(angle_degrees), SETTINGS)
    return crop, mask_cleanup["extraPixels"]


def main():
    level_crop, level_extra = cleanup(0.0)
    assert level_extra["left"] > 0, ("the shadow on the left edge should be found", level_extra)
    assert level_extra["top"] == level_extra["right"] == level_extra["bottom"] == 0, level_extra
    for angle in (4.0, -4.0, 1.5):
        crop, extra = cleanup(angle)
        assert extra == level_extra, (angle, extra, level_extra)
        assert crop["angleDegrees"] == angle, crop
        for key in ("left", "top", "right", "bottom"):
            assert abs(crop[key] - level_crop[key]) < 1e-9, (angle, key, crop, level_crop)
    print("Tilted mask cleanup checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
