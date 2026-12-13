#!/usr/bin/env python3
"""Boundary accuracy regressions; generated frames have known exposed edges."""
import math
import json
import subprocess
import tempfile
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "RollPrep.lrplugin/engine_py"))
from rollprep.detection import detect_auto_evaluation, detect_candidate_evaluation
from rollprep.geometry import Candidate, WorkingImage
from rollprep.batch import stabilize_roll
from rollprep.profiles import format_preset
from rollprep.refinement import crop_from_candidate_with_diagnostics
from rollprep.squares import strip_square


def frame_image(ratio, margin=6, angle=0.0, long_side=300):
    fw, fh = (long_side, round(long_side / ratio)) if ratio >= 1 else (round(long_side * ratio), long_side)
    width, height = fw + 2 * margin, fh + 2 * margin
    values = []
    co, si = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    for y in range(height):
        for x in range(width):
            dx, dy = x - (width - 1) / 2, y - (height - 1) / 2
            u, v = co * dx + si * dy + fw / 2, -si * dx + co * dy + fh / 2
            value = 0.88
            if 0 <= u < fw and 0 <= v < fh:
                # Smooth sky plus a strong internal rectangle: neither is film border.
                value = 0.32 + 0.07 * math.sin(u * .05) * math.cos(v * .04)
                if .30 * fw < u < .72 * fw and .24 * fh < v < .76 * fh:
                    value = 0.82
            values.append(value)
    return WorkingImage(width, height, values, "synthetic"), (margin, margin, margin + fw, margin + fh)


def test_holder_and_rebate():
    # A black carrier creates a much stronger step than the inner boundary
    # of the bright film base. Only the top edge has a narrow unexposed rim.
    candidate = Candidate(40, 16, 760, 496, 0, *([.9] * 7))
    settings = dict(format="auto", target="inside_image", insetMode="auto",
                    aspectLock=False, maskSafety="nlp_safe")
    for band in (0, 5, 12):
        image = WorkingImage(800, 520, [
            .02 if y < 16 else .78 if y < 16 + band else .31
            for y in range(520) for x in range(800)
        ], "synthetic")
        crop = crop_from_candidate_with_diagnostics(candidate, image, settings)[0]
        top = round(crop["top"] * image.height)
        assert 16 + band < top <= 16 + band + 4, (band, top)
        assert round(crop["bottom"] * image.height) == 494

    shadow = WorkingImage(800, 520, [
        .02 + .33 * max(0, min(6, y - 15)) / 6 for y in range(520) for x in range(800)
    ], "synthetic")
    crop = crop_from_candidate_with_diagnostics(candidate, shadow, settings)[0]
    assert 21 <= round(crop["top"] * shadow.height) <= 24

    results = [dict(id=str(i), status="ok", confidence=.93,
                    crop=dict(left=.05, top=.05, bottom=.95, right=.95, angleDegrees=0))
               for i in range(12)]
    results[0]["crop"].update(left=.01, right=.99)
    stabilize_roll(results, {"stabilizeRoll": True})
    assert results[0]["status"] == "skipped" and "crop" not in results[0]
    assert all(r["status"] == "ok" for r in results[1:])

    shifted = []
    for i in range(12):
        x = .31 if i < 3 else .15 + (i%3)*.02
        shifted.append(dict(id=str(i), status="ok", confidence=.66 if i == 2 else .92,
                            crop=dict(left=x, top=.04, bottom=.96, right=x+(.55 if i == 1 else .61),
                                      angleDegrees=0)))
    stabilize_roll(shifted, {"stabilizeRoll": True})
    assert [r["status"] for r in shifted[:3]] == ["ok", "skipped", "skipped"]
    assert shifted[0]["crop"]["left"] == .31


def test_deep_holder():
    from rollprep.refinement import tight_insets
    w, h = 800, 534
    for bottom in (False, True):
        for gap in (10, 14):
            top = 64-gap if bottom else 80
            c = Candidate(105, top, 690, top+390+gap, 0, *([.9]*7))
            row = [.73+.02*math.sin(x/19) for x in range(w)]
            holes = [1. if x%78 < 27 else .83 for x in range(w)]
            px = [.04]*(80*w)+holes*3+[.83]*((gap-3)*w)+row*(h-80-gap)
            if bottom:
                px = [v for i in reversed(range(h)) for v in px[i*w:(i+1)*w]]
            im = WorkingImage(w, h, px, "synthetic")
            trim = tight_insets(c, im)[3 if bottom else 1]
            assert gap+2 <= trim <= gap+5, (gap, bottom, trim)


def test_square_translation():
    positions = [.14, .22, .225, .235, .26, .315, .35, .32, .325, .29, .32, .31]
    samples = [dict(id=str(i), status="ok", confidence=.92,
                    crop=dict(left=x, top=.06, right=x+.585, bottom=.94, angleDegrees=0))
               for i, x in enumerate(positions)]
    samples[-1]["crop"]["right"] = .96
    stabilize_roll(samples, {"stabilizeRoll": True})
    assert samples[-1]["status"] == "skipped"
    assert [r["crop"]["left"] for r in samples if r.get("crop")] == positions[:-1]


def test_uneven_film_base():
    w, h = 756, 504
    im = WorkingImage(w, h, [
        .01 if x < 12 or not 12 <= y < 492 else .35+.10*math.sin(x/8) if 110 <= x < 590
        else .80 if 70 <= x < 110 and y < 170 else .94 if 70 <= x < 630 else .43
        for y in range(h) for x in range(w)
    ], "synthetic")
    c = strip_square(im, 10)
    assert c and c.best.boundary_valid and abs(c.best.left-110) <= 1 and abs(c.best.right-590) <= 1
    for y in [*range(12, 125), *range(379, 492)]:
        im.luma[y*w+70:y*w+630] = [.44]*560
    assert not strip_square(im, 10)


def test_soft_rail_with_reflection():
    w, h = 1200, 800
    row = [.01 if x < 42 else .60+.12*math.sin(x/19) if 339 <= x < 1008
           else .91 if 302 <= x < 1072 else .53 for x in range(w)]
    im = WorkingImage(w, h, [.01]*(67*w)+row*669+[.01]*(64*w), "synthetic")
    for start, levels in [(23, [.05, .19, .17, .05]), (60, [.04, .09, .19, .36, .39, .66, .88])]:
        for i, v in enumerate(levels):
            y = h-1-start-i
            im.luma[y*w:(y+1)*w] = [v]*w
    c = strip_square(im, 10)
    assert c and c.best.boundary_valid and abs(c.best.bottom-736) <= 3
    assert abs(c.best.left-339) <= 1 and abs(c.best.right-1008) <= 1


def test_off_center_square():
    w, h = 800, 534
    row = [.02 if x < 60 else .54 if x < 246 else .62+.18*math.cos(x/31) if 296 <= x < 770
           else .97 for x in range(w)]
    im = WorkingImage(w, h, [.02]*(21*w)+row*474+[.02]*(39*w), "synthetic")
    square = strip_square(im, 10)
    assert square and square.best.boundary_valid and abs(square.best.left-296) <= 1
    assert abs(square.best.right-770) <= 1
    for y in range(21, 495):
        im.luma[y*w+770:y*w+800] = [.52]*30
    assert not strip_square(im, 10)
    w, h = 756, 504
    im = WorkingImage(w, h, [
        1. if not 20 <= y < 484 and x % 42 < 16
        else .35+.1*math.sin(x/8) if 34 <= x < 534 else .85 if x < 580 else .43
        for y in range(h) for x in range(w)
    ], "synthetic")
    square = strip_square(im, 10)
    assert square and square.best.boundary_valid and abs(square.best.left-34) <= 1
    assert abs(square.best.right-534) <= 1


def test_scene_lines_in_full_frame():
    w, h = 800, 534
    im = WorkingImage(w, h, [
        .01 if not 17 <= y < 517 else .74 if not (27 <= y < 507 and 40 <= x < 760)
        else .65 if 132 <= x < 150 or 650 <= x < 669 else .35+.12*math.sin((x+2*y)/26)
        for y in range(h) for x in range(w)
    ], "synthetic")
    c = detect_auto_evaluation(im, 10).best
    assert c.boundary_valid and abs(c.left-40) <= 1 and abs(c.right-760) <= 1, c


def test_faint_first_frame():
    from rollprep.close import close_negative
    w, h = 800, 534
    for mirror in (False, True):
        for case in ("complete", "narrow", "missing", "pattern", "dark"):
            pixels = []
            for y in range(h):
                row = [.72] * w
                if 8 <= y < 526:
                    row[:8] = [.40 if case == "dark" else .99]*8
                    if case == "narrow":
                        row[2:8] = [.91] + [.72]*5
                    row[785:] = [.38]*15
                    if case == "pattern" and 40 <= y < 490:
                        row[766:785] = [.751 if u % 2 else .689 for u in range(766, 785)]
                    if 22 <= y < 510 and not (case == "missing" and y < 88):
                        row[34:766] = ([.38+.07*math.sin(x/11) for x in range(34, 766)]
                                       if 95 <= y < 412 else [.711]*732)
                else:
                    row = [.03]*w
                pixels.extend(row[::-1] if mirror else row)
            hit = close_negative(WorkingImage(w, h, pixels, "synthetic"), 10)
            if case in ("complete", "narrow"):
                assert hit
                c = hit.best
                assert c.left >= 34 and c.right <= 766 and c.top >= 22 and c.bottom <= 510
                assert c.right-c.left >= 724 and c.bottom-c.top >= 480
            else:
                assert not hit, case


def test_uneven_clear_film():
    from rollprep.close import close_negative
    w, h = 756, 504
    for flipped in (False, True):
        im = WorkingImage(w, h, [.75] * (w*h), "synthetic")
        for y in range(h):
            d = h-1-y if flipped else y
            for x in range(w):
                if not 4 <= d < 497:
                    value = .06
                elif d >= 484:
                    value = .795 if d < 491 else .75
                elif not 31 <= x < 735 or d < 13:
                    value = .766 if 27 <= x < 739 and d >= 9 else .75
                elif d >= 416:
                    value = .735 + .012*math.sin(1.59*d+.05*x) + .016*math.sin(.043*x)
                else:
                    value = .48 + .08*math.sin(.06*d+.04*x)
                im.luma[y*w+x] = value
        c = close_negative(im, 10).best
        assert (c.left, c.right) == (31, 735), c
        assert (c.top, c.bottom) == ((20, 491) if flipped else (13, 484)), c


def test_clear_step_and_pale_sky():
    from rollprep.close import close_negative
    from rollprep.refinement import tight_insets
    w, h = 756, 504
    c = Candidate(28, 10, 742, 487, 0, *([.9]*7))
    im = WorkingImage(w, h, [.73] * (w*h), "synthetic")
    for y in range(c.top, c.bottom):
        for x in range(c.left, c.right):
            im.luma[y*w+x] = .41 if x < 220 and y < c.bottom-8 else .60
    im.luma[(c.bottom+5)*w:] = [.13]*((h-c.bottom-5)*w)
    assert tight_insets(c, im)[3] <= 3
    im.luma[(c.bottom-5)*w:c.bottom*w] = [.73]*(5*w)
    assert tight_insets(c, im)[3] >= 6

    for y in range(h):
        for x in range(w):
            u, v = x-round(.004*(y-252)), y+round(.004*(x-378))
            im.luma[y*w+x] = (
                .02 if not 4 <= y < 492 else .78 if not (32 <= u < 735 and 15 <= v < 483)
                else .78-.014 if v >= 407 else .49+.051*math.sin((2*x+y)/30))
    c = close_negative(im, 10).best
    assert abs(c.angle_degrees - .23) <= .04 and 15 <= c.top <= 16 and 482 <= c.bottom <= 483, c


def test_large_preview_clearance():
    from rollprep.refinement import tight_insets
    from rollprep.squares import square_perforations
    w, h = 1200, 800
    c = Candidate(240, 40, 960, 760, 0, *([.9]*7))
    row = [.72]*239+[.35]*721+[.72]*240
    im = WorkingImage(w, h, [.72]*(40*w)+row*720+[.72]*(40*w), "synthetic")
    insets = tight_insets(c, im)
    assert 1 <= insets[0] <= 2 and list(insets[1:]) == [3, 3, 3], insets
    for y in [*range(40, 64), *range(736, 760)]:
        for x in range(240, 960):
            if x % 60 < 22:
                im.luma[y*w+x] = 1.
    assert square_perforations(im, c) == (69, 69)

    # A square camera scan can have both working dimensions over 810.
    # Keep the clean-edge reserve within the normal three-pixel limit.
    c = Candidate(6, 6, 1006, 1006, 0, *([.9]*7))
    margin = [.88] * (6*1012)
    row = [.88]*6 + [.35]*1000 + [.88]*6
    im = WorkingImage(1012, 1012, margin + row*1000 + margin, "synthetic")
    assert tight_insets(c, im) == [3]*4


def test_square_film_band():
    from rollprep.refinement import tight_insets
    c = Candidate(110, 10, 530, 430, 0, *([.9] * 7))
    for ramp in (False, True):
        image = WorkingImage(640, 440, [
            .01 if y < 10 else .035*(y-9) if ramp and y < 16 else
            .53 if y == 16 and x % 20 < 4 else .2
            for y in range(440) for x in range(640)
        ], "synthetic")
        inset = tight_insets(c, image)[1]
        assert 6 <= inset <= 8 if ramp else inset <= 3, inset
    partial = WorkingImage(640, 440, [
        .01 if y < 10 else .81 if 110 <= x < 220 and y < 12 else
        .68 if 220 <= x < 330 and y < 21 else .2
        for y in range(440) for x in range(640)
    ], "synthetic")
    assert 5 <= tight_insets(c, partial)[1] <= 6
    for texture in (True, False):
        image = WorkingImage(640, 440, [
            .02 if y < 10 else .31 if y >= 19 else
            .86+.11*math.sin(.35*x) if texture else .72+.25*x/640
            for y in range(440) for x in range(640)
        ], "synthetic")
        inset = tight_insets(c, image)[1]
        assert inset <= 3 if texture else inset >= 11, (texture, inset)
    for band in (False, True):
        def pixel(x, y):
            if y < 10:
                return .02
            if not band:
                return (.73 if x < 370 else .51) if y < 19 else .31
            if y < 12:
                return .74
            if y >= 24:
                return .31
            if x < 304:
                return .48
            return .34 if x < 405 and y >= 19 else .73

        im = WorkingImage(640, 440, [pixel(x, y) for y in range(440) for x in range(640)], "synthetic")
        inset = tight_insets(c, im)[1]
        assert (4 <= inset <= 6 if band else inset <= 3), (band, inset)


def close_negative_fixture():
    w, h = 756, 504
    pixels = []
    for y in range(h):
        for x in range(w):
            u, v = round(x+.008*(y-252)), round(y-.008*(x-378))
            if not 10 <= y < 494:
                value = .03
            elif x < 23 or (not 16 <= y < 488 and x % 120 < 26):
                value = .99
            elif 33 <= u < 723 and 22 <= v < 482:
                value = .716 if v < 50 and u > 260 else .36+.08*math.cos(x/15)
            else:
                value = .72
            pixels.append(value)
    return WorkingImage(w, h, pixels, "synthetic")


def test_native_square_hole_guard():
    """Choosing 6x6 must retain Auto's check for holes inside the cut."""
    from test_engine_py import write_bmp
    w, h = 756, 504
    with tempfile.TemporaryDirectory() as tmp_name:
        root = Path(tmp_name)
        paths = []
        for value in (212, 254):
            path = root / f"square-{value}.bmp"
            row = [(round(255*(.35+.1*math.sin(x/8))) if 110 <= x < 590 else
                    217 if 70 <= x < 630 else 110,)*3 for x in range(w)]
            band = row.copy()
            band[160:168] = [(value,)*3]*8
            rail = [(8,)*3]*w
            pixels = [rail if not 12 <= y < 492 else band if y % 32 < 13 else row for y in range(h)]
            write_bmp(path, w, h, pixels)
            paths.append({"id": str(value), "path": str(path)})
        manifest = root / "square.json"
        for name in ("auto", "6x6"):
            manifest.write_text(json.dumps({"version": 1, "settings": {
                "format": name, "target": "inside_image", "insetMode": "auto",
                "minConfidence": .65, "maxRotationDegrees": 10, "aspectLock": True,
            }, "photos": paths}))
            scene, holes = json.loads(subprocess.check_output([
                str(ROOT / "engine/target/release/rollprep-engine"), str(manifest)
            ]))["results"]
            assert scene["status"] == "ok", (name, scene)
            assert "crop" not in holes, (name, holes)


def test_native_close_gate():
    from test_engine_py import write_bmp
    image = close_negative_fixture()
    with tempfile.TemporaryDirectory() as tmp_name:
        path = Path(tmp_name) / "close.bmp"
        pixels = [[(round(image.px(x, y)*255),)*3 for x in range(image.width)]
                  for y in range(image.height)]
        write_bmp(path, image.width, image.height, pixels)
        manifest = path.with_suffix(".json")
        for name in ("auto", "35mm"):
            manifest.write_text(json.dumps({"version": 1, "settings": {
                "format": name, "target": "inside_image", "insetMode": "auto",
                "minConfidence": .65, "maxRotationDegrees": 10, "saveCandidates": True,
            }, "photos": [{"id": "1", "path": str(path)}]}))
            result = json.loads(subprocess.check_output([
                str(ROOT / "engine/target/release/rollprep-engine"), str(manifest)
            ]))["results"][0]
            assert result["status"] == "ok" and result["diagnostics"]["evaluatedAngleCount"] == 1, name
            assert abs(result["crop"]["angleDegrees"]+.46) < .09


def test_close_negative():
    image = close_negative_fixture()
    w, pixels = image.width, image.luma
    result = detect_auto_evaluation(image, 10)
    assert result and result.evaluated_angle_count == 1, result
    frame = result.best
    explicit = detect_candidate_evaluation(image, 10, format_preset({"format": "35mm"}))
    assert explicit and explicit.evaluated_angle_count == 1 and explicit.best == frame
    assert frame.boundary_valid and frame.confidence >= .65
    assert abs(frame.angle_degrees + .46) < .09, frame
    for pos, ref in zip((frame.left, frame.top, frame.right, frame.bottom), (33, 22, 723, 482)):
        assert abs(pos-ref) <= 2, frame
    from rollprep.close import close_negative
    for row in range(0, len(pixels), w):
        pixels[row+639:row+w] = [pixels[row+638]] * (w-639)
    assert close_negative(image, 10) is None


def test_masked_soft_edges():
    from rollprep.close import _masked_negative
    w, h = 800, 534
    for pitch in (78, 81):
        im = WorkingImage(w, h, [.03]*(w*h), "synthetic")
        for y in range(55, 475):
            for x in range(w):
                if y < 60 and x%pitch < 27:
                    z = .98
                elif 68 <= y < 464 and 145 <= x < 739:
                    d = min(x-145, 738-x, y-68, 463-y, 48)
                    z = .695-(d/48)*(.24+.07*math.sin(x/19))
                else:
                    z = .72
                im.luma[y*w+x] = z
        hit = _masked_negative(im, 10)
        assert bool(hit) == (pitch == 78), pitch
        if hit:
            c = hit.best
            assert (c.left, c.top, c.right, c.bottom) == (145, 68, 739, 464)


def test_masked_corner():
    from rollprep.close import _masked_negative
    w, h = 800, 534
    im = WorkingImage(w, h, [.03]*(w*h), "synthetic")
    for y in range(55, 475):
        for x in range(w):
            end = 462 if x < 219 else 464
            if y < 60 and x%78 < 27:
                z = .98
            elif 68 <= y < end and 145 <= x < 739:
                z = .38+.07*math.sin(x/19)
            else:
                z = .72
            im.luma[y*w+x] = z
    c = _masked_negative(im, 10).best
    assert 461 <= c.bottom <= 462, c


def test_masked_full_gate():
    from rollprep.close import close_negative
    w, h = 800, 534
    for bottom in (False, True):
        for missing in (False, True):
            im = WorkingImage(w, h, [.03]*(w*h), "synthetic")
            for d in range(55, 475):
                y = h-1-d if bottom else d
                for x in range(w):
                    u, v = x-round(.008*(y-267)), y+round(.008*(x-400))
                    if d < 60 and x%78 < 27:
                        z = .98
                    elif 68 <= v < 464 and (u < 119 or u >= 145 and (missing or u < 739)):
                        z = .39+.07*math.sin(x/19)+(.15 if u > 541 else 0.)
                    else:
                        z = .71+.07*math.cos(y/37)
                    im.luma[y*w+x] = z
            hit = close_negative(im, 10)
            assert (hit is None) == missing
            if hit:
                c = hit.best
                assert abs(c.left-145) <= 2 and abs(c.right-739) <= 2
                assert abs(c.top-68) <= 2 and abs(c.bottom-464) <= 2
                assert abs(c.angle_degrees-.46) < .12 and c.confidence > .85
                assert not close_negative(im, 0)


def test_second_strip_translation():
    import copy
    results = [dict(id=str(i), status="ok", confidence=.92,
                    crop=dict(left=.035, top=.035, right=.965, bottom=.965, angleDegrees=0))
               for i in range(14)]
    for r, x in zip(results, [.09, .12, .15, .13, .115, .17]):
        r["crop"].update(left=x, right=x+.75, top=.125, bottom=.875)
    results[3]["confidence"] = .82
    results[4]["crop"]["right"] += .025
    results[5]["crop"].update(top=.085, bottom=.835)
    valid = copy.deepcopy(results)[::-1]
    stabilize_roll(valid, dict(stabilizeRoll=True))
    valid.reverse()
    assert valid[:3] == results[:3] and valid[6:] == results[6:]
    assert all(r["status"] == "skipped" for r in valid[3:6])
    repeated = copy.deepcopy(results)
    repeated[2]["id"] = repeated[1]["id"]
    stabilize_roll(repeated, dict(stabilizeRoll=True))
    assert all(r["status"] == "skipped" for r in repeated[:6])
    results[1]["confidence"] = .7
    stabilize_roll(results, dict(stabilizeRoll=True))
    assert all(r["status"] == "skipped" for r in results[:6])


def test_full_frame_translation():
    results = [dict(id=str(i), status="ok", confidence=.82 if i == 1 else .92,
                    crop=dict(left=.21 if i == 3 else .23 if i < 4 else .14,
                              right=.95 if i < 4 else .86, top=.16 if i == 2 else .14,
                              bottom=.88 if i == 2 else .86, angleDegrees=0))
               for i in range(16)]
    stabilize_roll(results, dict(stabilizeRoll=True))
    assert results[0]["status"] == "ok" and all(r["status"] == "skipped" for r in results[1:4])


def test_masked_strip():
    from rollprep.close import check_strip_sides
    w, h = 800, 534
    row = [.72 if not 125 <= x < 725 else .22 if x >= 705 else .42+.07*math.sin(x/19) for x in range(w)]
    for bottom in (False, True):
        for holes in (4, 5, 8):
            top = 74 if bottom else 60
            im = WorkingImage(w, h, [.05]*(top*w)+row*400+[.05]*((h-top-400)*w), "synthetic")
            for d in range(60, 65):
                y = h-1-d if bottom else d
                for i in range(holes):
                    start = y*w+46+(i+(i >= 3))*79
                    im.luma[start:start+28] = [.98]*28
            for right, valid in ((725, True), (525, False), (675, False), (705, False)):
                c = Candidate(125, top, right, top+400, 0, *([.9]*7))
                check_strip_sides(im, c)
                assert c.boundary_valid == (valid or holes < 5), (holes, bottom, right)


def test_partial_row_of_holes():
    from rollprep.close import check_strip_sides
    w, h = 800, 534
    row = [.42+.12*math.sin(x/19) if 40 <= x < 760 else .72 for x in range(w)]
    for bottom in (False, True):
        for holes in (4, 5, 8):
            im = WorkingImage(w, h, [.72]*(27*w)+row*480+[.72]*(27*w), "synthetic")
            for d in range(7, 11):
                y = h-1-d if bottom else d
                for i in range(holes):
                    start = y*w+46+i*95
                    im.luma[start:start+32] = [.94]*32
            for bounds, valid in (((40, 27, 760, 507), True), ((74, 27, 742, 507), False),
                                  ((15, 17, 786, 517), False), ((105, 15, 695, 519), False)):
                c = Candidate(*bounds, 0, *([.9]*7))
                check_strip_sides(im, c)
                assert c.boundary_valid == (valid or holes < 5), (holes, bounds)


def test_negative_gap():
    from rollprep.close import check_strip_sides
    w, h = 800, 534
    for mirror in (False, True):
        for exposed in (False, True):
            row = [.64 if x < 86 else .41+.12*math.sin(x/19) if x < 640 or x >= 716
                   else .638 if exposed and x < 686 else .64 for x in range(w)]
            im = WorkingImage(w, h, [.64]*(56*w)+(row[::-1] if mirror else row)*400+[.64]*(78*w), "synthetic")
            im.luma[:41*w] = [.01]*(41*w)
            for y in range(41, 46):
                for i in range(8):
                    start = y*w+46+i*79
                    im.luma[start:start+28] = [.98]*28
            l, r = (84, 714) if mirror else (86, 716)
            c = Candidate(l, 56, r, 456, 0, *([.9]*7))
            check_strip_sides(im, c)
            assert c.boundary_valid == exposed
            if exposed:
                assert 684 <= (w-c.left if mirror else c.right) <= 686
    for neighbor, base in ((False, .93), (True, .93), (False, .68), (True, .68)):
        im = WorkingImage(w, h, [
            .02 if x < 40 or not 28 <= y < 508 else (.5 if neighbor else .02) if x >= 760
            else .46+.1*math.sin(x/14) if 135 <= x < 615 and 58 <= y < 478 else base
            for y in range(h) for x in range(w)
        ], "synthetic")
        c = Candidate(40, 28, 760, 508, 0, *([.9]*7))
        check_strip_sides(im, c)
        assert c.boundary_valid != neighbor


def test_narrow_base():
    from rollprep.close import close_negative, check_strip_sides, _Line
    line = _Line(.72, .9, .002, 1., [(8*(i-35.5), 6 if i < 68 else 7) for i in range(72)])
    assert line.depth(0) == 6 and line.corner_depth(0, 1, 720) == line.corner_depth(0, -1, 720) == 7
    w, h = 808, 538
    for bottom in (False, True):
        im = WorkingImage(w, h, [.69]*(w*h), "synthetic")
        for d in range(5, 532):
            y = h-1-d if bottom else d
            for x in range(10, 799):
                im.luma[y*w+x] = .10 if 57 <= d < 61 else .41+.12*math.cos((2*d+x)/31)
        hit = close_negative(im, 10)
        assert hit
        c = hit.best
        assert (c.left, c.right) == (10, 799)
        assert (c.top, c.bottom) == ((6, 533) if bottom else (5, 532))
        pale = WorkingImage(w, h, [.95 if v == .69 else v for v in im.luma], "synthetic")
        assert not close_negative(pale, 10)
        for d in range(5):
            y = h-1-d if bottom else d
            im.luma[y*w+10:y*w+799] = [.32]*789
        assert not close_negative(im, 10)
        check_strip_sides(im, c)
        assert not c.boundary_valid


def test_bright_gate():
    from rollprep.close import close_negative
    w, h = 808, 538
    for base in (.967, 1.):
        pixels = [base] * (w*h)
        for y in range(7, 529):
            for x in range(10, 794):
                pixels[y*w+x] = .81 if x < 124 else .54+.18*math.sin((x+2*y)/26)
        image = WorkingImage(w, h, pixels, "synthetic")
        hit = close_negative(image, 10)
        assert hit and hit.best.boundary_valid and hit.best.confidence > .65
        c = hit.best
        assert (c.left, c.top, c.right, c.bottom) == (10, 7, 794, 529)
        clipped = pixels.copy()
        for y in range(7, 529):
            clipped[y*w+794:(y+1)*w] = [pixels[y*w+793]]*(w-794)
        assert not close_negative(WorkingImage(w, h, clipped, "clipped"), 10)
        # A second band of flat film inside the white border.
        for y in range(7, 529):
            for x in range(10, 794):
                if not (20 <= y < 516 and 30 <= x < 774):
                    pixels[y*w+x] = .72
        hit = close_negative(image, 10)
        if hit:
            c = hit.best
            assert c.left >= 30 and c.top >= 20 and c.right <= 774 and c.bottom <= 516


def test_faint_bowed_gate():
    from rollprep.close import close_negative
    w, h = 800, 534
    pixels = []
    for y in range(h):
        for x in range(w):
            u, v = x-.009*(y-267), y+.009*(x-400)
            top = 18+6*((x-400)/375)**2
            value = .72
            if not 5 <= y < 529:
                value = .02
            elif 24 <= u < 774 and top <= v < 518:
                value = .44+.07*math.sin(x/12.) if 120 <= v < 410 else .714
            pixels.append(value)
    hit = close_negative(WorkingImage(w, h, pixels, "synthetic"), 10)
    assert hit and 23 <= hit.best.top <= 26
    for y in range(5, 42):
        for x in range(w):
            u, v = x-.009*(y-267), y+.009*(x-400)
            row = 18-round(.009*(x-400))
            pixels[y*w+x] = (.687 if x % 10 < 2 and row+3 <= y < row+6 else
                             .714 if 24 <= u < 774 and v >= 18 else .72)
    hit = close_negative(WorkingImage(w, h, pixels, "synthetic"), 10)
    assert hit and hit.best.top <= 21


def test_faint_sampling():
    from rollprep.close import close_negative
    w, h = 810, 540
    for missing in (False, True):
        pixels = []
        for y in range(h):
            for x in range(w):
                u, v = x-round(.009*(y-270)), y+round(.009*(x-405))
                value = .72
                if not 5 <= y < 535:
                    value = .02
                elif 24 <= u < 780 and 18 <= v < 522 and not (y >= 416 and (missing or x % 9 == 0)):
                    value = .44+.07*math.sin(x/12.) if 121 <= v < 410 else .714
                pixels.append(value)
        hit = close_negative(WorkingImage(w, h, pixels, "synthetic"), 10)
        if missing:
            assert not hit, "a blank side cannot be recovered"
        else:
            assert hit and 518 <= hit.best.bottom <= 521 and hit.best.boundary_valid


def test_faint_diverging_edges():
    from rollprep.close import close_negative
    w, h = 800, 534
    for missing, top, end, expected in [(0, 18, 518, 514), (6, 18, 518, 513),
                                        (0, 22, 516, 512), (0, 32, 516, None)]:
        pixels = []
        for y in range(h):
            for x in range(w):
                u, v = x-round(.009*(y-267)), y+round(.009*(x-400))
                bottom = end-round(.003*(x-400))
                value = .72
                if not 5 <= y < 529:
                    value = .02
                elif 24 <= u < 774 and v >= top and y < bottom and not (y > 410 and x % 10 < missing):
                    value = .44+.07*math.sin(x/12.) if 120 <= v < 410 else .714
                pixels.append(value)
        hit = close_negative(WorkingImage(w, h, pixels, "synthetic"), 10)
        if expected is None:
            assert not hit, "unusually short gate"
        else:
            assert hit and hit.best.bottom == expected


def test_bowed_edge_under_shadow():
    from rollprep.close import close_negative
    w, h = 1200, 800
    image = WorkingImage(w, h, [.72]*(w*h), "synthetic")
    row = [.4+.1*math.sin(x/18) if 46 <= x < 1171 else .72 for x in range(w)]
    for y in range(12):
        image.luma[y*w:(y+1)*w] = [.02]*w
        image.luma[(h-1-y)*w:(h-y)*w] = [.02]*w
    for y in range(20, 775):
        image.luma[y*w:(y+1)*w] = row
        if y < 26:
            for x in range(46, 1171):
                if y < 20+round(min(1, max(0, (x-170)/420))*6):
                    image.luma[y*w+x] = .72-.08*max(0, min(1, (x-540)/160))*min(1, (y-13)/12)
    assert 25 <= close_negative(image, 10).best.top <= 28
    image.luma.reverse()
    assert 25 <= h-close_negative(image, 10).best.bottom <= 28


def test_faint_subject_before_lettering():
    from rollprep.close import close_negative
    w, h = 800, 534
    for mirror in (False, True):
        image = WorkingImage(w, h, [
            .02 if not 5 <= y < 529 else .72 if not (24 <= x < 774 and 18 <= y < 518) else
            .36+.07*math.sin(x/12.) if x >= 34 and 100 <= y < 440 else
            .681 if x >= 27 and 100 <= y < 430 and y % 14 < 3 else .714
            for y in range(h) for x in (reversed(range(w)) if mirror else range(w))
        ], "synthetic")
        c = close_negative(image, 10).best
        assert abs((w-c.right if mirror else c.left)-24) <= 3 and abs(c.top-18) <= 3


def test_faint_gate():
    from rollprep.close import close_negative
    w, h = 800, 534
    for missing in (False, True):
        pixels = []
        for y in range(h):
            for x in range(w):
                u, v = x-round(.009*(y-267)), y+round(.009*(x-400))
                value = .72
                if not 5 <= y < 529:
                    value = .02
                elif 24 <= u < 774 and 18 <= v < 518:
                    if 120 <= v < 410:
                        value = .44+.07*math.sin(x/12.)
                    elif not missing or v < 410:
                        value = .714
                pixels.append(value)
        hit = close_negative(WorkingImage(w, h, pixels, "synthetic"), 10)
        if missing:
            assert hit is None
        else:
            assert hit and hit.best.boundary_valid and hit.best.confidence >= .65
            c = hit.best
            assert abs(c.angle_degrees-.52) <= .18, c
            assert max(abs(p-q) for p, q in zip((c.left, c.top, c.right, c.bottom),
                                                (24, 18, 774, 518))) <= 3, c
        tips = [.98 if x%99 < 35 else .72 if x%99 < 56 else .20 for x in range(w)]
        pixels[529*w:] = tips*(h-529)
        hit = close_negative(WorkingImage(w, h, pixels, "synthetic"), 10)
        assert (hit is None) == missing
        if hit:
            assert abs(hit.best.bottom-518) <= 3 and abs(hit.best.top-18) <= 3
    image = WorkingImage(w, h, [
        .02 if not 5 <= y < 529 else
        .36+.07*math.sin(x/12.) if 42 <= x < 774 and 100 <= y < 440 else
        .714 if 24 <= x < 774 and 18 <= y < 518 else .72
        for y in range(h) for x in range(w)
    ], "synthetic")
    hit = close_negative(image, 10)
    assert hit and abs(hit.best.left-24) <= 3 and abs(hit.best.right-774) <= 3
    from rollprep.detection import _holder_mismatch
    assert not _holder_mismatch(image, hit.best)
    holder = Candidate(24, 5, 774, 529, 0, *([.9]*7))
    assert _holder_mismatch(image, holder)
    holder.left = 76
    assert _holder_mismatch(image, holder)
    image.luma[:] = [.72]*(w*h)
    assert not _holder_mismatch(image, holder)


def test_fogged_gate():
    from rollprep.close import close_negative
    w, h = 756, 504
    for cutoff in (False, True):
        pixels = []
        for y in range(h):
            for x in range(w):
                u, v = x-round(.006*(y-252)), y+round(.006*(x-378))
                inside = 15 <= v < 489
                if u < 116 and v < 472:
                    step = inside and u >= 22 and (v < 150 or (not cutoff and v > 338))
                    value = .32-.001*u-(.09 if step else 0)
                elif inside and 22 <= u < 733:
                    value = .41+.1*math.sin(x/19.)
                else:
                    value = .80
                pixels.append(value)
        frame = close_negative(WorkingImage(w, h, pixels, "synthetic"), 10)
        if cutoff:
            assert frame is None
        else:
            assert frame and abs(frame.best.angle_degrees-.34) <= .1
            c = frame.best
            assert max(abs(p-q) for p, q in zip((c.left, c.top, c.right, c.bottom),
                                                (22, 15, 733, 489))) <= 2, c


def test_pale_sky():
    from rollprep.close import close_negative
    w, h = 800, 534
    for mirror in (False, True):
        for detail in (True, False):
            image = WorkingImage(w, h, [.70]*(w*h), "synthetic")
            for y in range(27, 507):
                for x in range(50, 770):
                    col = w-1-x if mirror else x
                    wall = x >= 59 or (detail and x >= 54 and y < 130)
                    image.luma[y*w+col] = .45+.07*math.sin(x/19) if wall else .68
            c = close_negative(image, 10).best
            edge = w-c.right if mirror else c.left
            assert abs(edge-(50 if detail else 59)) <= 1, (detail, edge)


def test_soft_sky_before_wall():
    from rollprep.close import close_negative
    w, h = 800, 534
    for mirror in (False, True):
        for broken in (True, False):
            image = WorkingImage(w, h, [.70]*(w*h), "synthetic")
            for y in range(27, 507):
                for x in range(50, 770):
                    col = w-1-x if mirror else x
                    if x >= 59 or (x >= 54 and y < 130):
                        value = .45+.07*math.sin(x/19)
                    elif broken and 205 <= y < 328:
                        value = .70
                    elif y < 118 or x >= 52:
                        value = .676
                    else:
                        value = .70-.008*(x-49)
                    image.luma[y*w+col] = value
            c = close_negative(image, 10).best
            edge = w-c.right if mirror else c.left
            assert abs(edge-(59 if broken else 50)) <= 1, (broken, edge)


def test_signed_gate():
    from rollprep.close import close_negative
    w, h = 808, 538
    pixels = [.81] * (w*h)
    for y in range(27, 532):
        for x in range(41, 800):
            pixels[y*w+x] = .41 if x < 57 else .21+.09*math.sin(x/35)
    image = WorkingImage(w, h, pixels, "synthetic")
    frame = close_negative(image, 10)
    assert frame and abs(frame.best.left-41) <= 1 and abs(frame.best.right-800) <= 1
    for row in range(27*w, 532*w, w):
        pixels[row+800:row+w] = [pixels[row+799]]*8
    assert close_negative(image, 10) is None

    for y in range(h):
        for x in range(w):
            if not 20 <= y < 518:
                v = .02
            elif (39 <= y < 79 or 459 <= y < 499) and x % 69 < 29:
                v = .99
            elif 124 <= x < 661 and 90 <= y < 448:
                v = (.714 if 250 <= y < 380 else .665) if x >= 644 else .42+.08*math.sin(y/13)
            elif 90 <= y < 448 and not 96 <= x < 695:
                v = .36
            else:
                v = .72
            pixels[y*w+x] = v
    frame = detect_auto_evaluation(image, 10)
    assert frame and frame.evaluated_angle_count == 1
    c = frame.best
    for edge, expected in zip((c.left, c.top, c.right, c.bottom), (124, 90, 661, 448)):
        assert abs(edge-expected) <= 1, c
    assert c.boundary_valid and c.confidence >= .65


def test_auto_angle_search():
    image, _ = frame_image(1.5, margin=24, long_side=288)
    level = detect_auto_evaluation(image, 10)
    assert level and level.best.boundary_valid and abs(level.best.angle_degrees) < .1
    assert level.evaluated_angle_count <= 11, level.evaluated_angle_count
    image, _ = frame_image(1.5, margin=24, long_side=288, angle=6)
    tilted = detect_auto_evaluation(image, 10)
    assert tilted and tilted.evaluated_angle_count >= 21 and tilted.best.boundary_valid
    assert abs(abs(tilted.best.angle_degrees) - 6) < .3, tilted.best


def test_square_thin_horizontal_gap():
    from rollprep.refinement import tight_insets
    for w, h, reserve in ((756, 504, 2), (1200, 800, 3)):
        l = w//5
        r = l+h-10
        c = Candidate(l, 5, r, h-5, 0, *([.9]*7))
        for bottom in (False, True):
            image = WorkingImage(w, h, [.4]*(w*h), "synthetic")
            side = 3 if bottom else 1
            x = l if bottom else r-h//6

            def paint(start, stop, count):
                for d in range(start, stop):
                    offset = (h-1-d if bottom else d)*w+x
                    image.luma[offset:offset+count] = [.8]*count

            paint(5, 5+reserve, h//6)
            assert tight_insets(c, image)[side] == reserve
            paint(2, 5, h//36)
            assert tight_insets(c, image)[side] == reserve
            paint(2, 5, h//6)
            assert tight_insets(c, image)[side] == reserve+2


def test_unlocked_square_gap():
    w, h = 756, 504
    c = Candidate(110, 12, 590, 492, 0, *([.9]*7))
    values = [.03]*(w*h)
    for y in range(12, 492):
        row = [.43]*70 + [.85]*40 + [.35]*480 + [.85]*40 + [.43]*(w-630)
        row[110:113] = [.85 if y < 28 else .55]*3
        row[113] = .1
        values[y*w:(y+1)*w] = row
    im = WorkingImage(w, h, values, "synthetic")

    def sides(fmt):
        settings = dict(format=fmt, target="inside_image", insetMode="auto", aspectLock=False)
        crop = crop_from_candidate_with_diagnostics(c, im, settings)[0]
        return tuple(round(crop[k]*w) for k in ("left", "right"))

    assert sides("auto") == (112, 588)
    for y in range(388, 492):
        values[y*w+110:y*w+113] = [.85]*3
    for y in range(12, 96):
        values[y*w+588:y*w+590] = [.85]*2
    for fmt in ("auto", "6x6"):
        assert sides(fmt) == (115, 586), (fmt, sides(fmt))


def test_square_open_strip():
    from rollprep.squares import _gap_slope, _narrow_gap, _rail, square_perforations
    w, h = 756, 504
    for holes in (False, True):
        pixels = [.03] * (w*h)
        for y in range(12, 492):
            for x in range(w):
                if holes and not 34 <= y < 470 and x % 40 < 16:
                    value = 1.
                elif 110 <= x < 590:
                    value = .35+.1*math.sin(x/8)
                else:
                    value = .85 if 70 <= x < 630 else .43
                pixels[y*w+x] = value
        image = WorkingImage(w, h, pixels, "synthetic")
        square = strip_square(image, 10)
        assert square and square.best.boundary_valid
        c = square.best
        assert abs(c.left-110) <= 1 and abs(c.right-590) <= 1
        if not holes:
            for value in (.83, .995):
                marked = WorkingImage(w, h, pixels.copy(), "synthetic")
                for y in range(12, 492):
                    if y % 32 < 13:
                        marked.luma[y*w+160:y*w+168] = [value]*8
                assert strip_square(marked, 10).best.boundary_valid == (value < .85)
            closed = pixels[:]
            for y in range(12, 492):
                closed[y*w:y*w+12] = [.01]*12
            test = WorkingImage(w, h, closed[:], "synthetic")
            for y in range(12, 492):
                test.luma[y*w+110:y*w+170] = [.8476]*60
            faint = strip_square(test, 10)
            assert faint and abs(faint.best.left-110) <= 1
            for y in range(12, 492):
                test.luma[y*w+110:y*w+170] = [.85]*60
            assert strip_square(test, 10) is None
            dusty = WorkingImage(w, h, closed[:], "synthetic")
            for y in range(12, 492):
                dusty.luma[y*w+70:y*w+107] = [.38]*37
                if y % 4 == 0:
                    dusty.luma[y*w+107:y*w+110] = [.51]*3
            gap = _narrow_gap(dusty, (.8, 590, .85), 480, 0, 1)
            assert gap and abs(gap[0][1]-110) <= 1 and abs(gap[0][2]-.85) < .02
            for i, level in enumerate((.07, .26, .40, .73, .92), 10):
                test.luma[i*w+12:(i+1)*w] = [level]*(w-12)
            rail = _rail(test, False)
            assert rail and 12 <= rail[0] <= 14
            for y in range(12, 24):
                closed[y*w+12:(y+1)*w] = [.35 if y < 20 else .93]*(w-12)
            assert strip_square(WorkingImage(w, h, closed, "synthetic"), 10) is None
            conflict = pixels[:]
            for y in range(12, 492):
                left = 115 if y > 320 else 110
                right = round(590-.007*(y-252))
                for x in range(96, 610):
                    conflict[y*w+x] = .4+.09*math.sin(x/8) if left <= x < right else .85
            fit = strip_square(WorkingImage(w, h, conflict, "synthetic"), 10)
            assert fit and abs(fit.best.angle_degrees+.4) <= .1
            pixels[:12*w] = pixels[12*w:13*w]*12
            assert strip_square(image, 10) is None
            for y in range(12, 492):
                length = min(14, max(0, y-180)//10)
                pixels[y*w+590-length:y*w+590] = [.85]*length
            assert _gap_slope(image, 590, -1) is None
            continue
        for locked in (True, False):
            settings = dict(format="auto", target="inside_image", insetMode="auto", aspectLock=locked)
            crop = crop_from_candidate_with_diagnostics(c, image, settings)[0]
            l, t, r, b = [round(crop[k]*dim) for k, dim in zip(
                ("left", "top", "right", "bottom"), (w, h, w, h))]
            assert 35 <= t <= 39 and 465 <= b <= 469, crop
            if locked:
                assert r-l == b-t
            else:
                assert 111 <= l <= 114 and 586 <= r <= 589, crop
        for profile, edge in [
            ((.65, .64, .64, .62, .56, .50, .49, .49), 41),
            ((.80, .78, .72, .44, .24, .22, .21, .21), 37),
        ]:
            halo = WorkingImage(w, h, pixels[:], "synthetic")
            for y, value in enumerate(profile, 34):
                halo.luma[y*w+154:y*w+182] = [value]*28
            assert square_perforations(halo, c) == (edge, 37)
        pixels[34*w+165:34*w+168] = [.99]*3
        pixels[44*w+165:44*w+178] = [.99]*13
        assert square_perforations(image, c) == (38, 37)
        pixels[470*w:492*w] = pixels[469*w:470*w]*22
        assert strip_square(image, 10) is None


def test_square_shadow_rail():
    w, h = 756, 504
    pixels = [.03]*(w*h)
    for y in range(12, 492):
        for x in range(12, w):
            if 110 <= x < 590:
                t = min(1., max(0., (y-24)/14.))
                v = (1-t)*.105 + t*(.35+.10*math.sin(x/8))
            else:
                v = .85 if 70 <= x < 630 else .43
            pixels[y*w+x] = v
    im = WorkingImage(w, h, pixels, "synthetic")
    hit = strip_square(im, 10)
    assert hit and hit.best.boundary_valid and 12 <= hit.best.top <= 15
    for y in range(12):
        pixels[y*w+110:y*w+590] = [.105]*480
    hit = strip_square(im, 10)
    assert not hit or not hit.best.boundary_valid


def test_square_missing_rail():
    from rollprep.squares import square_perforations
    w, h = 756, 504
    for holes in (False, True):
        pixels = []
        right = 610 if holes else 602
        for y in range(h):
            for x in range(w):
                if holes and not 20 <= y < 484 and x % 42 < 16:
                    value = 1.
                elif not holes and (y < 12 or x < 12):
                    value = .01
                elif 110 <= x < right and (holes or y < 498):
                    value = .35+.10*math.sin(x/8)
                elif 70 <= x < 660:
                    value = .72 if holes and x >= 610 and y < 270 else .85
                else:
                    value = .43
                pixels.append(value)
        im = WorkingImage(w, h, pixels, "synthetic")
        hit = strip_square(im, 10)
        assert hit and hit.best.boundary_valid
        c = hit.best
        assert abs(c.left-110) <= 1 and abs(c.right-right) <= 1
        if holes:
            assert square_perforations(im, c) == (23, 23)
            pixels[:20*w] = pixels[20*w:21*w]*20
            assert strip_square(im, 10) is None
            for offset in (21, 0):
                pixels[:w] = pixels[20*w:21*w]
                for x in range(110, 510):
                    if (x+offset) % 42 < 13:
                        pixels[x] = 1.
                hit = strip_square(im, 10)
                if offset:
                    assert not hit
                else:
                    assert hit
                    a, b = square_perforations(im, hit.best)
                    assert 4 <= a <= 8 and b == 23
        else:
            assert abs(c.bottom-498) <= 1
            for y in range(498, 504):
                pixels[y*w+110:y*w+220] = [.39]*110
            partial = strip_square(im, 10)
            assert not partial or not partial.best.boundary_valid, "bottom corner cut off"
            pixels[498*w:] = pixels[497*w:498*w]*6
            cut = detect_auto_evaluation(im, 10)
            assert not cut or not cut.best.boundary_valid


def test_square_sloping_rails():
    w, h = 756, 504
    pixels = [.015]*(w*h)
    for y in range(h):
        for x in range(w):
            u, v = x+round(.029*(y-252)), y-round(.029*(x-378))
            if 20 <= v < 464:
                if 162 <= u < 605:
                    value = .32+.1*math.sin(x/12) if 213 <= u < 555 else .70
                else:
                    value = .78 if 121 <= u < 665 else .40
                pixels[y*w+x] = value
    frame = strip_square(WorkingImage(w, h, pixels, "synthetic"), 10)
    assert frame and abs(frame.best.left-162) <= 1 and abs(frame.best.right-605) <= 1
    assert abs(frame.best.angle_degrees+1.66) < .12


def test_shaded_corners():
    w, h = 756, 504
    for mirror in (False, True):
        for kind in ("step", "flat", "gradient"):
            pixels = [.01]*(w*h)
            for x in range(20, w):
                col = w-1-x if mirror else x
                drop = .45*(x >= 165) if kind == "step" else min(1., max(0., (x-150)/30)) if kind == "gradient" else 0.
                value = .59+.12*math.sin(x/19) if 260 <= x < 645 else (237-drop)/255 if x < 260 else .92
                for y in range(12, 492):
                    pixels[y*w+col] = value if 120 <= y < 384 else .67
            found = strip_square(WorkingImage(w, h, pixels, "synthetic"), 10)
            if kind == "step":
                assert found and found.best.boundary_valid and found.best.confidence >= .65
                c = found.best
                l, r = (w-c.right, w-c.left) if mirror else (c.left, c.right)
                assert 165 <= l <= 171 and abs(r-645) <= 1
            else:
                assert not found, kind


def test_square_faded_edges():
    w, h = 756, 504
    pixels = [.01]*(w*h)
    for y in range(12, 492):
        for x in range(20, w):
            base = 178 + (y*17 + x*7) % 3
            drop = int(180 <= x < 660 and y % 5 < 2)
            pixels[y*w+x] = .22 if 310 <= x < 470 and 165 <= y < 360 else (base-drop)/255
    image = WorkingImage(w, h, pixels, "synthetic")
    frame = strip_square(image, 10)
    assert frame and abs(frame.best.left-180) <= 1 and abs(frame.best.right-660) <= 1
    assert frame.best.boundary_valid and frame.best.confidence >= .65
    for y in range(12, 492):
        for x in range(660, w):
            pixels[y*w+x] -= int(y % 5 < 2)/255
    assert not strip_square(image, 10), "missing right edge"
    for y in range(12, 492):
        for x in range(660, w):
            pixels[y*w+x] += min(1., (x-660)/12)/255
    assert not strip_square(image, 10), "vignetting is not a step"


def test_square_partial_contrast():
    candidate = Candidate(110, 10, 530, 430, 0, *([.9] * 7))
    settings = dict(format="auto", target="inside_image", insetMode="auto", aspectLock=False)
    image = WorkingImage(640, 440, [
        .02 if y < 10 else .76 if y < 13 else .73 if x >= 360 and y < 20 else .50
        for y in range(440) for x in range(640)
    ], "synthetic")
    crop = crop_from_candidate_with_diagnostics(candidate, image, settings)[0]
    assert 14 <= round(crop["top"] * 440) <= 16, crop
    for sharp in (False, True):
        pixels = [.01]*(10*640) + [.69]*(430*640)
        for y in range(10, 25):
            for x in range(180, 310):
                step = 15+x%2
                pixels[y*640+x] -= .06*(y>=step) if sharp else .016*max(0, y+3-step)
        im = WorkingImage(640, 440, pixels, "synthetic")
        crop = crop_from_candidate_with_diagnostics(candidate, im, settings)[0]
        top = round(crop["top"]*440)
        assert (top>=17 if sharp else top<=13), (sharp, top)


def test_square_close_detail():
    settings = dict(format="auto", target="inside_image", insetMode="auto", aspectLock=True)
    for w, h in ((756, 504), (1200, 800)):
        span = h - 2 * (h//32)
        values = [.01]*(w*h)
        for y in range(h//32, h-h//32):
            dy = y+.5-h/2
            for x in range(12, w):
                d = x - w//4 - .35 - .0075*dy
                if d < -28 or d > span+28:
                    v = .39
                elif not 0 <= d < span:
                    v = .7
                elif .006*h < d < .03*h and abs(dy) < .21*h and y%24 < 11:
                    v = .1
                elif d < .1*h:
                    v = .64 if abs(dy)<.27*h else .69
                elif d > .85*h:
                    v = .68
                else:
                    v = .49 + .09*math.sin(d/20)
                values[y*w+x] = v
        for mirror in (False, True):
            if mirror:
                for i in range(0, w*h, w):
                    values[i:i+w] = values[i:i+w][::-1]
            image = WorkingImage(w, h, values, "synthetic")
            c = strip_square(image, 10).best
            crop = crop_from_candidate_with_diagnostics(c, image, settings)[0]
            cut = round(w*(1-crop["right"] if mirror else crop["left"]))
            assert c.boundary_valid and 1 <= cut-w//4 <= 2, (w, cut, crop)
            assert abs(abs(crop["angleDegrees"])-.43)<.07, crop
            assert round(w*(crop["right"]-crop["left"])) == round(h*(crop["bottom"]-crop["top"]))


def test_square_between_neighboring_frames():
    # A bright sky can touch the rail. Require a second transition before
    # removing more than the small safety margin for clear film.
    candidate = Candidate(110, 10, 530, 430, 0, *([.9] * 7))
    settings = dict(format="auto", target="inside_image", insetMode="auto", aspectLock=True)
    for band in (0, 3, 7):
        image = WorkingImage(640, 440, [
            .01 if y < 10 or y >= 430 else .95 if y < 10 + band else .66
            for y in range(440) for x in range(640)
        ], "synthetic")
        crop = crop_from_candidate_with_diagnostics(candidate, image, settings)[0]
        assert 11 + band <= round(crop["top"] * 440) <= 13 + band, (band, crop)
        assert 427 <= round(crop["bottom"] * 440) <= 429

    # Textured scene, no continuous secondary film edge. Locking a square
    # need not sacrifice fine detail next to the verified left edge.
    candidate = Candidate(105, 10, 535, 430, 0, *([.9] * 7))
    image = WorkingImage(640, 440, [
        .02 if not 10 <= y < 430 else
        .22 if (110 <= x < 115 and y%4 < 2) or 12 <= y-x%10 <= 13 else .66
        for y in range(440) for x in range(640)
    ], "synthetic")
    crop = crop_from_candidate_with_diagnostics(candidate, image, settings)[0]
    assert 11 <= round(crop["top"] * 440) <= 13, crop
    assert 107 <= round(crop["left"] * 640) <= 109, crop
    from rollprep.refinement import square_left_trim
    bounds = dict(left=110, top=10, right=539, bottom=430)
    assert square_left_trim(bounds, image, 0., 9) >= 1
    assert square_left_trim(bounds, image, 0., 5) == 0

    candidate = Candidate(111, 10, 530, 430, 0, *([.9] * 7))
    image = WorkingImage(640, 440, [
        .78 if not 110 <= x < 530 else .02 if y >= 430 else
        .78 if y >= 430 - (2 if x < 245 else 3 if x < 400 else 5) else .48
        for y in range(440) for x in range(640)
    ], "synthetic")
    crop = crop_from_candidate_with_diagnostics(candidate, image, {**settings, "aspectLock": False})[0]
    assert 421 <= round(crop["bottom"] * 440) <= 424, crop
    assert round(crop["left"] * 640) == 111 and round(crop["right"] * 640) < 530
    from rollprep.refinement import tight_insets
    for y in range(10, 428):
        image.luma[y*640+110] = .51
    assert tight_insets(candidate, image)[0] == 1

    # Full height of the strip, but the left holder and fragments of
    # *both* adjacent frames are in the same scan. The frame isn't centered.
    for left, base, inside in [(115, .68, .665), (73, .71, .28)]:
        image_width, image_height = 450, 300
        top, side = 12, 276
        right, bottom = left + side, top + side

        def pixel(x, y):
            if x < 15 or y < top or y >= bottom:
                return .02
            if left <= x < right:
                if left + 36 < x < right - 29 and top + 44 < y < bottom - 65:
                    return .30 + .16 * math.sin(x * .2) * math.cos(y * .08)
                return inside
            return base if left - 22 <= x < right + 26 else .22

        image = WorkingImage(image_width, image_height,
            [pixel(x, y) for y in range(image_height) for x in range(image_width)], "synthetic")
        for fmt in ("auto", "6x6"):
            settings = dict(format=fmt, target="inside_image", insetMode="auto", aspectLock=True)
            detection = (detect_auto_evaluation(image, 0) if fmt == "auto" else
                         detect_candidate_evaluation(image, 0, format_preset(settings)))
            assert detection and detection.best.boundary_valid and detection.best.confidence >= .65
            crop = crop_from_candidate_with_diagnostics(detection.best, image, settings)[0]
            l, t, r, b = [round(crop[k] * n) for k, n in zip(
                ("left", "top", "right", "bottom"), (image.width, image.height) * 2)]
            assert all(1 <= d <= 6 for d in (l-left, t-top, right-r, bottom-b)), (fmt, left, l, t, r, b)
            assert r-l == b-t

    for gap in (3, 32):
        image = WorkingImage(600, 400, [
            .02 if y >= 377 or x >= 580 else .39 if y == 0 else
            .44 + .1*math.cos(x/12) if 94 <= x < 470 else .8 if 94-gap <= x < 500 else .48
            for y in range(400) for x in range(600)
        ], "synthetic")
        detection = strip_square(image, 10)
        assert detection and abs(detection.best.left-94) <= 1 and abs(detection.best.right-470) <= 1
        image.luma[:600] = image.luma[600:1200]
        clipped = strip_square(image, 10)
        assert clipped and not clipped.best.boundary_valid
        assert not detect_auto_evaluation(image, 10).best.boundary_valid

    # Film can rotate independently inside a level holder. At the end
    # of a strip the opposite gap can be missing altogether.
    for torn in (False, True):
        image = WorkingImage(600, 400, [.015] * 240000, "synthetic")
        for y in range(13, 387):
            left = round(119 - (y-200) * .012)
            for x in range(20, image.width):
                if left <= x < left + 374:
                    value = .38 + .07 * math.sin(x/8)
                elif x < left and torn:
                    value = .92 if x < 175 - y//4 else .02
                else:
                    value = .75 if left-27 <= x < left+401 else .24
                image.luma[y*image.width+x] = value
        detection = detect_auto_evaluation(image, 2)
        if torn:
            assert not detection or not detection.best.boundary_valid, detection
        else:
            assert detection and abs(detection.best.angle_degrees + .69) <= .14, detection
            assert detection.best.top >= 15 and detection.best.bottom <= 385


def test_near_full_frame_formats():
    failures = []
    for name, ratio in (("35mm", 1.5), ("half_frame", .75), ("6x4.5", 4/3),
                        ("6x6", 1), ("6x7", 70/56), ("6x8", 76/56), ("6x9", 84/56),
                        ("65x24", 65/24), ("6x12", 112/56), ("6x17", 168/56)):
        for orientation in (ratio, 1 / ratio):
            image, truth = frame_image(orientation, long_side=1000)
            settings = {"format": name, "target": "inside_image", "maskSafety": "nlp_safe",
                        "insetMode": "auto", "aspectLock": False}
            evaluation = detect_candidate_evaluation(image, 0, format_preset(settings))
            if evaluation is None:
                failures.append((name, orientation, "no frame"))
                continue
            candidate = evaluation.best
            crop, _, _ = crop_from_candidate_with_diagnostics(candidate, image, settings)
            bounds = [crop[k] * n for k, n in zip(("left", "top", "right", "bottom"),
                                                (image.width, image.height) * 2)]
            inward = [bounds[0]-truth[0], bounds[1]-truth[1], truth[2]-bounds[2], truth[3]-bounds[3]]
            # At most 3 working pixels lost per edge; no border retained.
            if candidate.confidence < .65 or not all(-.01 <= d <= 3.01 for d in inward):
                failures.append((name, orientation, round(candidate.confidence, 3), inward))
    assert not failures, failures


def test_rotation_precision():
    for angle in (-2.3, .6, 1.4):
        image, truth = frame_image(1.5, margin=24, angle=angle)
        evaluation = detect_candidate_evaluation(image, 3, format_preset({"format": "35mm"}))
        assert evaluation is not None
        assert abs(evaluation.best.angle_degrees + angle) < .15, (angle, evaluation.best)


def test_native_formats():
    from test_engine_py import write_bmp
    test_native_close_gate()
    test_native_square_hole_guard()
    formats = (("35mm",1.5),("half_frame",.75),("6x4.5",4/3),("6x6",1),
               ("6x7",70/56),("6x8",76/56),("6x9",1.5),
               ("65x24",65/24),("6x12",112/56),("6x17",168/56))
    count = 0
    with tempfile.TemporaryDirectory() as tmp_name:
        tmp = Path(tmp_name)
        for name,ratio in formats:
            photos, truths = [], {}
            for orientation in (ratio,1/ratio):
                for margin,angle,long_side in ((6,0,300),(24,1.4,300),(90,-2.3,300),(6,0,1000)):
                    image,truth = frame_image(orientation,margin,angle,long_side)
                    key = str(len(photos))
                    path = tmp / (key+'.bmp')
                    pixels = [[(round(image.px(x,y)*255),)*3 for x in range(image.width)] for y in range(image.height)]
                    write_bmp(path,image.width,image.height,pixels)
                    photos.append({"id":key,"path":str(path)})
                    truths[key] = (image,truth,angle)
            manifest = tmp / 'manifest.json'
            settings = {"format":name,"target":"inside_image","insetMode":"auto","aspectLock":False,
                        "maskSafety":"nlp_safe","minConfidence":.65,"maxRotationDegrees":3}
            manifest.write_text(json.dumps({"version":1,"settings":settings,"photos":photos}))
            response = json.loads(subprocess.check_output([str(ROOT/'engine/target/release/rollprep-engine'),str(manifest)]))
            for result in response['results']:
                assert result['status'] == 'ok', (name,result)
                image,truth,angle = truths[result['id']]
                crop = result['crop']; fw,fh = truth[2]-truth[0],truth[3]-truth[1]
                assert abs(crop['angleDegrees']+angle) < .2, (name,angle,crop)
                retained = (crop['right']-crop['left'])*image.width*(crop['bottom']-crop['top'])*image.height/(fw*fh)
                # The automatic inset is a fixed few working pixels per edge, so a
                # 111 px tall panoramic fixture retains slightly less area than a
                # 200 px tall one with the same inset.
                min_retained = .93 if min(fw,fh) >= 150 else .92
                assert retained >= min_retained, (name,retained,crop)
                a = math.radians(crop['angleDegrees']); b = math.radians(angle)
                for x in (crop['left']*image.width,crop['right']*image.width):
                    for y in (crop['top']*image.height,crop['bottom']*image.height):
                        dx,dy = x-(image.width-1)/2,y-(image.height-1)/2
                        sx,sy = math.cos(a)*dx+math.sin(a)*dy,-math.sin(a)*dx+math.cos(a)*dy
                        u,v = math.cos(b)*sx+math.sin(b)*sy+fw/2,-math.sin(b)*sx+math.cos(b)*sy+fh/2
                        assert 0 <= u <= fw and 0 <= v <= fh, (name,angle,'border retained',u,v)
                count += 1
    print('Native tight crops passed (%d format / rotation / magnification fixtures)' % count)


def test_incomplete_frames():
    from test_engine_py import write_bmp
    image, _ = frame_image(1.5, margin=6)
    regions = [(20, 0, image.width, image.height), (0, 0, image.width-20, image.height),
               (0, 20, image.width, image.height), (0, 0, image.width, image.height-20)]
    with tempfile.TemporaryDirectory() as tmp_name:
        tmp = Path(tmp_name)
        photos = []
        for i, (left, top, right, bottom) in enumerate(regions):
            path = tmp / (str(i) + ".bmp")
            pixels = [[(round(image.px(x,y)*255),)*3 for x in range(left,right)] for y in range(top,bottom)]
            write_bmp(path,right-left,bottom-top,pixels)
            photos.append({"id":str(i),"path":str(path)})
        manifest = tmp / "manifest.json"
        manifest.write_text(json.dumps({"version":1,"settings":{
            "format":"35mm","target":"inside_image","insetMode":"auto","aspectLock":False,
            "maxRotationDegrees":3,"minConfidence":0},"photos":photos}))
        response = json.loads(subprocess.check_output([
            str(ROOT / "engine/target/release/rollprep-engine"),str(manifest)]))
        for result in response["results"]:
            assert result["status"] == "skipped" and "crop" not in result, result
    print("Incomplete frames safely skipped even with minimum confidence set to zero")


if __name__ == "__main__":
    test_holder_and_rebate()
    test_deep_holder()
    test_square_translation()
    test_uneven_film_base()
    test_soft_rail_with_reflection()
    test_off_center_square()
    test_scene_lines_in_full_frame()
    test_square_film_band()
    test_large_preview_clearance()
    test_uneven_clear_film()
    test_clear_step_and_pale_sky()
    test_faint_first_frame()
    test_close_negative()
    test_negative_gap()
    test_partial_row_of_holes()
    test_masked_strip()
    test_masked_soft_edges()
    test_masked_corner()
    test_masked_full_gate()
    test_full_frame_translation()
    test_second_strip_translation()
    test_bright_gate()
    test_narrow_base()
    test_faint_gate()
    test_faint_subject_before_lettering()
    test_bowed_edge_under_shadow()
    test_faint_sampling()
    test_faint_diverging_edges()
    test_faint_bowed_gate()
    test_fogged_gate()
    test_signed_gate()
    test_pale_sky()
    test_soft_sky_before_wall()
    test_auto_angle_search()
    test_square_thin_horizontal_gap()
    test_unlocked_square_gap()
    test_square_open_strip()
    test_square_shadow_rail()
    test_square_missing_rail()
    test_square_sloping_rails()
    test_square_faded_edges()
    test_shaded_corners()
    test_square_partial_contrast()
    test_square_close_detail()
    test_square_between_neighboring_frames()
    test_near_full_frame_formats()
    test_rotation_precision()
    if "--native" in sys.argv:
        test_native_formats()
        test_incomplete_frames()
    print("Tight crop format regressions passed")
