from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

import math

from .geometry import Candidate, WorkingImage, aspect_ratio_error, border_luma_median, bounds_ratio, clamp, crop_pixel_bounds, normalized_crop_from_pixels, percentile, rotate_working_image
from .profiles import ASPECT_REPAIR_TOLERANCE, FORMAT_PRESETS, MASK_SAFETY_PRESETS, TARGET_INSET_PERCENT, aspect_lock, aspect_repair_max_percent, mask_safety, target_inset_percent
from .scoring import band_values, rotated_sampler
from .corners import rounded_corner_inset
from .squares import square_detail, square_perforations

def crop_inset_pixels(candidate: Candidate, settings: Any) -> Tuple[float, float]:
    if isinstance(settings, (int, float)):
        inset_percent = float(settings)
        return (
            (candidate.right - candidate.left) * inset_percent / 100.0,
            (candidate.bottom - candidate.top) * inset_percent / 100.0,
        )

    if not isinstance(settings, dict):
        settings = {}

    target = str(settings.get("target", "inside_image"))
    if target == "inside_image" and settings.get("insetMode") == "auto":
        return 2.0, 2.0
    if target == "inside_image" and str(settings.get("insetMode", "percent")) == "pixels":
        inset_pixels = max(0.0, float(settings.get("insetPixels", 30.0)))
        return inset_pixels, inset_pixels

    inset_percent = target_inset_percent(settings)
    return (
        (candidate.right - candidate.left) * inset_percent / 100.0,
        (candidate.bottom - candidate.top) * inset_percent / 100.0,
    )

def mask_cleanup_diagnostics(safety: str, image: WorkingImage, max_x: int, max_y: int, extra: Dict[str, int]) -> Dict[str, Any]:
    edges = [edge for edge in ("left", "top", "right", "bottom") if extra[edge] > 0]
    return {
        "maskSafety": safety,
        "edges": edges,
        "extraPixels": {
            "left": int(extra["left"]),
            "top": int(extra["top"]),
            "right": int(extra["right"]),
            "bottom": int(extra["bottom"]),
        },
        "extraNormalized": {
            "left": round(extra["left"] / float(max(1, image.width)), 6),
            "top": round(extra["top"] / float(max(1, image.height)), 6),
            "right": round(extra["right"] / float(max(1, image.width)), 6),
            "bottom": round(extra["bottom"] / float(max(1, image.height)), 6),
        },
        "maxExtraPixels": {
            "x": int(max_x),
            "y": int(max_y),
        },
    }

def mean(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    return sum(values) / len(values)

def value_spread(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    return percentile(values, 0.90) - percentile(values, 0.10)

def vertical_strip_values(image: WorkingImage, left: int, right: int, top: int, bottom: int, step: int) -> List[float]:
    height = max(1, bottom - top)
    trim = max(0, int(height * 0.08))
    return band_values(image, left, top + trim, right, bottom - trim, step)

def horizontal_strip_values(image: WorkingImage, left: int, right: int, top: int, bottom: int, step: int) -> List[float]:
    width = max(1, right - left)
    trim = max(0, int(width * 0.08))
    return band_values(image, left + trim, top, right - trim, bottom, step)

def edge_band_values(
    image: WorkingImage,
    edge: str,
    candidate: Candidate,
    left: int,
    top: int,
    right: int,
    bottom: int,
    band: int,
    deep_offset: int,
) -> Tuple[List[float], List[float], List[float]]:
    step = max(1, min(max(1, right - left), max(1, bottom - top)) // 90)

    if edge == "left":
        edge_values = vertical_strip_values(image, left, min(right, left + band), top, bottom, step)
        mask_values = vertical_strip_values(image, candidate.left, left, top, bottom, step)
        content_left = min(right, left + deep_offset)
        content_values = vertical_strip_values(image, content_left, min(right, content_left + band), top, bottom, step)
        center_x = max(left, min(right - band, (left + right - band) // 2))
        content_values += vertical_strip_values(image, center_x, min(right, center_x + band), top, bottom, step)
    elif edge == "right":
        edge_values = vertical_strip_values(image, max(left, right - band), right, top, bottom, step)
        mask_values = vertical_strip_values(image, right, candidate.right, top, bottom, step)
        content_right = max(left, right - deep_offset)
        content_values = vertical_strip_values(image, max(left, content_right - band), content_right, top, bottom, step)
        center_x = max(left, min(right - band, (left + right - band) // 2))
        content_values += vertical_strip_values(image, center_x, min(right, center_x + band), top, bottom, step)
    elif edge == "top":
        edge_values = horizontal_strip_values(image, left, right, top, min(bottom, top + band), step)
        mask_values = horizontal_strip_values(image, left, right, candidate.top, top, step)
        content_top = min(bottom, top + deep_offset)
        content_values = horizontal_strip_values(image, left, right, content_top, min(bottom, content_top + band), step)
        center_y = max(top, min(bottom - band, (top + bottom - band) // 2))
        content_values += horizontal_strip_values(image, left, right, center_y, min(bottom, center_y + band), step)
    else:
        edge_values = horizontal_strip_values(image, left, right, max(top, bottom - band), bottom, step)
        mask_values = horizontal_strip_values(image, left, right, bottom, candidate.bottom, step)
        content_bottom = max(top, bottom - deep_offset)
        content_values = horizontal_strip_values(image, left, right, max(top, content_bottom - band), content_bottom, step)
        center_y = max(top, min(bottom - band, (top + bottom - band) // 2))
        content_values += horizontal_strip_values(image, left, right, center_y, min(bottom, center_y + band), step)

    return edge_values, mask_values, content_values

def edge_looks_mask_like(edge_values: Sequence[float], mask_values: Sequence[float], content_values: Sequence[float]) -> bool:
    if not edge_values or not mask_values or not content_values:
        return False
    edge_mean = mean(edge_values)
    mask_mean = mean(mask_values)
    content_mean = mean(content_values)
    mask_content_delta = abs(mask_mean - content_mean)
    edge_mask_delta = abs(edge_mean - mask_mean)
    edge_content_delta = abs(edge_mean - content_mean)
    if (
        mask_content_delta >= 0.10
        and edge_mask_delta <= max(0.06, mask_content_delta * 0.60)
        and edge_content_delta >= max(0.06, mask_content_delta * 0.30)
    ):
        return True

    edge_spread = value_spread(edge_values)
    mask_spread = value_spread(mask_values)
    content_spread = value_spread(content_values)
    return (
        edge_spread <= max(0.07, content_spread * 0.35)
        and mask_spread >= max(0.18, content_spread * 1.25)
        and content_spread >= 0.12
        and edge_content_delta >= 0.05
    )

def mask_cleanup_enabled(settings: Any) -> bool:
    """True for the manual inside-crop modes with a mask safety level that
    looks for holder shadow along the frame's edges."""
    return (
        isinstance(settings, dict)
        and mask_safety(settings) != "minimal"
        and settings.get("insetMode") != "auto"
        and str(settings.get("target", "inside_image")) == "inside_image"
    )

def refine_crop_edges_for_mask(
    candidate: Candidate,
    image: WorkingImage,
    crop: Dict[str, float],
    settings: Any,
) -> Tuple[Dict[str, float], Dict[str, Any]]:
    safety = mask_safety(settings)
    preset = MASK_SAFETY_PRESETS[safety]
    candidate_width = max(1, candidate.right - candidate.left)
    candidate_height = max(1, candidate.bottom - candidate.top)
    max_x = int(round(candidate_width * float(preset["maxExtraPercent"]) / 100.0))
    max_y = int(round(candidate_height * float(preset["maxExtraPercent"]) / 100.0))
    extra = {"left": 0, "top": 0, "right": 0, "bottom": 0}

    if not mask_cleanup_enabled(settings) or max_x <= 0 or max_y <= 0:
        return crop, mask_cleanup_diagnostics(safety, image, max_x, max_y, extra)

    left = int(round(crop["left"] * image.width))
    top = int(round(crop["top"] * image.height))
    right = int(round(crop["right"] * image.width))
    bottom = int(round(crop["bottom"] * image.height))
    band_x = max(2, int(round(candidate_width * float(preset["bandPercent"]) / 100.0)))
    band_y = max(2, int(round(candidate_height * float(preset["bandPercent"]) / 100.0)))
    step_x = max(1, int(round(candidate_width * float(preset["stepPercent"]) / 100.0)))
    step_y = max(1, int(round(candidate_height * float(preset["stepPercent"]) / 100.0)))
    deep_x = max(band_x * 3, step_x * 6)
    deep_y = max(band_y * 3, step_y * 6)

    while extra["left"] < max_x and left + band_x + deep_x < right:
        values = edge_band_values(image, "left", candidate, left, top, right, bottom, band_x, deep_x)
        if not edge_looks_mask_like(*values):
            break
        delta = min(step_x, max_x - extra["left"])
        left += delta
        extra["left"] += delta

    while extra["right"] < max_x and left + band_x + deep_x < right:
        values = edge_band_values(image, "right", candidate, left, top, right, bottom, band_x, deep_x)
        if not edge_looks_mask_like(*values):
            break
        delta = min(step_x, max_x - extra["right"])
        right -= delta
        extra["right"] += delta

    while extra["top"] < max_y and top + band_y + deep_y < bottom:
        values = edge_band_values(image, "top", candidate, left, top, right, bottom, band_y, deep_y)
        if not edge_looks_mask_like(*values):
            break
        delta = min(step_y, max_y - extra["top"])
        top += delta
        extra["top"] += delta

    while extra["bottom"] < max_y and top + band_y + deep_y < bottom:
        values = edge_band_values(image, "bottom", candidate, left, top, right, bottom, band_y, deep_y)
        if not edge_looks_mask_like(*values):
            break
        delta = min(step_y, max_y - extra["bottom"])
        bottom -= delta
        extra["bottom"] += delta

    refined = {
        "left": round(clamp(left / float(image.width), 0.0, 1.0), 6),
        "top": round(clamp(top / float(image.height), 0.0, 1.0), 6),
        "right": round(clamp(right / float(image.width), 0.0, 1.0), 6),
        "bottom": round(clamp(bottom / float(image.height), 0.0, 1.0), 6),
        "angleDegrees": crop["angleDegrees"],
    }
    return refined, mask_cleanup_diagnostics(safety, image, max_x, max_y, extra)

def expected_aspect_ratio(candidate: Candidate, settings: Any) -> Optional[float]:
    if not isinstance(settings, dict):
        return None
    format_name = str(settings.get("format", "35mm"))
    if format_name == "auto" and abs((candidate.right-candidate.left) / max(1, candidate.bottom-candidate.top) - 1.) <= .04:
        return 1.
    if format_name == "auto" or format_name not in FORMAT_PRESETS:
        return None
    ratios = FORMAT_PRESETS[format_name]["ratios"]
    candidate_ratio = (candidate.right - candidate.left) / float(max(1, candidate.bottom - candidate.top))
    return min(ratios, key=lambda ratio: abs(math.log(candidate_ratio / ratio)))

def aspect_repair_diagnostics(
    enabled: bool,
    settings: Any,
    expected_ratio: Optional[float],
    before_ratio: float,
    after_ratio: float,
    repaired_edges: Sequence[str],
    strategy: str,
    reason: str,
) -> Dict[str, Any]:
    format_name = str(settings.get("format", "35mm")) if isinstance(settings, dict) else "35mm"
    return {
        "enabled": enabled,
        "format": format_name,
        "expectedRatio": None if expected_ratio is None else round(expected_ratio, 6),
        "beforeRatio": round(before_ratio, 6),
        "afterRatio": round(after_ratio, 6),
        "repairedEdges": list(repaired_edges),
        "strategy": strategy,
        "reason": reason,
    }

def restored_edge_is_safe(
    edge: str,
    candidate: Candidate,
    image: WorkingImage,
    proposed: Dict[str, int],
) -> bool:
    candidate_width = max(1, candidate.right - candidate.left)
    candidate_height = max(1, candidate.bottom - candidate.top)
    band = max(2, int(round((candidate_width if edge in ("left", "right") else candidate_height) * 0.025)))
    step = max(1, int(round((candidate_width if edge in ("left", "right") else candidate_height) * 0.0125)))
    deep = max(band * 3, step * 6)
    values = edge_band_values(
        image,
        edge,
        candidate,
        proposed["left"],
        proposed["top"],
        proposed["right"],
        proposed["bottom"],
        band,
        deep,
    )
    edge_values, mask_values, content_values = values
    if edge_values and mask_values and content_values:
        edge_mean = mean(edge_values)
        mask_mean = mean(mask_values)
        content_mean = mean(content_values)
        edge_mask_delta = abs(edge_mean - mask_mean)
        edge_content_delta = abs(edge_mean - content_mean)
        mask_content_delta = abs(mask_mean - content_mean)
        if mask_content_delta >= 0.08 and edge_content_delta + 0.025 < edge_mask_delta:
            return True
    return not edge_looks_mask_like(*values)

def apply_aspect_restore(
    edge: str,
    amount: int,
    current: Dict[str, int],
    base: Dict[str, int],
) -> Optional[Dict[str, int]]:
    proposed = dict(current)
    if edge == "top":
        proposed["top"] = max(base["top"], current["top"] - amount)
    elif edge == "bottom":
        proposed["bottom"] = min(base["bottom"], current["bottom"] + amount)
    elif edge == "left":
        proposed["left"] = max(base["left"], current["left"] - amount)
    elif edge == "right":
        proposed["right"] = min(base["right"], current["right"] + amount)
    if proposed["right"] <= proposed["left"] or proposed["bottom"] <= proposed["top"]:
        return None
    return proposed

def shrink_edge_for_aspect(
    current: Dict[str, int],
    expected_ratio: float,
    too_wide: bool,
    mask_extra: Dict[str, int],
    cap: int,
) -> Tuple[Optional[Dict[str, int]], List[str]]:
    proposed = dict(current)
    width = current["right"] - current["left"]
    height = current["bottom"] - current["top"]
    if too_wide:
        desired_width = int(round(height * expected_ratio))
        amount = width - desired_width
        if amount <= 0 or amount > cap:
            return None, []
        edge = "right" if mask_extra.get("right", 0) <= mask_extra.get("left", 0) else "left"
        proposed[edge] = proposed[edge] - amount if edge == "right" else proposed[edge] + amount
    else:
        desired_height = int(round(width / expected_ratio))
        amount = height - desired_height
        if amount <= 0 or amount > cap:
            return None, []
        edge = "bottom" if mask_extra.get("bottom", 0) <= mask_extra.get("top", 0) else "top"
        proposed[edge] = proposed[edge] - amount if edge == "bottom" else proposed[edge] + amount
    if proposed["right"] <= proposed["left"] or proposed["bottom"] <= proposed["top"]:
        return None, []
    return proposed, [edge]

def square_left_trim(bounds, image, angle, trim):
    """Bias by at most 1% when only one edge has strong fine detail."""
    mid = trim // 2
    span = bounds["bottom"] - bounds["top"]
    if trim < 2 or span < 160:
        return mid
    sample = rotated_sampler(image, angle)

    def detail(x):
        ys = (bounds["top"] + span * i // 130 for i in range(1, 129))
        return sum(abs(sample(x, y) - sample(x, y + 1)) for y in ys)

    left = max(detail(bounds["left"] + d) for d in (0, 2, 4))
    right = max(detail(bounds["right"] - d) for d in (1, 3, 5))
    reserve = trim // 8
    if left > 2 and left > 3*right:
        return max(reserve, mid - span//100)
    if right > 2 and right > 3*left:
        return min(trim-reserve, mid + span//100)
    return mid


def repair_crop_aspect(
    candidate: Candidate,
    image: WorkingImage,
    crop: Dict[str, float],
    base_crop: Dict[str, float],
    mask_cleanup: Dict[str, Any],
    settings: Any,
    protected_gap=None,
) -> Tuple[Dict[str, float], Dict[str, Any]]:
    current = crop_pixel_bounds(crop, image)
    base = crop_pixel_bounds(base_crop, image)
    before_ratio = bounds_ratio(current)
    if not isinstance(settings, dict) or str(settings.get("target", "inside_image")) != "inside_image":
        return crop, aspect_repair_diagnostics(False, settings, None, before_ratio, before_ratio, [], "none", "target_not_inside_image")
    expected_ratio = expected_aspect_ratio(candidate, settings)
    if not aspect_lock(settings):
        return crop, aspect_repair_diagnostics(False, settings, expected_ratio, before_ratio, before_ratio, [], "none", "aspect_lock_disabled")
    if expected_ratio is None:
        return crop, aspect_repair_diagnostics(False, settings, None, before_ratio, before_ratio, [], "none", "unknown_format")
    inscribe = (abs(before_ratio-1.) <= .06 or
                (1. < before_ratio <= 1.13 and all(square_perforations(image, candidate))))
    if expected_ratio == 1 and before_ratio != 1 and inscribe:
        # Fit inside the safe area. Expanding any side could reintroduce
        # the inter-frame gap into a square intended for conversion.
        delta = current["right"] - current["left"] - current["bottom"] + current["top"]
        first, last = ("left", "right") if delta > 0 else ("top", "bottom")
        trim = abs(delta) // 2
        if delta > 0 and settings.get("insetMode") == "auto":
            if protected_gap and delta <= (current["bottom"]-current["top"])//40:
                trim = delta if protected_gap[0] else 0
            else:
                trim = square_left_trim(current, image, crop["angleDegrees"], delta)
        current[first] += trim
        current[last] -= abs(delta)-trim
        edges = [edge for edge, amount in ((first, trim), (last, abs(delta)-trim)) if amount]
        return (normalized_crop_from_pixels(current, image, crop["angleDegrees"]),
                aspect_repair_diagnostics(True, settings, 1., before_ratio, 1., edges,
                                          "inscribed_square", "square_format"))
    if aspect_ratio_error(before_ratio, expected_ratio) <= ASPECT_REPAIR_TOLERANCE:
        return crop, aspect_repair_diagnostics(True, settings, expected_ratio, before_ratio, before_ratio, [], "none", "ratio_within_tolerance")

    mask_extra = (mask_cleanup.get("extraPixels") or {}) if isinstance(mask_cleanup, dict) else {}
    candidate_width = max(1, candidate.right - candidate.left)
    candidate_height = max(1, candidate.bottom - candidate.top)
    max_percent = aspect_repair_max_percent(settings)
    cap_x = max(1, int(round(candidate_width * max_percent / 100.0)))
    cap_y = max(1, int(round(candidate_height * max_percent / 100.0)))
    width = current["right"] - current["left"]
    height = current["bottom"] - current["top"]
    too_wide = before_ratio > expected_ratio
    restore_edges = ("top", "bottom") if too_wide else ("left", "right")
    restore_needed = int(round((width / expected_ratio) - height)) if too_wide else int(round((height * expected_ratio) - width))
    cap = cap_y if too_wide else cap_x

    ordered_edges = sorted(
        (edge for edge in restore_edges if int(mask_extra.get(edge, 0) or 0) > 0),
        key=lambda edge: int(mask_extra.get(edge, 0) or 0),
        reverse=True,
    )
    for edge in ordered_edges:
        available = current[edge] - base[edge] if edge in ("top", "left") else base[edge] - current[edge]
        amount = min(max(0, restore_needed), max(0, available), cap)
        if amount <= 0:
            continue
        proposed = apply_aspect_restore(edge, amount, current, base)
        if proposed is None or not restored_edge_is_safe(edge, candidate, image, proposed):
            continue
        after_ratio = bounds_ratio(proposed)
        if aspect_ratio_error(after_ratio, expected_ratio) <= ASPECT_REPAIR_TOLERANCE:
            repaired = normalized_crop_from_pixels(proposed, image, crop["angleDegrees"])
            return repaired, aspect_repair_diagnostics(True, settings, expected_ratio, before_ratio, after_ratio, [edge], "restore_cleaned_edge", "restored_cleaned_edge")

    shrink_cap = cap_x if too_wide else cap_y
    proposed, repaired_edges = shrink_edge_for_aspect(current, expected_ratio, too_wide, mask_extra, shrink_cap)
    if proposed is None:
        return crop, aspect_repair_diagnostics(True, settings, expected_ratio, before_ratio, before_ratio, [], "none", "repair_exceeds_cap")
    after_ratio = bounds_ratio(proposed)
    repaired = normalized_crop_from_pixels(proposed, image, crop["angleDegrees"])
    return repaired, aspect_repair_diagnostics(True, settings, expected_ratio, before_ratio, after_ratio, repaired_edges, "shrink_opposite_edge", "restored_edge_unsafe")

def _deep_holder_step(c, image, bottom, sample):
    """Look beyond partial sprockets for a signed step near the expected exposure."""
    w, h = c.right-c.left, c.bottom-c.top
    excess = h-w*2//3
    if not .62 <= h/image.height <= .86 or w*100 < h*143 or excess < h//100:
        return 0
    radius = max(3, h//80)
    step = max(1, (h+240)//480)

    def y(d):
        return c.bottom-1-d if bottom else c.top+d

    strongest, inset = .10*64, 0
    for d in range(max(step, excess-radius), excess+radius+1):
        xs = (c.left+w*(i+2)//67 for i in range(64))
        score = sum(clamp((sample(x, y(d-step))-sample(x, y(d+step)))/.026, -1., 1.) for x in xs)
        if score > strongest:
            strongest, inset = score, d+(h+109)//110
    return inset


def _clean_edge_reserve(short: int) -> int:
    """Larger margins require visible film, holder, or corner evidence."""
    return min(3, max(2, (short+269)//270))


def _unlocked_gap_insets(candidate: Candidate, image: WorkingImage) -> List[int]:
    # Inspect the clear-film step at both ends of a slightly bowed side.
    sample = rotated_sampler(image, candidate.angle_degrees)
    h = candidate.bottom - candidate.top
    reserve = _clean_edge_reserve(min(h, candidate.right - candidate.left))
    result = []
    for pos, sign in ((candidate.left, 1), (candidate.right-1, -1)):
        votes = [0]*3
        for i in range(1, 65):
            y = candidate.top + h*i//65
            lane = [sample(max(0, pos+sign*d), y) for d in range(-3, 5)]
            peak = max(lane[:5])
            if peak < .45:
                continue
            best, depth = .025, 0
            for k, (a, b, c) in enumerate(zip(lane, lane[1:], lane[2:])):
                if a < peak - .05:
                    continue
                change = min(a-c, 1.6*(a-b), .12)
                if change > best:
                    best, depth = change, max(0, k-2)
            for d in range(depth):
                votes[d] += 1
        result.append(max((reserve+i+1 for i, n in enumerate(votes) if n >= 6), default=0))
    return result


def tight_insets(candidate: Candidate, image: WorkingImage) -> List[int]:
    """Look for transparent film between the black holder and exposed image."""
    sample = rotated_sampler(image, candidate.angle_degrees)
    l, t, r, b = candidate.left, candidate.top, candidate.right, candidate.bottom
    short = min(r - l, b - t)
    insets = list(rounded_corner_inset(candidate, image))
    if short < 160:
        return insets
    limit = short * 3 // 100
    reserve = _clean_edge_reserve(short)
    square = abs((r-l) - (b-t))*100 <= short*6
    edges = [(l, 1, t, b), (t, 1, l, r), (r - 1, -1, t, b), (b - 1, -1, l, r)]
    for edge, (pos, sign, start, end) in enumerate(edges):
        drops = []
        sharp = 0
        dark = bright = white = 0
        peaks = []
        rises = []
        ramp_support = [0]*7
        crossed = [0]*4
        thin_rail = square and ((edge == 1 and t <= image.height//80) or
                                (edge == 3 and image.height-b <= image.height//80))
        rim = [0]*4
        clear = 0
        before = on_edge = 0.
        span = end - start
        for i in range(64):
            q = start + span * (i + 2) // 67

            def at(d):
                p = max(0, pos + sign * d)
                return sample(p, q) if edge % 2 == 0 else sample(q, p)

            outside = at(-(limit // 2))
            # At a thin rail, one end can still have clear film running
            # in from outside the frame to the first retained row.
            if thin_rail:
                base = at(reserve-1)
                if (base >= .55 and base-max(at(reserve+1), at(reserve+2)) >= .075 and
                        all(abs(at(p)-base) <= .05 for p in range(-1, reserve-1))):
                    rim[i//16] += 1
            if not square and edge % 2 and outside < .36:
                base = max(at(-3), at(-2))
                if base >= .60 and base - max(at(0), at(1)) > .025:
                    crossed[i // 16] += 1
            if square and edge % 2 == 0 and outside >= .42 and abs(outside-at(-3)) < .03:
                clear += 1
                before += clamp((at(-2)-at(-1))/.06, -1., 1.)
                on_edge += clamp((at(-1)-at(0))/.06, -1., 1.)
            if outside >= .36:
                continue
            dark += 1
            peak_at = max(range(min(limit//2, 6)+1), key=at)
            peak = at(peak_at)
            peaks.append(peak)
            if peak - outside >= (.08 if square else .16) and outside < .20:
                if square:
                    for d in range(1, peak_at+1):
                        ramp_support[d] += at(d)-at(d-1) > .06*peak
                fraction = .91 if square else .80
                rises.append(next(d for d in range(peak_at+1) if at(d) >= outside + fraction*(peak-outside)))
            if peak < .56:
                continue
            bright += 1
            white += peak >= .91
            for d in range(max(2, peak_at+1), limit + 1):
                if at(d) < peak - .045 and at(d + 1) < peak - .045:
                    drops.append(d)
                    if square:
                        a, before_drop, c, after = (at(d+i) for i in (-2, -1, 0, 1))
                        sharp += a-after >= .08 or max(a-before_drop, before_drop-c, c-after) >= .04
                    break

        count = len(drops)
        if len(rises) >= 32:
            index = 9*len(rises)//10 if square else 3*len(rises)//4
            margin = sorted(rises)[index]+2
            if square and dark >= 48 and bright < 48:
                # Ignore isolated highlights beyond a dark holder.
                last = max((i for i, n in enumerate(ramp_support) if n >= 16), default=0)
                margin = min(margin, last+3)
            insets[edge] = max(insets[edge], margin)
        if square:
            if max(rim) >= 5:
                insets[edge] = max(insets[edge], reserve+2)
            if clear >= 56 and before >= 28 and before > on_edge+4 and insets[edge] == 2:
                # Keep a pixel when the step continues across the edge.
                insets[edge] = int(on_edge >= .25*clear)
            # A bright sky touching the rail is not evidence of clear film.
            if dark >= 32 and count >= 12:
                drops.sort()
                if bright < 48 and drops[11] == 2:
                    insets[edge] = max(insets[edge], 5)
                spread = max(2, short//160)
                depth = drops[count//2]
                # Large density differences before a distant line are
                # evidence of picture detail rather than clear film.
                textured = sum(abs(a-b) > .05 for a, b in zip(peaks, peaks[1:])) >= 16
                peaks.sort()
                variation = peaks[9*dark//10] - peaks[dark//10]
                if depth > spread+2 and (textured or (bright < 48 and variation > .14)):
                    continue
                aligned = sum(abs(d-depth) <= spread for d in drops)
                width = drops[3*count//4] - drops[count//4]
                if bright>=48 and white<48 and depth>3 and width>0 and count<32 and 3*sharp<count:
                    continue
                curved = count >= 48 and aligned*5 >= count*3 and width <= spread+1
                if (aligned >= 18 and width <= spread) or curved or (aligned == count and width == 0):
                    inner = min(drops[count*7//8], depth+spread)
                    margin = 3 if count >= 32 else 2
                    insets[edge] = max(insets[edge], min(inner+margin, limit+1))
                elif depth <= spread+2 and bright >= 48 and (
                        aligned >= 32 or (aligned >= 28 and bright >= 56 and variation < .09)):
                    insets[edge] = max(insets[edge], min(depth+3, limit+1))
                elif white >= 48 and count >= 12:
                    insets[edge] = max(insets[edge], drops[count*3//4]+2)
            continue
        if dark >= 36 and (count >= 12 or bright >= 48):
            # Clear film already ends outside the crop across all four quarters.
            if count < 32 and min(crossed) >= 10 and sum(crossed) >= 52:
                insets[edge] = max(insets[edge], 3)
                continue
            drops.sort()
            measured = drops[count * 3 // 4] if count >= 12 else 0
            depth = max(measured, short // 160)
            if bright >= 48 and count * 2 < bright and short * 144 <= span * 100 < short * 149:
                depth = max(depth, short - span * 2 // 3)
            elif count < 32:
                depth = min(depth, short // 75)
            insets[edge] = max(insets[edge], min(depth + 2, limit + 1))
            if edge % 2:
                insets[edge] = max(insets[edge], _deep_holder_step(candidate, image, edge == 3, sample))
    return [n+reserve-2 if n <= 2 else n for n in insets]


def crop_from_candidate(candidate: Candidate, image: WorkingImage, settings: Any) -> Dict[str, float]:
    crop, _mask_cleanup, _aspect_repair = crop_from_candidate_with_diagnostics(candidate, image, settings)
    return crop

def crop_from_candidate_with_diagnostics(candidate: Candidate, image: WorkingImage, settings: Any) -> Tuple[Dict[str, float], Dict[str, Any], Dict[str, Any]]:
    width = image.width
    height = image.height
    inset_x, inset_y = crop_inset_pixels(candidate, settings)
    left_inset, top_inset, right_inset, bottom_inset = inset_x, inset_y, inset_x, inset_y
    protected_gap = None
    if isinstance(settings, dict) and settings.get("insetMode") == "auto" and settings.get("target", "inside_image") == "inside_image":
        left_inset, top_inset, right_inset, bottom_inset = tight_insets(candidate, image)
        w, h = candidate.right-candidate.left, candidate.bottom-candidate.top
        if (not aspect_lock(settings) and settings.get("format") in ("auto", "6x6")
                and min(w, h) >= 160 and abs(w-h)*25 <= h):
            a, b = _unlocked_gap_insets(candidate, image)
            left_inset = max(left_inset, a)
            right_inset = max(right_inset, b)
        if abs(w-h)*25 <= h and candidate.top > 2 and candidate.bottom+2 < height:
            reserve = _clean_edge_reserve(min(w, h))
            gap = square_detail(image, candidate.left, candidate.right)
            if gap and abs(gap[1]-math.tan(math.radians(candidate.angle_degrees))) <= .0001:
                if gap[0] and right_inset <= reserve:
                    right_inset, protected_gap = gap[2], gap
                elif not gap[0] and left_inset <= reserve:
                    left_inset, protected_gap = gap[2], gap
    if isinstance(settings, dict) and settings.get("target", "inside_image") == "inside_image":
        top, bottom = square_perforations(image, candidate)
        if top and bottom:
            top_inset = max(top_inset, top-candidate.top)
            bottom_inset = max(bottom_inset, candidate.bottom+bottom-height)

    crop = {
        "left": round(clamp((candidate.left + left_inset) / width, 0.0, 1.0), 6),
        "top": round(clamp((candidate.top + top_inset) / height, 0.0, 1.0), 6),
        "right": round(clamp((candidate.right - right_inset) / width, 0.0, 1.0), 6),
        "bottom": round(clamp((candidate.bottom - bottom_inset) / height, 0.0, 1.0), 6),
        "angleDegrees": round(candidate.angle_degrees, 2),
    }
    base_crop = dict(crop)
    # The candidate's edges are measured on the image turned level. The mask
    # cleanup and the aspect repair read pixels along those edges, so they
    # need the turned image too. Reading the unturned one runs across a
    # tilted edge into the border and over-crops the frame.
    if candidate.angle_degrees != 0.0 and mask_cleanup_enabled(settings):
        image = rotate_working_image(image, candidate.angle_degrees, border_luma_median(image))
    refined_crop, mask_cleanup = refine_crop_edges_for_mask(candidate, image, crop, settings)
    repaired_crop, aspect_repair = repair_crop_aspect(candidate, image, refined_crop, base_crop, mask_cleanup, settings, protected_gap)
    return repaired_crop, mask_cleanup, aspect_repair
