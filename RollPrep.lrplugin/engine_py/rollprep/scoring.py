from __future__ import annotations

import math
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from .geometry import Candidate, WorkingImage, candidate_iou, clamp, moving_average, percentile
from .profiles import EXPENSIVE_CANDIDATE_LIMIT, MAX_DIAGNOSTIC_CANDIDATES

def edge_profiles(image: WorkingImage) -> Tuple[List[float], List[float]]:
    width = image.width
    height = image.height

    pixels = image.luma
    row_edges = [0.0] * height
    previous = pixels[:width]
    for y in range(1, height):
        total = 0.0
        row = pixels[y*width:(y+1)*width]
        for a, b in zip(row, previous):
            total += a - b
        row_edges[y] = abs(total) / width
        previous = row

    col_edges = [0.0] * width
    previous = pixels[::width]
    for x in range(1, width):
        total = 0.0
        column = pixels[x::width]
        for a, b in zip(column, previous):
            total += a - b
        col_edges[x] = abs(total) / height
        previous = column

    smooth_radius = max(2, min(width, height) // 250)
    return moving_average(row_edges, smooth_radius), moving_average(col_edges, smooth_radius)

def peak_positions(profile: Sequence[float], limit: int) -> List[int]:
    if len(profile) < 8:
        return []

    margin = 2
    threshold = max(0.0005, percentile(profile, 0.50) * 0.5)
    peaks: List[Tuple[float, int]] = []

    for index in range(margin, len(profile) - margin):
        value = profile[index]
        if value < threshold:
            continue
        if value >= profile[index - 1] and value >= profile[index + 1]:
            peaks.append((value, index))

    peaks.sort(reverse=True)

    selected: List[int] = []
    min_distance = max(3, int(len(profile) * 0.008))
    # Preserve weak frame edges beside strong scene detail in another part of the scan.
    sections = max(1, limit // 2)
    for section in range(sections):
        count = 0
        for _, index in peaks:
            if index * sections // len(profile) != section:
                continue
            if all(abs(index - existing) >= min_distance for existing in selected):
                selected.append(index)
                count += 1
            if count == 2 or len(selected) == limit:
                break
        if len(selected) == limit:
            break
    for _, index in peaks:
        if len(selected) >= limit:
            break
        if all(abs(index - existing) >= min_distance for existing in selected):
            selected.append(index)
        if len(selected) >= limit:
            break

    # Add strong peaks just beyond the searchable range only if no
    # regular peak is close enough for the line fit to recover the edge.
    radius = max(5, int(len(profile) * .015))
    for pos, inward, outward in ((2, 3, 1), (len(profile)-3, len(profile)-4, len(profile)-2)):
        if (profile[pos] >= max(threshold, .025)
                and profile[inward] <= profile[pos] < profile[outward]
                and all(abs(other - pos) > radius for other in selected)):
            selected.append(pos)

    selected.sort()
    return selected

def aspect_score(width: int, height: int, preset: Dict[str, Any]) -> float:
    ratio = width / float(max(1, height))
    expected_ratios = preset["ratios"]
    best_delta = min(abs(math.log(ratio / expected)) for expected in expected_ratios)
    return clamp(1.0 - best_delta / 0.22, 0.0, 1.0)

def area_score(area_ratio: float, preset: Dict[str, Any]) -> float:
    if area_ratio < 0.15 or area_ratio > 0.995:
        return 0.0
    # Magnification is a capture choice, not a film-format property.
    return clamp(area_ratio / float(preset["area"]), 0.0, 1.0)

def symmetry_score(left: int, top: int, right: int, bottom: int, width: int, height: int) -> float:
    left_margin = left
    right_margin = width - right
    top_margin = top
    bottom_margin = height - bottom
    dx = abs(left_margin - right_margin) / max(1.0, width * 0.28)
    dy = abs(top_margin - bottom_margin) / max(1.0, height * 0.28)
    return clamp(1.0 - math.sqrt(dx * dx + dy * dy), 0.0, 1.0)

def texture_score(image: WorkingImage, left: int, top: int, right: int, bottom: int) -> float:
    width = max(1, right - left)
    height = max(1, bottom - top)
    inset_x = max(1, int(width * 0.08))
    inset_y = max(1, int(height * 0.08))
    sample_left = min(right - 1, left + inset_x)
    sample_right = max(sample_left + 1, right - inset_x)
    sample_top = min(bottom - 1, top + inset_y)
    sample_bottom = max(sample_top + 1, bottom - inset_y)

    step_x = max(1, (sample_right - sample_left) // 36)
    step_y = max(1, (sample_bottom - sample_top) // 36)
    values: List[float] = []

    for y in range(sample_top, sample_bottom, step_y):
        row = y * image.width
        values.extend(image.luma[row+sample_left:row+sample_right:step_x])

    if len(values) < 2:
        return 0.0

    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / len(values)
    return clamp(math.sqrt(variance) / 0.18, 0.0, 1.0)

def band_values(image: WorkingImage, left: int, top: int, right: int, bottom: int, step: int) -> List[float]:
    values: List[float] = []
    left, right, step = max(0, left), min(image.width, right), max(1, step)
    if left >= right or top >= bottom:
        return values
    for y in range(max(0, top), min(image.height, bottom), step):
        row = y * image.width
        values.extend(image.luma[row+left:row+right:step])
    return values

def mean_abs_delta(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b:
        return 0.0
    return abs((sum(a) / len(a)) - (sum(b) / len(b)))

def inside_outside_score(image: WorkingImage, left: int, top: int, right: int, bottom: int) -> float:
    width = max(1, right - left)
    height = max(1, bottom - top)
    band = max(3, int(min(width, height) * 0.035))
    step = max(1, min(width, height) // 80)
    pairs = (
        (band_values(image, left, top, left + band, bottom, step), band_values(image, left - band, top, left, bottom, step)),
        (band_values(image, right - band, top, right, bottom, step), band_values(image, right, top, right + band, bottom, step)),
        (band_values(image, left, top, right, top + band, step), band_values(image, left, top - band, right, top, step)),
        (band_values(image, left, bottom - band, right, bottom, step), band_values(image, left, bottom, right, bottom + band, step)),
    )
    deltas = [mean_abs_delta(inside, outside) for inside, outside in pairs]
    return clamp(sum(clamp(delta / 0.18, 0.0, 1.0) for delta in deltas) / 4.0, 0.0, 1.0)

def profile_support(profile: Sequence[float], index: int, start: int, end: int, norm: float) -> float:
    if index < 0 or index >= len(profile) or end <= start:
        return 0.0
    return clamp(profile[index] / max(norm, 1e-6), 0.0, 1.0)

def edge_support_score(row_edges: Sequence[float], col_edges: Sequence[float], left: int, top: int, right: int, bottom: int, edge_norm: float) -> float:
    scores = (
        profile_support(col_edges, left, top, bottom, edge_norm),
        profile_support(col_edges, right, top, bottom, edge_norm),
        profile_support(row_edges, top, left, right, edge_norm),
        profile_support(row_edges, bottom, left, right, edge_norm),
    )
    return sum(scores) / 4.0

def profile_continuity(profile: Sequence[float], index: int, norm: float) -> float:
    if index < 0 or index >= len(profile):
        return 0.0
    radius = max(2, len(profile) // 300)
    start = max(0, index - radius)
    end = min(len(profile), index + radius + 1)
    threshold = max(norm * 0.45, 0.015)
    values = profile[start:end]
    if not values:
        return 0.0
    supported = sum(1 for value in values if value >= threshold)
    return supported / float(len(values))

def edge_continuity_score(row_edges: Sequence[float], col_edges: Sequence[float], left: int, top: int, right: int, bottom: int, edge_norm: float) -> float:
    scores = (
        profile_continuity(col_edges, left, edge_norm),
        profile_continuity(col_edges, right, edge_norm),
        profile_continuity(row_edges, top, edge_norm),
        profile_continuity(row_edges, bottom, edge_norm),
    )
    return clamp(sum(scores) / 4.0, 0.0, 1.0)

def cheap_score(edge: float, aspect: float, center: float, area: float) -> float:
    return .30 * edge + .50 * aspect + .10 * center + .10 * area


class AngleProfile:
    """Edge measurements shared by all formats, without holding the pixels."""
    def __init__(self, image: WorkingImage):
        self.rows, self.cols = edge_profiles(image)
        self.norm = max(percentile(self.rows, 0.95), percentile(self.cols, 0.95), 1e-6)
        self.x_spans = self.spans(self.cols)
        self.y_spans = self.spans(self.rows)

    @staticmethod
    def spans(edges):
        peaks = peak_positions(edges, 32)
        size = len(edges)
        spans = []
        for a in peaks:
            for b in peaks:
                if size*.25 <= b-a <= size*.995:
                    offset = (a + b - size) / size
                    spans.append((a, b, b-a, offset*offset))
        return spans

    def preliminary(self, preset):
        # The aspect and area priors depend on the span lengths, not where
        # they occur. Repeated lengths are common in textured photographs.
        image_area = len(self.cols) * len(self.rows)
        valid_heights = {}
        preliminary = []
        for left, right, w, dx2 in self.x_spans:
            if w not in valid_heights:
                valid_heights[w] = self.matching_heights(w, image_area, preset)
            sides = self.cols[left] + self.cols[right]
            for top, bottom, dy2, a_score, ar_score in valid_heights[w]:
                e_score = min(1.0, (sides + self.rows[top] + self.rows[bottom]) / (4.0 * self.norm))
                c_score = max(0.0, 1.0 - math.sqrt(dx2 + dy2) / .85)
                score = cheap_score(e_score, a_score, c_score, ar_score)
                preliminary.append((score, left, top, right, bottom, e_score, a_score, c_score, ar_score))
        return preliminary

    def matching_heights(self, width, image_area, preset):
        sizes = {}
        accepted = []
        for top, bottom, h, dy2 in self.y_spans:
            if h not in sizes:
                area = width*h / image_area
                aspect = aspect_score(width, h, preset) if .15 <= area <= .995 else 0.
                sizes[h] = aspect, area_score(area, preset) if aspect > .05 else 0.
            aspect, area = sizes[h]
            if area > .05:
                accepted.append((top, bottom, dy2, aspect, area))
        return accepted


def cheap_variant_candidates(profile: AngleProfile, angle_degrees: float, preset: Dict[str, Any]) -> List[Candidate]:
    # Preserve the stable enumeration order for tied variant scores. Only
    # construct the five candidates that can contribute to stability.
    preliminary = profile.preliminary(preset)
    preliminary.sort(key=lambda item: item[0] - abs(angle_degrees) * .0015, reverse=True)
    return [
        Candidate(left, top, right, bottom, angle_degrees, score, edge, aspect, center, area,
                  0.0, symmetry_score(left, top, right, bottom, len(profile.cols), len(profile.rows)))
        for score, left, top, right, bottom, edge, aspect, center, area
        in preliminary[:MAX_DIAGNOSTIC_CANDIDATES]
    ]


class AngleResult(NamedTuple):
    best: Optional[Candidate]
    distinct: List[Candidate]
    count: int
    complete: bool


def evaluated_candidates(
    image: WorkingImage,
    profile: AngleProfile,
    angle_degrees: float,
    preset: Dict[str, Any],
    expanded: bool,
    measurements: dict,
) -> AngleResult:
    preliminary = profile.preliminary(preset)
    preliminary.sort(reverse=True)

    def score(index, defer_weak):
        _, left, top, right, bottom, e_score, a_score, c_score, ar_score = preliminary[index]
        rect = (left, top, right, bottom)
        if rect not in measurements:
            measurements[rect] = {"boundary": frame_boundary_support(image, *rect)}
        metrics = measurements[rect]
        boundary = metrics["boundary"]
        weak = min(boundary) < .15
        if weak and defer_weak:
            return None
        if "details" not in metrics:
            metrics["details"] = (
                texture_score(image, *rect),
                inside_outside_score(image, *rect),
                edge_support_score(profile.rows, profile.cols, *rect, profile.norm),
                edge_continuity_score(profile.rows, profile.cols, *rect, profile.norm),
                symmetry_score(*rect, image.width, image.height),
            )
        t_score, io_score, support_score, continuity_score, s_score = metrics["details"]

        confidence = (
            0.18 * e_score
            + 0.18 * a_score
            + 0.10 * c_score
            + 0.08 * ar_score
            + 0.06 * t_score
            + 0.08 * s_score
            + 0.16 * io_score
            + 0.10 * support_score
            + 0.06 * continuity_score
        )
        confidence = confidence * .65 + (sum(boundary) / 4) * .35
        # Even with a ring penalty, .60 - .12 exceeds the weak edge cap.
        if weak:
            confidence = min(confidence, .45)
        elif confidence >= .60:
            if "ring" not in metrics:
                metrics["ring"] = has_uniform_mask_ring(image, *rect)
            if metrics["ring"]:
                confidence -= .12

        return Candidate(
            left=left,
            top=top,
            right=right,
            bottom=bottom,
            angle_degrees=angle_degrees,
            confidence=confidence,
            edge_score=e_score,
            aspect_score=a_score,
            center_score=c_score,
            area_score=ar_score,
            texture_score=t_score,
            symmetry_score=s_score,
            inside_outside_score=io_score,
            edge_support_score=support_score,
            edge_continuity_score=continuity_score,
            stability_score=0.0,
        )

    # Weak edges cannot trigger the .65 early exit or beat a .45 crop.
    # Measure them in preliminary order only when one could be a finalist.
    candidates = []
    complete, credible = True, False
    for i in range(min(len(preliminary), EXPENSIVE_CANDIDATE_LIMIT * 10)):
        if i == EXPENSIVE_CANDIDATE_LIMIT and not expanded and credible:
            complete = False
            break
        candidate = score(i, defer_weak=True)
        if candidate and candidate.confidence >= .65:
            credible = True
        candidates.append(candidate)

    ceiling = .45 - abs(angle_degrees) * .0015
    def upper(i):
        return candidate_selection_score(candidates[i]) if candidates[i] else ceiling

    distinct = []
    lower = []
    for i in sorted(range(len(candidates)), key=upper, reverse=True):
        if candidates[i] is None:
            candidates[i] = score(i, defer_weak=False)
        candidate = candidates[i]
        if candidate_selection_score(candidate) < ceiling:
            lower.append(i)
        elif len(distinct) < 12 and not any(candidate_iou(candidate, other) > .97 for other in distinct):
            distinct.append(candidate)
        if len(distinct) == 12 and distinct[0].confidence >= .45:
            break

    if len(distinct) < 12:
        for i in sorted(lower, key=lambda i: (-candidate_selection_score(candidates[i]), i)):
            if not any(candidate_iou(candidates[i], other) > .97 for other in distinct):
                distinct.append(candidates[i])
            if len(distinct) == 12:
                break
    best = max((c for c in candidates if c), key=lambda c: c.confidence, default=None)
    return AngleResult(best, distinct, len(preliminary), complete)


def frame_boundary_support(image: WorkingImage, left: int, top: int, right: int, bottom: int, angle: float = 0.0) -> List[float]:
    """Measure the transition along each actual side, not unrelated full-image edges."""
    # Most rectangles are measured on an already turned image. Read four
    # parallel strips directly, preserving the sampler's order and polarity.
    sample = rotated_sampler(image, angle) if angle else None
    scores = []
    for vertical, p, start, end, direction in ((True,left,top,bottom,1), (True,right,top,bottom,-1),
                                               (False,top,left,right,1), (False,bottom,left,right,-1)):
        limit = image.width if vertical else image.height
        band = min(4, p, limit - 1 - p)
        trim = max(2, int((end-start) * .06))
        if band < 2:
            scores.append(0.0)
            continue
        step = max(1, (end-start)//64)
        if sample is None:
            stride = image.width if vertical else 1
            across = 1 if vertical else image.width
            def strip(offset):
                origin = (p + direction*offset)*across
                return image.luma[origin+(start+trim)*stride:origin+(end-trim)*stride:stride*step]
        else:
            def strip(offset):
                i = p + direction*offset
                return [sample(i,q) if vertical else sample(q,i) for q in range(start+trim,end-trim,step)]
        values = []
        for a,b,c,d in zip(strip(-band), strip(-band+1), strip(band-1), strip(band)):
            delta = ((a+b)/2 - (c+d)/2) / .04
            values.append(-1.0 if delta < -1 else 1.0 if delta > 1 else delta)
        total = sum(values)
        # Both polarities are valid, but a bright-to-dense transition is more
        # specific to exposed film than the outer dark holder boundary.
        scores.append(abs(total) * (1.0 if total >= 0 else .75) / max(1,len(values)))
    return scores

def has_uniform_mask_ring(image: WorkingImage, left: int, top: int, right: int, bottom: int, angle: float = 0.0) -> bool:
    """A holder can hide all but one flat, bright strip of film base."""
    sample = rotated_sampler(image, angle)
    for vertical, p, start, end, direction, depth in (
        (True,left,top,bottom,1,right-left), (True,right,top,bottom,-1,right-left),
        (False,top,left,right,1,bottom-top), (False,bottom,left,right,-1,bottom-top),
    ):
        near, deep, far = [], [], []
        trim = max(2, (end-start)//8)
        for q in range(start+trim, end-trim, max(1,(end-start)//40)):
            a, b = p+direction*3, p+direction*max(5,depth//10)
            near.append(sample(a,q) if vertical else sample(q,a))
            deep.append(sample(b,q) if vertical else sample(q,b))
            c = p+direction*max(5,depth//5)
            far.append(sample(c,q) if vertical else sample(q,c))
        mean = sum(near)/max(1,len(near))
        variance = sum((v-mean)**2 for v in near)/max(1,len(near))
        delta = mean-sum(deep)/max(1,len(deep))
        dark_mask = mean < .08 and mean-sum(far)/max(1,len(far)) <= -.08
        if variance <= .015**2 and (delta >= .03 or dark_mask):
            return True
    return False


def candidate_selection_score(candidate: Candidate) -> float:
    # Prefer the highest-confidence frame, but avoid introducing tiny straighten
    # angles when the axis-aligned crop is effectively just as good.
    return candidate.confidence - abs(candidate.angle_degrees) * 0.0015


def rotated_sampler(image: WorkingImage, angle: float):
    if not angle:
        width, height, pixels = image.width, image.height, image.luma
        def direct(x, y):
            if x < 0 or x >= width:
                x = 0 if x < 0 else width - 1
            if y < 0 or y >= height:
                y = 0 if y < 0 else height - 1
            return pixels[y * width + x]
        return direct
    co, si = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    cx, cy = (image.width-1)/2, (image.height-1)/2
    def sample(x, y):
        dx, dy = x-cx, y-cy
        sx = min(image.width-1, max(0, round(co*dx+si*dy+cx)))
        sy = min(image.height-1, max(0, round(-si*dx+co*dy+cy)))
        return image.px(sx,sy)
    return sample


def refined_confidence(candidate, image):
    boundary = frame_boundary_support(image,candidate.left,candidate.top,candidate.right,candidate.bottom,candidate.angle_degrees)
    base = (.18*candidate.edge_score + .18*candidate.aspect_score + .10*candidate.center_score
            + .08*candidate.area_score + .06*candidate.texture_score + .08*candidate.symmetry_score
            + .16*candidate.inside_outside_score + .10*candidate.edge_support_score
            + .06*candidate.edge_continuity_score)
    confidence = .65*base + .35*sum(boundary)/4
    return min(confidence,.45) if min(boundary)<.15 else confidence
