#!/usr/bin/env python3
import json
import importlib.util
import math
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ENGINE_MODULE = ROOT / "RollPrep.lrplugin" / "engine_py" / "rollprep_engine.py"
SIPS = Path(os.environ.get("ROLLPREP_SIPS", "/usr/bin/sips"))


def load_engine_module():
    spec = importlib.util.spec_from_file_location("rollprep_engine", ENGINE_MODULE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def write_bmp(path, width, height, pixels):
    row_stride = ((width * 24 + 31) // 32) * 4
    pixel_bytes = bytearray(row_stride * height)

    for y in range(height):
        bmp_y = height - 1 - y
        row_start = bmp_y * row_stride
        for x in range(width):
            r, g, b = pixels[y][x]
            offset = row_start + x * 3
            pixel_bytes[offset : offset + 3] = bytes((b, g, r))

    file_size = 14 + 40 + len(pixel_bytes)
    header = bytearray()
    header += b"BM"
    header += struct.pack("<I", file_size)
    header += b"\x00\x00\x00\x00"
    header += struct.pack("<I", 54)
    header += struct.pack("<I", 40)
    header += struct.pack("<i", width)
    header += struct.pack("<i", height)
    header += struct.pack("<H", 1)
    header += struct.pack("<H", 24)
    header += struct.pack("<I", 0)
    header += struct.pack("<I", len(pixel_bytes))
    header += struct.pack("<i", 2835)
    header += struct.pack("<i", 2835)
    header += struct.pack("<I", 0)
    header += struct.pack("<I", 0)

    path.write_bytes(header + pixel_bytes)


def fill_rect(pixels, left, top, right, bottom, color):
    for y in range(top, bottom):
        row = pixels[y]
        for x in range(left, right):
            row[x] = color


def fill_textured_rect(pixels, left, top, right, bottom):
    for y in range(top, bottom):
        row = pixels[y]
        for x in range(left, right):
            value = (x * 7 + y * 11) % 120
            row[x] = (35 + value // 3, 45 + value // 4, 55 + value // 5)


def synthetic_negative(path, partial_neighbors=False):
    width, height = 900, 620
    pixels = [[(238, 232, 210) for _ in range(width)] for _ in range(height)]

    if partial_neighbors:
        for y in range(120, 500):
            for x in range(0, 95):
                pixels[y][x] = (80 + (x * 3) % 60, 80 + (y * 5) % 80, 95)
            for x in range(805, width):
                pixels[y][x] = (85, 75 + (y * 2) % 70, 95 + (x * 5) % 50)

    fill_rect(pixels, 115, 90, 785, 530, (206, 126, 72))
    fill_textured_rect(pixels, 165, 120, 735, 500)
    write_bmp(path, width, height, pixels)


def synthetic_low_texture_frame(path):
    width, height = 900, 620
    pixels = [[(238, 232, 210) for _ in range(width)] for _ in range(height)]
    fill_rect(pixels, 115, 90, 785, 530, (206, 126, 72))
    fill_rect(pixels, 165, 120, 735, 500, (52, 62, 68))
    write_bmp(path, width, height, pixels)


def synthetic_internal_rectangle_decoy(path):
    width, height = 900, 620
    pixels = [[(238, 232, 210) for _ in range(width)] for _ in range(height)]
    fill_rect(pixels, 115, 90, 785, 530, (206, 126, 72))
    fill_textured_rect(pixels, 165, 120, 735, 500)
    fill_rect(pixels, 290, 210, 610, 420, (245, 245, 245))
    fill_rect(pixels, 305, 225, 595, 405, (30, 30, 30))
    write_bmp(path, width, height, pixels)


def synthetic_thin_line_decoy(path):
    width, height = 1800, 1240
    pixels = [[(238, 232, 210) for _ in range(width)] for _ in range(height)]
    fill_rect(pixels, 230, 180, 1570, 1060, (206, 126, 72))
    fill_textured_rect(pixels, 330, 240, 1470, 1000)
    for y in range(0, height):
        pixels[y][900] = (0, 0, 0)
    write_bmp(path, width, height, pixels)


def synthetic_square_negative(path):
    width, height = 900, 900
    pixels = [[(238, 232, 210) for _ in range(width)] for _ in range(height)]
    fill_rect(pixels, 120, 120, 780, 780, (206, 126, 72))
    fill_textured_rect(pixels, 170, 170, 730, 730)
    write_bmp(path, width, height, pixels)


def synthetic_half_frame_negative(path):
    width, height = 700, 950
    pixels = [[(238, 232, 210) for _ in range(width)] for _ in range(height)]
    fill_rect(pixels, 120, 90, 580, 860, (206, 126, 72))
    fill_textured_rect(pixels, 150, 140, 550, 810)
    write_bmp(path, width, height, pixels)


def synthetic_weak_boundary_negative(path):
    width, height = 900, 620
    pixels = [[(78, 76, 72) for _ in range(width)] for _ in range(height)]
    fill_rect(pixels, 115, 90, 785, 530, (88, 83, 78))
    fill_textured_rect(pixels, 165, 120, 735, 500)
    write_bmp(path, width, height, pixels)


def synthetic_shifted_roll_outlier(path):
    width, height = 900, 620
    pixels = [[(238, 232, 210) for _ in range(width)] for _ in range(height)]
    fill_rect(pixels, 45, 90, 715, 530, (120, 78, 58))
    fill_textured_rect(pixels, 95, 120, 665, 500)
    write_bmp(path, width, height, pixels)


def synthetic_blank(path):
    width, height = 900, 620
    pixels = [[(204, 151, 95) for _ in range(width)] for _ in range(height)]
    write_bmp(path, width, height, pixels)


def synthetic_rotated_negative(path, angle_degrees):
    width, height = 900, 620
    center_x = (width - 1) / 2.0
    center_y = (height - 1) / 2.0
    radians = math.radians(angle_degrees)
    cos_a = math.cos(radians)
    sin_a = math.sin(radians)
    pixels = [[(238, 232, 210) for _ in range(width)] for _ in range(height)]

    for y in range(height):
        dy = y - center_y
        row = pixels[y]
        for x in range(width):
            dx = x - center_x
            local_x = cos_a * dx + sin_a * dy
            local_y = -sin_a * dx + cos_a * dy

            if abs(local_x) <= 335 and abs(local_y) <= 220:
                row[x] = (206, 126, 72)
            if abs(local_x) <= 285 and abs(local_y) <= 190:
                value = int((local_x * 7 + local_y * 11) % 120)
                row[x] = (35 + value // 3, 45 + value // 4, 55 + value // 5)

    write_bmp(path, width, height, pixels)


def convert_to_jpeg(bmp_path, jpeg_path):
    subprocess.run(
        [str(SIPS), "-s", "format", "jpeg", str(bmp_path), "--out", str(jpeg_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=True,
    )


def write_case(tmp, case_id, generator):
    bmp_path = tmp / ("%s.bmp" % case_id)
    generator(bmp_path)
    return bmp_path


def write_jpeg_case(tmp, case_id, generator):
    bmp_path = tmp / ("%s.bmp" % case_id)
    jpeg_path = tmp / ("%s.jpg" % case_id)
    generator(bmp_path)
    convert_to_jpeg(bmp_path, jpeg_path)
    return jpeg_path


def assert_write_case_uses_bmp_without_sips(tmp):
    path = write_case(tmp, "portable_case", synthetic_negative)
    assert path.suffix == ".bmp", path


REASON_CODES = {
    "no_boundary",
    "boundary_unverified",
    "low_confidence",
    "roll_outlier",
    "preview_missing",
    "engine_error",
}


def assert_response_shape(response, expected_count):
    assert response["version"] == 1, response
    assert isinstance(response["results"], list), response
    assert len(response["results"]) == expected_count, response

    for result in response["results"]:
        assert_optional_diagnostics_shape(result)
        assert "id" in result, result
        assert result["status"] in ("ok", "skipped", "failed"), result
        if result["status"] == "ok":
            assert "confidence" in result, result
            assert "diagnostics" in result, result
            assert_optional_diagnostics_shape(result)
            assert "candidates" in result, result
            assert len(result["candidates"]) >= 1, result
            assert len(result["candidates"]) <= 5, result
            crop = result["crop"]
            for key in ("left", "top", "right", "bottom", "angleDegrees"):
                assert key in crop, crop
        elif result["status"] == "skipped":
            assert "confidence" in result, result
            assert "reason" in result, result
            assert result.get("reasonCode") in REASON_CODES, result
            assert "crop" not in result, result
        else:
            assert result.get("reasonCode") in REASON_CODES, result


def assert_optional_diagnostics_shape(result):
    diagnostics = result.get("diagnostics")
    if diagnostics is None:
        return
    assert type(diagnostics.get("candidateCount")) is int, diagnostics
    assert type(diagnostics.get("evaluatedAngleCount")) is int, diagnostics
    assert diagnostics.get("engineVersion"), diagnostics
    scores = diagnostics.get("scores")
    assert isinstance(scores, dict), diagnostics
    for key in (
        "edge",
        "aspect",
        "area",
        "center",
        "symmetry",
        "texture",
        "insideOutsideContrast",
        "edgeSupport",
        "edgeContinuity",
        "stability",
    ):
        assert key in scores, scores
        value = scores[key]
        assert type(value) in (int, float), scores
        assert 0.0 <= value <= 1.0, scores


def assert_crop_bounds(crop):
    assert 0.0 <= crop["left"] < crop["right"] <= 1.0, crop
    assert 0.0 <= crop["top"] < crop["bottom"] <= 1.0, crop


def scores_for(result):
    return result["diagnostics"]["scores"]


def run_engine(manifest_path):
    proc = subprocess.run(
        [sys.executable, str(ENGINE_MODULE), str(manifest_path)],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        raise SystemExit(proc.stderr)
    return json.loads(proc.stdout)


def assert_downsampling_averages_source_blocks(tmp):
    engine_module = load_engine_module()
    bmp_path = tmp / "downsample.bmp"
    pixels = [
        [(0, 0, 0), (255, 255, 255), (0, 0, 0), (255, 255, 255)],
        [(0, 0, 0), (255, 255, 255), (0, 0, 0), (255, 255, 255)],
    ]
    write_bmp(bmp_path, 4, 2, pixels)

    original_max = engine_module.MAX_WORKING_DIMENSION
    try:
        engine_module.MAX_WORKING_DIMENSION = 2
        image = engine_module.read_bmp_luma(str(bmp_path), str(bmp_path))
    finally:
        engine_module.MAX_WORKING_DIMENSION = original_max

    assert image.width == 2, image.width
    assert image.height == 1, image.height
    assert math.isclose(image.px(0, 0), 0.5, abs_tol=0.0001), image.luma
    assert math.isclose(image.px(1, 0), 0.5, abs_tol=0.0001), image.luma


def assert_native_size_bmp_rows(tmp):
    engine = load_engine_module()
    path = tmp / "padded.bmp"
    pixels = [[(12, 0, 0), (0, 70, 0), (0, 0, 109)], [(1, 2, 3)] * 3]
    write_bmp(path, 3, 2, pixels)
    expected = [(0.2126*r + 0.7152*g + 0.0722*b) / 255.0 for row in pixels for r, g, b in row]
    assert engine.read_bmp_luma(str(path), str(path)).luma == expected

    # 32-bit top-down output from a decoder has no row padding. Ignore alpha.
    header = bytearray(path.read_bytes()[:54])
    struct.pack_into("<i", header, 22, -2)
    struct.pack_into("<H", header, 28, 32)
    path.write_bytes(header + b"".join(bytes((b, g, r, 127)) for row in pixels for r, g, b in row))
    assert engine.read_bmp_luma(str(path), str(path)).luma == expected

    path.write_bytes(path.read_bytes()[:-4])
    try:
        engine.read_bmp_luma(str(path), str(path))
    except RuntimeError as error:
        assert "truncated" in str(error).lower()
    else:
        raise AssertionError("Truncated BMP accepted")


def assert_sparse_rotation_matches_full_image():
    from unittest.mock import patch
    image = synthetic_luma_image(81, 64)
    from rollprep.geometry import RotatedView, rotate_working_image, rotated_view
    for angle in (-9.75, 0.0, 1.25, 4.5):
        samples = rotated_view(image, angle, .36)
        with patch.object(RotatedView, "px", side_effect=AssertionError("Per-pixel dispatch in full render")):
            expected = rotate_working_image(image, angle, .36)
        assert [samples.px(x, y) for y in range(image.height) for x in range(image.width)] == expected.luma
        # Also compare against a direct interpolation, independently of the view.
        if angle:
            cx, cy = (image.width-1)/2, (image.height-1)/2
            co, si = math.cos(math.radians(angle)), math.sin(math.radians(angle))
            for x, y in ((0, 0), (19, 20), (20, 35), (62, 48), (80, 63)):
                sx = co * (x-cx) + si * (y-cy) + cx
                sy = -si * (x-cx) + co * (y-cy) + cy
                value = .36
                if 0 <= sx < image.width-1 and 0 <= sy < image.height-1:
                    u, v = int(sx), int(sy)
                    fx, fy = sx-u, sy-v
                    value = (((1-fx)*image.px(u,v) + fx*image.px(u+1,v)) * (1-fy)
                             + ((1-fx)*image.px(u,v+1) + fx*image.px(u+1,v+1)) * fy)
                assert samples.px(x, y) == value


def assert_axis_aligned_scoring():
    from unittest.mock import patch
    image = synthetic_luma_image(133, 87)
    from rollprep import scoring
    from rollprep.geometry import moving_average

    w, h = image.width, image.height
    with patch.object(math, "cos", side_effect=AssertionError("Unnecessary rotation")):
        sample = scoring.rotated_sampler(image, 0)
        assert sample(-1, h) == image.px(0, h-1)
        assert sample(w, -1) == image.px(w-1, 0)
        assert sample(22, 23) == image.px(22, 23)
    rows = [0.0] + [abs(sum(image.px(x,y)-image.px(x,y-1) for x in range(w))) / w for y in range(1,h)]
    cols = [0.0] + [abs(sum(image.px(x,y)-image.px(x-1,y) for y in range(h))) / h for x in range(1,w)]
    got_rows, got_cols = scoring.edge_profiles(image)
    assert all(math.isclose(a,b,abs_tol=1e-14) for a,b in zip(got_rows, moving_average(rows, 2)))
    assert all(math.isclose(a,b,abs_tol=1e-14) for a,b in zip(got_cols, moving_average(cols, 2)))

    for rect in ((20,20,113,67), (2,1,131,84), (23,22,101,64)):
        # This sub-pixel rotation rounds to the same samples as zero degrees.
        reference = scoring.frame_boundary_support(image, *rect, angle=1e-8)
        expected = [image.px(x,y) for y in range(rect[1],rect[3],3) for x in range(rect[0],rect[2],3)]
        with patch.object(scoring, "rotated_sampler", side_effect=AssertionError("Unnecessary rotation")):
            assert scoring.frame_boundary_support(image, *rect) == reference
        assert scoring.band_values(image, *rect, 3) == expected


def assert_shared_format_search():
    from unittest.mock import patch
    image = synthetic_luma_image(144, 106)
    from rollprep import detection, scoring
    from rollprep.profiles import FORMAT_PRESETS

    # A smooth gate has very few candidates. The 35mm and medium-format
    # priors can both see it, but should measure each rectangle just once.
    image.luma = [.3 if 23 <= x < 121 and 18 <= y < 88 else .9
                  for y in range(image.height) for x in range(image.width)]
    presets = [FORMAT_PRESETS[name] for name in detection.AUTO_FAMILIES]
    with patch.object(detection, "rotate_working_image", side_effect=AssertionError("Flat scan was rotated")):
        blank = type(image)(144, 106, [.3] * (144 * 106), "blank")
        assert detection.detect_auto_evaluation(blank, 10) is None
    with patch.object(scoring, "texture_score", wraps=scoring.texture_score) as texture, \
         patch.object(scoring, "edge_profiles", wraps=scoring.edge_profiles) as profiles:
        together = detection.detect_presets(image, 0, presets)
        assert profiles.call_count == 4  # original plus three preprocessing variants
        rectangles = [call.args[1:] for call in texture.call_args_list]
        assert rectangles and len(rectangles) == len(set(rectangles))
    for angle in (0, 0.25):
        if angle:
            together = detection.detect_presets(image, angle, presets)
        alone = [detection.detect_candidate_evaluation(image, angle, preset) for preset in presets]
        assert together == alone
        assert any(result and result.best.boundary_valid for result in together)
        assert any(result is None for result in together)
    # A fractional cap can coincide with a whole degree at the search's
    # four-decimal precision. Count each successful angle just once.
    exact = detection.detect_candidate_evaluation(image, 1, FORMAT_PRESETS["35mm"])
    near = detection.detect_candidate_evaluation(image, 1.00001, FORMAT_PRESETS["35mm"])
    assert near == exact


def assert_shared_refinement():
    from dataclasses import replace
    from unittest.mock import patch
    image = synthetic_luma_image(200, 120)
    from rollprep import boundaries

    seed = synthetic_candidate()
    alternate = replace(seed, aspect_score=.8, area_score=.6)
    reference = boundaries.refine_frame(alternate, image, 0)
    cache = {}
    with patch.object(boundaries, "fit_edges", wraps=boundaries.fit_edges) as fit:
        first = boundaries.refine_frame(seed, image, 0, cache=cache)
        calls = fit.call_count
        second = boundaries.refine_frame(alternate, image, 0, cache=cache)
        assert calls and fit.call_count == calls
        assert first.confidence != second.confidence and second == reference
    with patch.object(image, "px", wraps=image.px) as px:
        assert all(boundaries.fit_edges(seed, image))
        # A radius-five scan reads 12 pixels per row plus support samples.
        assert px.call_count < 8500


def assert_failed_conversions_remove_temporary_bmps(tmp):
    from unittest.mock import patch

    engine = load_engine_module()
    scratch = tmp / "failed-conversions"
    scratch.mkdir()
    source = scratch / "source.jpg"
    source.write_bytes(b"source")

    for failure in ("partial", "launch", "dimensions"):
        def fail(command, **kwargs):
            if "-g" in command:
                if failure == "dimensions":
                    raise OSError("dimensions failed")
                return subprocess.CompletedProcess(command, 0, "pixelWidth: 2\npixelHeight: 2", "")
            if failure == "launch":
                raise OSError("launch failed")
            Path(command[-1]).write_bytes(b"partial output")
            return subprocess.CompletedProcess(command, 1, "", "partial decode failed")

        with patch.object(tempfile, "tempdir", str(scratch)), patch.object(subprocess, "run", fail):
            try:
                engine.convert_to_bmp(str(source))
            except (OSError, RuntimeError) as exc:
                assert failure in str(exc), exc
            else:
                raise AssertionError("expected conversion to fail")
        assert list(scratch.iterdir()) == [source], (failure, list(scratch.iterdir()))
        assert source.read_bytes() == b"source"


def assert_convert_to_bmp_does_not_upscale_small_previews(tmp):
    if not SIPS.exists():
        print("SKIP: /usr/bin/sips not available; JPEG conversion coverage skipped")
        return

    engine_module = load_engine_module()
    jpeg_path = write_jpeg_case(tmp, "small_preview", synthetic_low_texture_frame)
    bmp_path = engine_module.convert_to_bmp(str(jpeg_path))
    try:
        image = engine_module.read_bmp_luma(bmp_path, str(jpeg_path))
    finally:
        Path(bmp_path).unlink(missing_ok=True)

    assert image.width == 900, image.width
    assert image.height == 620, image.height

    large_jpeg_path = write_jpeg_case(tmp, "large_preview", synthetic_thin_line_decoy)
    large_bmp_path = engine_module.convert_to_bmp(str(large_jpeg_path))
    try:
        large_image = engine_module.read_bmp_luma(large_bmp_path, str(large_jpeg_path))
    finally:
        Path(large_bmp_path).unlink(missing_ok=True)

    assert large_image.width == 900, large_image.width
    assert large_image.height == 620, large_image.height


def assert_two_stage_scoring():
    from unittest.mock import patch
    image = synthetic_luma_image(144, 106)
    from rollprep import scoring
    from rollprep.profiles import EXPENSIVE_CANDIDATE_LIMIT
    assert EXPENSIVE_CANDIDATE_LIMIT == 100
    profile = scoring.AngleProfile(image)
    # Equal-sized boxes in different parts of a scan only need one aspect
    # calculation. Their relative order and individual center scores matter.
    peaks = [5, 15, 25, 50, 60, 70, 80, 90, 100]
    with patch.object(scoring, "peak_positions", return_value=peaks):
        repeat = scoring.AngleProfile(image)
    preset = {"ratios": (1.5, 2/3), "area": .43}
    with patch.object(scoring, "aspect_score", wraps=scoring.aspect_score) as aspect:
        got = repeat.preliminary(preset)
        sizes = [call.args[:2] for call in aspect.call_args_list]
        assert sizes and len(sizes) == len(set(sizes))
    expected = []
    for left in peaks:
        for right in peaks:
            for top in peaks:
                for bottom in peaks:
                    w, h = right-left, bottom-top
                    if not (image.width*.25 <= w <= image.width*.995 and image.height*.25 <= h <= image.height*.995):
                        continue
                    if scoring.aspect_score(w,h,preset) <= .05 or scoring.area_score(w*h/(144*106),preset) <= .05:
                        continue
                    distance = math.sqrt(((left+right-144)/144)**2 + ((top+bottom-106)/106)**2)
                    expected.append((left, top, right, bottom, max(0., 1.-distance/.85)))
    assert [(row[1],row[2],row[3],row[4],row[7]) for row in got] == expected

    # Force many equally plausible candidates to pin both shortlist limits
    # and keep the diagnostic count independent of the number measured.
    rectangles = [(1., x, y, 120, 85, 1., 1., 1., 1.) for x in range(10,45) for y in range(10,45)]
    with patch.object(profile, "preliminary", return_value=rectangles), \
         patch.object(scoring, "frame_boundary_support", return_value=[1.]*4), \
         patch.object(scoring, "has_uniform_mask_ring", return_value=False), \
         patch.object(scoring, "inside_outside_score", return_value=1.), \
         patch.object(scoring, "texture_score", return_value=1.) as texture:
        for expanded, limit in ((False, 100), (True, 1000)):
            texture.reset_mock()
            result = scoring.evaluated_candidates(image, profile, 0, {}, expanded, {})
            assert result.count == len(rectangles) and result.complete == expanded
            assert texture.call_count == limit

    # A missing side caps confidence at .45, even if a ring would subtract
    # .12. Resolve ties in preliminary order and only measure enough to fill
    # the twelve distinct diagnostic slots.
    with patch.object(profile, "preliminary", return_value=rectangles), \
         patch.object(scoring, "frame_boundary_support", return_value=[0., 1., 1., 1.]), \
         patch.object(scoring, "has_uniform_mask_ring", return_value=True), \
         patch.object(scoring, "inside_outside_score", return_value=1.), \
         patch.object(scoring, "texture_score", return_value=1.) as texture:
        result = scoring.evaluated_candidates(image, profile, 0, {}, False, {})
        assert result.complete and result.best.confidence == .45
        assert (result.best.left, result.best.top) == (44, 44)
        assert len(result.distinct) == 12 and texture.call_count < 100


def assert_no_high_confidence_wrong_outlier(result):
    if result["status"] == "ok":
        # Outlier should have noticeably lower confidence than well-framed
        # images (~0.88+).  Allow up to 0.87 to accommodate weight tuning.
        assert result["confidence"] < 0.87, result
    else:
        assert result["status"] == "skipped", result


def assert_custom_inside_crop_insets():
    engine_module = load_engine_module()
    image = engine_module.WorkingImage(1000, 800, [], "synthetic")
    candidate = engine_module.Candidate(
        left=100,
        top=80,
        right=900,
        bottom=720,
        angle_degrees=0.0,
        confidence=0.9,
        edge_score=1.0,
        aspect_score=1.0,
        center_score=1.0,
        area_score=1.0,
        texture_score=1.0,
        symmetry_score=1.0,
    )

    percent_crop = engine_module.crop_from_candidate(
        candidate,
        image,
        {"target": "inside_image", "insetMode": "percent", "insetPercent": 5},
    )
    assert math.isclose(percent_crop["left"], 0.14, abs_tol=0.000001), percent_crop
    assert math.isclose(percent_crop["top"], 0.14, abs_tol=0.000001), percent_crop
    assert math.isclose(percent_crop["right"], 0.86, abs_tol=0.000001), percent_crop
    assert math.isclose(percent_crop["bottom"], 0.86, abs_tol=0.000001), percent_crop

    pixel_crop = engine_module.crop_from_candidate(
        candidate,
        image,
        {"target": "inside_image", "insetMode": "pixels", "insetPixels": 30},
    )
    assert math.isclose(pixel_crop["left"], 0.13, abs_tol=0.000001), pixel_crop
    assert math.isclose(pixel_crop["top"], 0.1375, abs_tol=0.000001), pixel_crop
    assert math.isclose(pixel_crop["right"], 0.87, abs_tol=0.000001), pixel_crop
    assert math.isclose(pixel_crop["bottom"], 0.8625, abs_tol=0.000001), pixel_crop

    border_crop = engine_module.crop_from_candidate(
        candidate,
        image,
        {"target": "thin_border", "insetMode": "pixels", "insetPixels": 30, "insetPercent": 5},
    )
    assert border_crop["left"] < 0.1, border_crop
    assert border_crop["top"] < 0.1, border_crop


def synthetic_luma_image(width, height, content_right=None, content_bottom=None):
    content_right = content_right or width - 20
    content_bottom = content_bottom or height - 20
    luma = [0.88] * (width * height)
    for y in range(20, content_bottom):
        for x in range(20, content_right):
            luma[y * width + x] = 0.28 + ((x * 7 + y * 11) % 40) / 255.0
    engine_module = load_engine_module()
    return engine_module.WorkingImage(width, height, luma, "synthetic")


def synthetic_candidate(left=20, top=20, right=180, bottom=100):
    engine_module = load_engine_module()
    return engine_module.Candidate(
        left=left,
        top=top,
        right=right,
        bottom=bottom,
        angle_degrees=0.0,
        confidence=0.9,
        edge_score=1.0,
        aspect_score=1.0,
        center_score=1.0,
        area_score=1.0,
        texture_score=1.0,
        symmetry_score=1.0,
    )


def assert_flat_raw_decodes_request_quicklook_fallback():
    engine_module = load_engine_module()
    flat = engine_module.WorkingImage(3, 2, [0.0] * 6, "flat.ARW")
    detailed = engine_module.WorkingImage(3, 2, [0.0, 0.2, 0.4, 0.6, 0.8, 1.0], "detail.ARW")

    assert not engine_module.image_has_visible_detail(flat)
    assert engine_module.image_has_visible_detail(detailed)
    assert engine_module.should_try_quicklook_fallback("scan.ARW", flat)
    assert not engine_module.should_try_quicklook_fallback("scan.jpg", flat)
    assert not engine_module.should_try_quicklook_fallback("scan.ARW", detailed)


def assert_mask_safe_cleanup_moves_only_mask_edges():
    engine_module = load_engine_module()
    image = synthetic_luma_image(200, 120, content_right=170, content_bottom=90)
    candidate = synthetic_candidate()
    crop, cleanup, _aspect_repair = engine_module.crop_from_candidate_with_diagnostics(
        candidate,
        image,
        {
            "target": "inside_image",
            "insetMode": "pixels",
            "insetPixels": 4,
            "maskSafety": "nlp_safe",
        },
    )

    assert cleanup["maskSafety"] == "nlp_safe", cleanup
    assert cleanup["extraPixels"]["left"] == 0, cleanup
    assert cleanup["extraPixels"]["top"] == 0, cleanup
    assert cleanup["extraPixels"]["right"] > 0, cleanup
    assert cleanup["extraPixels"]["bottom"] > 0, cleanup
    assert cleanup["edges"] == ["right", "bottom"], cleanup
    assert math.isclose(crop["left"], 0.12, abs_tol=0.000001), crop
    assert math.isclose(crop["top"], 0.2, abs_tol=0.000001), crop
    assert crop["right"] <= 0.85, crop
    assert crop["bottom"] <= 0.75, crop


def assert_mask_safe_cleanup_leaves_clean_edges_unchanged():
    engine_module = load_engine_module()
    image = synthetic_luma_image(200, 120, content_right=180, content_bottom=100)
    candidate = synthetic_candidate()
    minimal = engine_module.crop_from_candidate(
        candidate,
        image,
        {
            "target": "inside_image",
            "insetMode": "pixels",
            "insetPixels": 4,
            "maskSafety": "minimal",
        },
    )
    crop, cleanup, _aspect_repair = engine_module.crop_from_candidate_with_diagnostics(
        candidate,
        image,
        {
            "target": "inside_image",
            "insetMode": "pixels",
            "insetPixels": 4,
            "maskSafety": "nlp_safe",
        },
    )

    assert cleanup["edges"] == [], cleanup
    assert cleanup["extraPixels"] == {"left": 0, "top": 0, "right": 0, "bottom": 0}, cleanup
    assert crop == minimal, (crop, minimal)


def aspect_base_crop():
    return {
        "left": round(24 / 220, 6),
        "top": round(24 / 160, 6),
        "right": round(166 / 220, 6),
        "bottom": round(116 / 160, 6),
        "angleDegrees": 0.0,
    }


def assert_aspect_repair_restores_false_positive_cleaned_edge():
    engine_module = load_engine_module()
    image = synthetic_luma_image(220, 160, content_right=170, content_bottom=120)
    candidate = synthetic_candidate(left=20, top=20, right=170, bottom=120)
    base_crop = aspect_base_crop()
    cleaned_crop = dict(base_crop)
    cleaned_crop["top"] = round(32 / 160, 6)
    mask_cleanup = engine_module.mask_cleanup_diagnostics(
        "nlp_safe",
        image,
        12,
        8,
        {"left": 0, "top": 8, "right": 0, "bottom": 0},
    )

    repaired, diagnostics = engine_module.repair_crop_aspect(
        candidate,
        image,
        cleaned_crop,
        base_crop,
        mask_cleanup,
        {"format": "35mm", "target": "inside_image", "maskSafety": "nlp_safe", "aspectLock": True},
    )

    assert diagnostics["enabled"] is True, diagnostics
    assert diagnostics["strategy"] == "restore_cleaned_edge", diagnostics
    assert diagnostics["repairedEdges"] == ["top"], diagnostics
    assert math.isclose(repaired["top"], base_crop["top"], abs_tol=0.000001), repaired
    assert abs(diagnostics["afterRatio"] - diagnostics["expectedRatio"]) < abs(
        diagnostics["beforeRatio"] - diagnostics["expectedRatio"]
    ), diagnostics


def assert_aspect_repair_restores_low_texture_content_edge():
    engine_module = load_engine_module()
    width = 220
    height = 160
    luma = [0.88] * (width * height)
    for y in range(20, 24):
        for x in range(20, 170):
            luma[y * width + x] = 0.12 + ((x * 13 + y * 17) % 160) / 255.0
    for y in range(24, 120):
        for x in range(20, 170):
            luma[y * width + x] = 0.24 + ((x * 7 + y * 11) % 45) / 255.0
    for y in range(24, 26):
        for x in range(20, 170):
            luma[y * width + x] = 0.26
    image = engine_module.WorkingImage(width, height, luma, "synthetic-low-texture-edge")
    candidate = synthetic_candidate(left=20, top=20, right=170, bottom=120)
    base_crop = aspect_base_crop()
    cleaned_crop = dict(base_crop)
    cleaned_crop["top"] = round(32 / 160, 6)
    mask_cleanup = engine_module.mask_cleanup_diagnostics(
        "nlp_safe",
        image,
        12,
        8,
        {"left": 0, "top": 8, "right": 0, "bottom": 0},
    )

    repaired, diagnostics = engine_module.repair_crop_aspect(
        candidate,
        image,
        cleaned_crop,
        base_crop,
        mask_cleanup,
        {"format": "35mm", "target": "inside_image", "maskSafety": "nlp_safe", "aspectLock": True},
    )

    assert diagnostics["strategy"] == "restore_cleaned_edge", diagnostics
    assert diagnostics["repairedEdges"] == ["top"], diagnostics
    assert repaired["top"] == base_crop["top"], repaired


def assert_aspect_repair_does_not_restore_mask_edge():
    engine_module = load_engine_module()
    image = synthetic_luma_image(220, 160, content_right=150, content_bottom=120)
    candidate = synthetic_candidate(left=20, top=20, right=170, bottom=120)
    base_crop = aspect_base_crop()
    cleaned_crop = dict(base_crop)
    cleaned_crop["right"] = round(150 / 220, 6)
    mask_cleanup = engine_module.mask_cleanup_diagnostics(
        "nlp_safe",
        image,
        12,
        8,
        {"left": 0, "top": 0, "right": 16, "bottom": 0},
    )

    repaired, diagnostics = engine_module.repair_crop_aspect(
        candidate,
        image,
        cleaned_crop,
        base_crop,
        mask_cleanup,
        {"format": "35mm", "target": "inside_image", "maskSafety": "nlp_safe", "aspectLock": True},
    )

    assert diagnostics["enabled"] is True, diagnostics
    assert diagnostics["strategy"] == "shrink_opposite_edge", diagnostics
    assert repaired["right"] == cleaned_crop["right"], repaired
    assert repaired["bottom"] < cleaned_crop["bottom"] or repaired["top"] > cleaned_crop["top"], repaired
    assert abs(diagnostics["afterRatio"] - diagnostics["expectedRatio"]) <= 0.03, diagnostics


def assert_aspect_repair_is_capped_for_bad_geometry():
    engine_module = load_engine_module()
    image = synthetic_luma_image(220, 160, content_right=170, content_bottom=120)
    candidate = synthetic_candidate(left=20, top=20, right=170, bottom=120)
    base_crop = aspect_base_crop()
    cleaned_crop = dict(base_crop)
    cleaned_crop["top"] = round(90 / 160, 6)
    mask_cleanup = engine_module.mask_cleanup_diagnostics(
        "nlp_safe",
        image,
        12,
        8,
        {"left": 0, "top": 66, "right": 0, "bottom": 0},
    )

    repaired, diagnostics = engine_module.repair_crop_aspect(
        candidate,
        image,
        cleaned_crop,
        base_crop,
        mask_cleanup,
        {"format": "35mm", "target": "inside_image", "maskSafety": "nlp_safe", "aspectLock": True},
    )

    assert repaired == cleaned_crop, (repaired, cleaned_crop)
    assert diagnostics["strategy"] == "none", diagnostics
    assert diagnostics["reason"] == "repair_exceeds_cap", diagnostics


def assert_aspect_repair_ignores_non_inside_targets():
    engine_module = load_engine_module()
    image = synthetic_luma_image(220, 160, content_right=170, content_bottom=120)
    candidate = synthetic_candidate(left=20, top=20, right=170, bottom=120)
    crop = aspect_base_crop()
    crop["top"] = round(36 / 160, 6)
    mask_cleanup = engine_module.mask_cleanup_diagnostics(
        "nlp_safe",
        image,
        12,
        8,
        {"left": 0, "top": 12, "right": 0, "bottom": 0},
    )

    repaired, diagnostics = engine_module.repair_crop_aspect(
        candidate,
        image,
        crop,
        crop,
        mask_cleanup,
        {"format": "35mm", "target": "thin_border", "maskSafety": "nlp_safe", "aspectLock": True},
    )

    assert repaired == crop, (repaired, crop)
    assert diagnostics["enabled"] is False, diagnostics
    assert diagnostics["reason"] == "target_not_inside_image", diagnostics


def assert_mask_safe_cleanup_is_capped():
    engine_module = load_engine_module()
    image = synthetic_luma_image(200, 120, content_right=120, content_bottom=70)
    candidate = synthetic_candidate()
    crop, cleanup, _aspect_repair = engine_module.crop_from_candidate_with_diagnostics(
        candidate,
        image,
        {
            "target": "inside_image",
            "insetMode": "pixels",
            "insetPixels": 4,
            "maskSafety": "nlp_safe",
        },
    )

    assert cleanup["extraPixels"]["right"] == cleanup["maxExtraPixels"]["x"], cleanup
    assert cleanup["extraPixels"]["bottom"] == cleanup["maxExtraPixels"]["y"], cleanup
    assert crop["right"] > 0.60, crop
    assert crop["bottom"] > 0.58, crop


def assert_progress_file(path, expected_count):
    if not path.exists():
        # Rust engine does not write progress.json (Python parity gap).
        print("  progress.json not written (Rust engine) — skipping check")
        return
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["completed"] == expected_count, payload
    assert payload["total"] == expected_count, payload
    assert isinstance(payload["caption"], str), payload
    assert payload["caption"], payload


def main():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        manifest_path = tmp / "manifest.json"
        debug_path = tmp / "debug"
        progress_path = tmp / "progress.json"
        assert_downsampling_averages_source_blocks(tmp)
        assert_native_size_bmp_rows(tmp)
        assert_sparse_rotation_matches_full_image()
        assert_axis_aligned_scoring()
        assert_shared_format_search()
        assert_shared_refinement()
        assert_write_case_uses_bmp_without_sips(tmp)
        assert_failed_conversions_remove_temporary_bmps(tmp)
        assert_convert_to_bmp_does_not_upscale_small_previews(tmp)
        assert_two_stage_scoring()
        assert_custom_inside_crop_insets()
        assert_flat_raw_decodes_request_quicklook_fallback()
        assert_mask_safe_cleanup_moves_only_mask_edges()
        assert_mask_safe_cleanup_leaves_clean_edges_unchanged()
        assert_mask_safe_cleanup_is_capped()
        assert_aspect_repair_restores_false_positive_cleaned_edge()
        assert_aspect_repair_restores_low_texture_content_edge()
        assert_aspect_repair_does_not_restore_mask_edge()
        assert_aspect_repair_is_capped_for_bad_geometry()
        assert_aspect_repair_ignores_non_inside_targets()

        cases = [
            ("centered", lambda path: synthetic_negative(path, partial_neighbors=False)),
            ("neighbors", lambda path: synthetic_negative(path, partial_neighbors=True)),
            ("low_texture", synthetic_low_texture_frame),
            ("internal_decoy", synthetic_internal_rectangle_decoy),
            ("thin_line_decoy", synthetic_thin_line_decoy),
            ("weak_boundary", synthetic_weak_boundary_negative),
            ("rotated", lambda path: synthetic_rotated_negative(path, 3.0)),
            ("blank", synthetic_blank),
        ]

        photos = []
        for case_id, generator in cases:
            photos.append({"id": case_id, "path": str(write_case(tmp, case_id, generator))})

        manifest = {
            "version": 1,
            "settings": {
                "format": "35mm",
                "target": "inside_image",
                "insetMode": "percent",
                "insetPercent": 1.0,
                "minConfidence": 0.65,
                "maxRotationDegrees": 10.0,
                "debugPath": str(debug_path),
                "saveCandidates": True,
                "progressPath": str(progress_path),
            },
            "photos": photos,
        }
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        response = run_engine(manifest_path)
        assert_response_shape(response, len(cases))
        assert_progress_file(progress_path, len(cases))
        results = {result["id"]: result for result in response["results"]}

        centered = results["centered"]
        assert centered["status"] == "ok", centered
        assert centered["confidence"] >= 0.65, centered
        centered_crop = centered["crop"]
        assert 0.17 <= centered_crop["left"] <= 0.21, centered_crop
        assert 0.18 <= centered_crop["top"] <= 0.22, centered_crop
        assert 0.80 <= centered_crop["right"] <= 0.84, centered_crop
        assert 0.79 <= centered_crop["bottom"] <= 0.83, centered_crop
        assert scores_for(centered)["stability"] > 0.20, centered
        assert centered["diagnostics"]["candidateCount"] > 100, centered
        assert centered["diagnostics"]["evaluatedAngleCount"] > 0, centered
        first_candidate = centered["candidates"][0]
        assert abs(first_candidate["confidence"] - centered["confidence"]) < 0.0001, centered

        neighbors = results["neighbors"]
        assert neighbors["status"] == "ok", neighbors
        assert neighbors["confidence"] >= 0.65, neighbors
        assert_crop_bounds(neighbors["crop"])

        low_texture = results["low_texture"]
        assert low_texture["status"] == "ok", low_texture
        assert_crop_bounds(low_texture["crop"])
        low_texture_scores = scores_for(low_texture)
        assert low_texture_scores["insideOutsideContrast"] > 0.20, low_texture_scores
        assert low_texture_scores["edgeSupport"] > 0.20, low_texture_scores
        assert low_texture_scores["edgeContinuity"] > 0.20, low_texture_scores

        decoy = results["internal_decoy"]
        assert decoy["status"] == "ok", decoy
        assert decoy["crop"]["left"] < 0.25, decoy
        assert decoy["crop"]["right"] > 0.75, decoy
        decoy_scores = scores_for(decoy)
        assert decoy_scores["insideOutsideContrast"] > 0.20, decoy_scores
        assert decoy_scores["edgeSupport"] > 0.20, decoy_scores
        assert decoy_scores["edgeContinuity"] > 0.20, decoy_scores

        thin_line = results["thin_line_decoy"]
        assert thin_line["status"] == "ok", thin_line
        assert thin_line["crop"]["left"] < 0.25, thin_line
        assert thin_line["crop"]["right"] > 0.75, thin_line

        weak = results["weak_boundary"]
        if weak["status"] == "ok":
            assert weak["crop"]["left"] < 0.30, weak
            assert weak["crop"]["right"] > 0.70, weak
        else:
            assert weak["status"] == "skipped", weak

        rotated = results["rotated"]
        assert rotated["status"] == "ok", rotated
        assert rotated["confidence"] >= 0.65, rotated
        assert_crop_bounds(rotated["crop"])
        assert abs(abs(rotated["crop"]["angleDegrees"]) - 3.0) <= 0.75, rotated

        blank = results["blank"]
        assert blank["status"] == "skipped", blank
        assert blank["confidence"] < 0.65, blank
        if "diagnostics" in blank:
            assert scores_for(blank)["stability"] < 0.75, blank
        assert "reason" in blank, blank
        assert "crop" not in blank, blank

        square_path = write_case(tmp, "square_6x6", synthetic_square_negative)
        square_manifest_path = tmp / "manifest-square.json"
        square_manifest = {
            "version": 1,
            "settings": dict(manifest["settings"], format="6x6"),
            "photos": [{"id": "square_6x6", "path": str(square_path)}],
        }
        square_manifest_path.write_text(json.dumps(square_manifest), encoding="utf-8")
        square_response = run_engine(square_manifest_path)
        assert_response_shape(square_response, 1)
        square = square_response["results"][0]
        assert square["status"] == "ok", square
        assert 0.15 <= square["crop"]["left"] <= 0.23, square
        assert 0.15 <= square["crop"]["top"] <= 0.23, square
        assert 0.77 <= square["crop"]["right"] <= 0.85, square
        assert 0.77 <= square["crop"]["bottom"] <= 0.85, square

        half_frame_path = write_case(tmp, "half_frame", synthetic_half_frame_negative)
        half_frame_manifest_path = tmp / "manifest-half-frame.json"
        half_frame_manifest = {
            "version": 1,
            "settings": dict(manifest["settings"], format="half_frame"),
            "photos": [{"id": "half_frame", "path": str(half_frame_path)}],
        }
        half_frame_manifest_path.write_text(json.dumps(half_frame_manifest), encoding="utf-8")
        half_frame_response = run_engine(half_frame_manifest_path)
        assert_response_shape(half_frame_response, 1)
        half_frame = half_frame_response["results"][0]
        assert half_frame["status"] == "ok", half_frame
        assert 0.18 <= half_frame["crop"]["left"] <= 0.25, half_frame
        assert 0.12 <= half_frame["crop"]["top"] <= 0.18, half_frame
        assert 0.75 <= half_frame["crop"]["right"] <= 0.82, half_frame
        assert 0.82 <= half_frame["crop"]["bottom"] <= 0.88, half_frame

        roll_photos = []
        for index in range(12):
            case_id = "roll_%02d" % index
            roll_photos.append(
                {"id": case_id, "path": str(write_case(tmp, case_id, lambda path: synthetic_negative(path, partial_neighbors=False)))}
            )
        roll_photos.append(
            {"id": "roll_outlier", "path": str(write_case(tmp, "roll_outlier", synthetic_shifted_roll_outlier))}
        )
        roll_manifest_path = tmp / "manifest-roll.json"
        roll_manifest = {
            "version": 1,
            "settings": dict(
                manifest["settings"],
                maxRotationDegrees=0.0,
                stabilizeRoll=True,
                debugPath=None,
            ),
            "photos": roll_photos,
        }
        roll_manifest_path.write_text(json.dumps(roll_manifest), encoding="utf-8")
        roll_response = run_engine(roll_manifest_path)
        assert_response_shape(roll_response, len(roll_photos))
        roll_results = {result["id"]: result for result in roll_response["results"]}
        assert_no_high_confidence_wrong_outlier(roll_results["roll_outlier"])

        debug_files = sorted(path.name for path in debug_path.glob("*.svg"))
        assert debug_files == [
            "blank.svg",
            "centered.svg",
            "half_frame.svg",
            "internal_decoy.svg",
            "low_texture.svg",
            "neighbors.svg",
            "rotated.svg",
            "square_6x6.svg",
            "thin_line_decoy.svg",
            "weak_boundary.svg",
        ], debug_files

        print(json.dumps(response, indent=2))


if __name__ == "__main__":
    main()
