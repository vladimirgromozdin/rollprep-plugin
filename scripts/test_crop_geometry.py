#!/usr/bin/env python3
"""Checks RollPrep.lrplugin/CropTransform.lua against Lightroom's crop model.

The engine reports a crop as a rectangle measured on the preview after the
preview was rotated about its centre by `angleDegrees`. Lightroom stores a
crop differently:

- `CropLeft/CropTop` and `CropRight/CropBottom` are the positions of the
  upper-left and lower-right corners of the *rotated* crop rectangle, in the
  stored pixel array (before the photo's orientation is applied).
- `CropAngle` is how far the rectangle is turned, positive clockwise.
- `orientation` names the stored corners found along the bottom edge of the
  displayed photo, with the stored corners labelled A bottom-left, B
  bottom-right, C top-right, D top-left. Reversed letters mean a mirrored
  photo.

Reference: John R. Ellis, "SDK: Computing the corners of a crop rectangle",
https://community.adobe.com/questions-675/sdk-computing-the-corners-of-a-crop-rectangle-962108

The test runs the real Lua module. It then feeds the values the plugin would
write to the catalog through an independent Python model of Lightroom (the
recipe from that article) and requires the rectangle Lightroom would show to
be the rectangle the engine detected.

Prints SKIP and exits 0 when no Lua interpreter is on PATH.
"""

from __future__ import annotations

import math
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "RollPrep.lrplugin"

ROTATED = ("AB", "BC", "CD", "DA")
MIRRORED = ("BA", "CB", "DC", "AD")

# Stored-array corners as normalized (x, y), y pointing down.
STORED_CORNER = {"A": (0.0, 1.0), "B": (1.0, 1.0), "C": (1.0, 0.0), "D": (0.0, 0.0)}
CYCLE = "ABCD"


def orientation_frame(code):
    """Stored corners shown at the display's bottom-left, bottom-right, top-left."""
    bottom_left, bottom_right = code
    index = CYCLE.index(bottom_left)
    neighbours = {CYCLE[(index - 1) % 4], CYCLE[(index + 1) % 4]}
    assert bottom_right in neighbours, code
    (top_left,) = neighbours - {bottom_right}
    return STORED_CORNER[bottom_left], STORED_CORNER[bottom_right], STORED_CORNER[top_left]


def swaps_axes(code):
    origin, right, _ = orientation_frame(code)
    return right[0] == origin[0]


def stored_to_display(code, u, v):
    origin, right, top = orientation_frame(code)
    rx, ry = right[0] - origin[0], right[1] - origin[1]
    ux, uy = top[0] - origin[0], top[1] - origin[1]
    x = (u - origin[0]) * rx + (v - origin[1]) * ry
    up = (u - origin[0]) * ux + (v - origin[1]) * uy
    return x, 1 - up


def lightroom_display_corners(settings, code, display_w, display_h):
    """Ellis's recipe: catalog crop settings -> the four corners on screen."""
    stored_w, stored_h = (display_h, display_w) if swaps_axes(code) else (display_w, display_h)
    # The article works with y pointing up and a counter-clockwise angle.
    a = math.radians(-settings["angleDegrees"])
    ul = (settings["left"] * stored_w, (1 - settings["top"]) * stored_h)
    lr = (settings["right"] * stored_w, (1 - settings["bottom"]) * stored_h)
    centre = ((ul[0] + lr[0]) / 2, (ul[1] + lr[1]) / 2)

    def rotate(point, angle):
        dx, dy = point[0] - centre[0], point[1] - centre[1]
        return (
            centre[0] + dx * math.cos(angle) - dy * math.sin(angle),
            centre[1] + dx * math.sin(angle) + dy * math.cos(angle),
        )

    level_ul, level_lr = rotate(ul, -a), rotate(lr, -a)
    assert level_ul[0] < level_lr[0] and level_ul[1] > level_lr[1], (
        "CropLeft/CropTop must be the upper-left corner of the levelled rectangle",
        settings,
        code,
    )
    level_ll, level_ur = (level_ul[0], level_lr[1]), (level_lr[0], level_ul[1])
    ll, ur = rotate(level_ll, a), rotate(level_ur, a)
    corners = []
    for x, y in (ul, ur, lr, ll):
        dx, dy = stored_to_display(code, x / stored_w, 1 - y / stored_h)
        corners.append((dx * display_w, dy * display_h))
    return corners


def engine_display_corners(crop, display_w, display_h):
    """The engine's convention for rotating a crop in the preview.

    The scorer turns about the pixel-index centre ((w-1)/2, (h-1)/2). The
    plugin cannot know the engine's working size, so it turns about the exact
    middle. The difference is far below one pixel; CORNER_TOLERANCE allows it.
    """
    cx, cy = (display_w - 1) / 2, (display_h - 1) / 2
    a = math.radians(crop["angleDegrees"])
    corners = []
    for x, y in (
        (crop["left"] * display_w, crop["top"] * display_h),
        (crop["right"] * display_w, crop["top"] * display_h),
        (crop["right"] * display_w, crop["bottom"] * display_h),
        (crop["left"] * display_w, crop["bottom"] * display_h),
    ):
        dx, dy = x - cx, y - cy
        corners.append((cx + math.cos(a) * dx + math.sin(a) * dy, cy - math.sin(a) * dx + math.cos(a) * dy))
    return corners


# Preview pixels. A quarter of a pixel on a 1600 px preview is about one pixel
# of a 24 MP scan, well inside the engine's own two-pixel safety inset.
CORNER_TOLERANCE = 0.25


def lua_number(value):
    if value is None:
        return "nil"
    if isinstance(value, str):
        return '"%s"' % value
    return repr(float(value))


LUA_HARNESS = r"""
local CropTransform = dofile(arg[1] .. "/CropTransform.lua")
local cases = {
%s
}
for _, c in ipairs(cases) do
    local crop, err = CropTransform.toCatalogCrop(c.crop, c.orientation, c.width, c.height)
    if crop then
        io.write(string.format("ok %%.17g %%.17g %%.17g %%.17g %%.17g\n",
            crop.left, crop.top, crop.right, crop.bottom, crop.angleDegrees))
    else
        io.write("err " .. tostring(err) .. "\n")
    end
end
for _, code in ipairs({ "AB", "BC", "CD", "DA", "BA", "CB", "DC", "AD", "XY", "" }) do
    io.write("supported " .. code .. " " .. tostring(CropTransform.isSupportedOrientation(code)) .. "\n")
end
io.write("supported nil " .. tostring(CropTransform.isSupportedOrientation(nil)) .. "\n")
"""


def find_lua():
    for name in ("lua5.1", "luajit", "lua"):
        path = shutil.which(name)
        if path:
            return path
    return None


def run_lua(lua, cases):
    """Returns (results, supported): one result per case, and the supported map."""
    rows = []
    for case in cases:
        crop = case["crop"]
        fields = ", ".join("%s = %s" % (key, lua_number(value)) for key, value in crop.items())
        rows.append(
            "    { crop = { %s }, orientation = %s, width = %s, height = %s },"
            % (fields, lua_number(case.get("orientation")), lua_number(case.get("width")), lua_number(case.get("height")))
        )
    work = Path(tempfile.mkdtemp(prefix="rollprep-crop-geometry-"))
    try:
        harness = work / "geometry.lua"
        harness.write_text(LUA_HARNESS % "\n".join(rows), encoding="utf-8")
        result = subprocess.run([lua, str(harness), str(PLUGIN)], capture_output=True, text=True, timeout=120)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if result.returncode != 0:
        raise AssertionError("CropTransform.lua failed under %s:\n%s" % (lua, result.stderr))
    results, supported = [], {}
    for line in result.stdout.splitlines():
        kind, _, rest = line.partition(" ")
        if kind == "ok":
            left, top, right, bottom, angle = (float(v) for v in rest.split())
            results.append({"left": left, "top": top, "right": right, "bottom": bottom, "angleDegrees": angle})
        elif kind == "err":
            results.append(rest)
        elif kind == "supported":
            code, _, value = rest.partition(" ")
            supported[code] = value == "true"
    assert len(results) == len(cases), (len(results), len(cases))
    return results, supported


def crop(left, top, right, bottom, angle=0.0):
    return {"left": left, "top": top, "right": right, "bottom": bottom, "angleDegrees": angle}


def test_every_orientation_is_supported(lua):
    _, supported = run_lua(lua, [])
    for code in ROTATED + MIRRORED:
        assert supported[code], "orientation %s must be supported (mirrored scans are normal for film)" % code
    assert supported["nil"] and supported[""], "a missing orientation means unrotated"
    assert not supported["XY"], "unknown orientation codes must still be rejected"


def test_unrotated_crops_map_exactly(lua):
    engine = crop(0.1, 0.2, 0.7, 0.9)
    expected = {
        "AB": crop(0.1, 0.2, 0.7, 0.9),
        "BC": crop(0.2, 1 - 0.7, 0.9, 1 - 0.1),
        "CD": crop(1 - 0.7, 1 - 0.9, 1 - 0.1, 1 - 0.2),
        "DA": crop(1 - 0.9, 0.1, 1 - 0.2, 0.7),
        # Flip Horizontal and Flip Vertical on an unrotated photo.
        "BA": crop(1 - 0.7, 0.2, 1 - 0.1, 0.9),
        "DC": crop(0.1, 1 - 0.9, 0.7, 1 - 0.2),
        "CB": crop(0.2, 0.1, 0.9, 0.7),
        "AD": crop(1 - 0.9, 1 - 0.7, 1 - 0.2, 1 - 0.1),
    }
    codes = list(expected)
    # No preview size: a crop without straightening does not need one.
    results, _ = run_lua(lua, [{"crop": engine, "orientation": code} for code in codes])
    for code, result in zip(codes, results):
        assert isinstance(result, dict), (code, result)
        for key in ("left", "top", "right", "bottom", "angleDegrees"):
            assert result[key] == expected[code][key], (code, key, result, expected[code])
    results, _ = run_lua(lua, [{"crop": engine, "orientation": None}])
    assert results[0] == expected["AB"], results[0]


def test_angle_sign_follows_lightroom(lua):
    # A frame turned 3 degrees clockwise on screen: the engine reports -3
    # (measured with the Rust engine on a synthetic frame). Lightroom needs the
    # crop rectangle turned clockwise, which is a positive CropAngle. A mirror
    # reverses the turn in the stored pixel array.
    engine = crop(0.2, 0.1, 0.9, 0.8, -3.0)
    codes = ROTATED + MIRRORED
    results, _ = run_lua(lua, [{"crop": engine, "orientation": code, "width": 1600, "height": 1067} for code in codes])
    for code, result in zip(codes, results):
        assert isinstance(result, dict), (code, result)
        wanted = 3.0 if code in ROTATED else -3.0
        assert math.isclose(result["angleDegrees"], wanted, abs_tol=1e-9), (code, result)


def test_lightroom_shows_the_rectangle_the_engine_found(lua):
    cases = []
    for display_w, display_h in ((1600, 1067), (1067, 1600), (1000, 1000)):
        for code in ROTATED + MIRRORED:
            for rect in ((0.1325, 0.131579, 0.9175, 0.919173), (0.05, 0.3, 0.6, 0.95), (0.31, 0.04, 0.97, 0.52)):
                for angle in (0.0, 0.37, -0.37, 3.0, -3.0, 9.5, -9.5):
                    cases.append(
                        {"crop": crop(*rect, angle), "orientation": code, "width": display_w, "height": display_h}
                    )
    results, _ = run_lua(lua, cases)
    placed = refused = 0
    for case, result in zip(cases, results):
        wanted = engine_display_corners(case["crop"], case["width"], case["height"])
        # How far the worst corner lies outside the photo, as a fraction of it.
        overshoot = max(
            max(-x / case["width"], x / case["width"] - 1, -y / case["height"], y / case["height"] - 1)
            for x, y in wanted
        )
        if overshoot > 0.002:
            # Lightroom cannot crop outside the photo: the frame is cut off.
            assert isinstance(result, str) and "outside the photo" in result, (case, result)
            refused += 1
            continue
        assert overshoot < 0.0005, ("pick a case that is not on the tolerance line", case, overshoot)
        assert isinstance(result, dict), (case, result)
        placed += 1
        # True for every supported film shape and tilt (up to 3:1 and 12
        # degrees); CatalogActions.validateCrop relies on it.
        assert result["left"] < result["right"] and result["top"] < result["bottom"], (case, result)
        shown = lightroom_display_corners(result, case["orientation"], case["width"], case["height"])
        for point in wanted:
            nearest = min(math.dist(point, other) for other in shown)
            assert nearest < CORNER_TOLERANCE, (case, result, point, shown)
    assert placed > 300 and refused > 0, (placed, refused)


def test_bad_input_is_refused(lua):
    results, _ = run_lua(
        lua,
        [
            {"crop": crop(0.1, 0.2, 0.7, 0.9), "orientation": "XY", "width": 1600, "height": 1067},
            # A straightened crop cannot be placed without the preview's shape.
            {"crop": crop(0.1, 0.2, 0.7, 0.9, 1.5), "orientation": "AB"},
            {"crop": crop(0.1, 0.2, 0.7, 0.9, 1.5), "orientation": "AB", "width": 0, "height": 1067},
            # Missing edges must not be filled in with a full-frame default.
            {"crop": {"left": 0.1, "top": 0.2, "right": 0.7}, "orientation": "AB"},
            {"crop": {}, "orientation": "AB"},
            # An inverted rectangle must not be silently turned the right way round.
            {"crop": crop(0.8, 0.2, 0.3, 0.9), "orientation": "AB"},
            {"crop": crop(0.1, 0.9, 0.7, 0.2), "orientation": "BA"},
            {"crop": {"left": 0.1, "top": 0.2, "right": 0.7, "bottom": 0.9, "angleDegrees": "tilted"}, "orientation": "AB"},
            # A turned crop whose corner falls outside the photo.
            {"crop": crop(0.0, 0.0, 1.0, 1.0, 5.0), "orientation": "AB", "width": 1600, "height": 1067},
            {"crop": crop(0.02, 0.3, 0.7, 0.99, -8.0), "orientation": "CB", "width": 1600, "height": 1067},
            # The whole photo, not turned, is a valid crop.
            {"crop": crop(0.0, 0.0, 1.0, 1.0), "orientation": "DA", "width": 1600, "height": 1067},
        ],
    )
    assert isinstance(results[0], str) and "Unsupported orientation" in results[0], results[0]
    assert isinstance(results[1], str) and "Preview size" in results[1], results[1]
    assert isinstance(results[2], str) and "Preview size" in results[2], results[2]
    assert isinstance(results[3], str) and "Invalid crop" in results[3], results[3]
    assert isinstance(results[4], str) and "Invalid crop" in results[4], results[4]
    assert isinstance(results[5], str) and "Invalid crop" in results[5], results[5]
    assert isinstance(results[6], str) and "Invalid crop" in results[6], results[6]
    assert isinstance(results[7], str) and "Invalid crop" in results[7], results[7]
    assert isinstance(results[8], str) and "outside the photo" in results[8], results[8]
    assert isinstance(results[9], str) and "outside the photo" in results[9], results[9]
    assert results[10] == crop(0.0, 0.0, 1.0, 1.0), results[10]


def main():
    lua = find_lua()
    if lua is None:
        print("SKIP: no lua5.1/luajit/lua on PATH; crop geometry checks not run")
        return 0
    test_every_orientation_is_supported(lua)
    test_unrotated_crops_map_exactly(lua)
    test_angle_sign_follows_lightroom(lua)
    test_lightroom_shows_the_rectangle_the_engine_found(lua)
    test_bad_input_is_refused(lua)
    print("Crop geometry checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
