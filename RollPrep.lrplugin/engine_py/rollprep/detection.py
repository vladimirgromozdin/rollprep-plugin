from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

import math
from statistics import median

from .geometry import Candidate, DetectionEvaluation, WorkingImage, border_luma_median, candidate_iou, clamp, rotate_working_image, same_candidate
from .profiles import ASPECT_REPAIR_TOLERANCE, FORMAT_PRESETS, MAX_DIAGNOSTIC_CANDIDATES
from .boundaries import refine_frame
from .squares import damaged_end, strip_square
from .close import check_strip_sides, close_negative
from .scoring import AngleProfile, AngleResult, aspect_score, evaluated_candidates, candidate_selection_score, cheap_variant_candidates, frame_boundary_support, rotated_sampler

def preprocessing_variants(image: WorkingImage):
    ordered = sorted(image.luma)
    last = len(ordered) - 1
    low, high, threshold = (ordered[round(last * pct)] for pct in (.05, .95, .55))
    del ordered
    span = max(.001, high - low)
    yield WorkingImage(image.width, image.height,
                       [max(0., min(1., (value - low) / span)) for value in image.luma], image.source_path)

    width, pixels = image.width, image.luma
    gradient = []
    for y in range(image.height):
        row = pixels[y*width:(y+1)*width]
        below = pixels[(y+1)*width:(y+2)*width] if y+1 < image.height else row
        for current, right, bottom in zip(row, row[1:] + row[-1:], below):
            delta = abs(right-current) + abs(bottom-current)
            gradient.append(1.0 if delta >= .35 else delta / .35)
    yield WorkingImage(width, image.height, gradient, image.source_path)
    del gradient
    yield WorkingImage(width, image.height, [1.0 if value >= threshold else 0.0 for value in pixels], image.source_path)


def preprocessing_stability_score(best: Candidate, profiles: Sequence[AngleProfile], preset: Dict[str, Any]) -> float:
    support = 0.0
    total = 0
    for profile in profiles:
        candidates = cheap_variant_candidates(profile, best.angle_degrees, preset)
        if not candidates:
            continue
        total += 1
        matching = [candidate for candidate in candidates if candidate_iou(best, candidate) >= 0.86]
        if matching:
            support += clamp(max(candidate.confidence for candidate in matching) / 0.65, 0.0, 1.0)
    if total == 0:
        return 0.0
    return clamp(support / float(total), 0.0, 1.0)

def profiles_confirm_gate(frame, profiles, preset, image):
    """Confirm a fitted inner frame when the outer border dominates the shortlist."""
    if not frame.boundary_valid or len(profiles) < 3:
        return False
    ratio = (frame.right - frame.left) / (frame.bottom - frame.top)
    if not any(abs(ratio / r - 1.) <= ASPECT_REPAIR_TOLERANCE for r in preset["ratios"]):
        return False
    # Raw, contrast and gradient profiles must each corroborate every side.
    for view in profiles[:3]:
        minimum = max(2. * view.norm, .015)
        for edges, pos in ((view.cols, frame.left), (view.cols, frame.right),
                           (view.rows, frame.top), (view.rows, frame.bottom)):
            if max(edges[max(0, pos-3):pos+4], default=0.) < minimum:
                return False
    support = frame_boundary_support(image, frame.left, frame.top, frame.right, frame.bottom, frame.angle_degrees)
    return all(side > .75 for side in support)


def apply_preprocessing_stability_score(best: Candidate, profiles: Sequence[AngleProfile], preset: Dict[str, Any], image: WorkingImage) -> Candidate:
    best.stability_score = preprocessing_stability_score(best, profiles, preset)
    best.confidence = clamp(best.confidence * 0.88 + 0.12 * best.stability_score, 0.0, 1.0)
    if best.stability_score == 0.0 and not profiles_confirm_gate(best, profiles, preset, image):
        best.boundary_valid = False
        best.confidence = min(best.confidence, .59)
    return best

def search_angles(max_rotation_degrees: float) -> List[float]:
    limit = clamp(abs(max_rotation_degrees), 0.0, 12.0)
    if limit < 0.125:
        return [0.0]

    coarse: List[float] = [0.0]
    whole_degrees = int(math.floor(limit))
    for degree in range(1, whole_degrees + 1):
        coarse.append(float(-degree))
        coarse.append(float(degree))
    if limit > whole_degrees:
        coarse.append(-limit)
        coarse.append(limit)

    return coarse

def top_candidates_with_winner(best: Candidate, candidates: Sequence[Candidate]) -> List[Candidate]:
    ordered = [best]
    for candidate in sorted(candidates, key=candidate_selection_score, reverse=True):
        if any(same_candidate(candidate, existing) for existing in ordered):
            continue
        ordered.append(candidate)
        if len(ordered) >= MAX_DIAGNOSTIC_CANDIDATES:
            break
    return ordered

# Film-format families tried by Auto. Each run keeps its own aspect and area
# prior, so a holder or mount rectangle cannot borrow a looser ratio from an
# unrelated format; the best verified frame across families wins.
AUTO_FAMILIES = ("35mm", "6x6", "6x4.5", "6x7", "6x8")

def detect_auto_evaluation(image: WorkingImage, max_rotation_degrees: float) -> Optional[DetectionEvaluation]:
    square = strip_square(image, max_rotation_degrees)
    if square and square.best.boundary_valid:
        return square
    gate = close_negative(image, max_rotation_degrees)
    if gate or square:
        return gate or square
    if abs(max_rotation_degrees) >= 5:
        level = _auto_search(image, 2.)
        if level and _verified_level_gate(image, level.best) and not _holder_mismatch(image, level.best):
            check_strip_sides(image, level.best)
            return level
    result = _auto_search(image, max_rotation_degrees)
    if result and (damaged_end(image, result.best) or _holder_mismatch(image, result.best)):
        result.best.boundary_valid = False
    if result:
        check_strip_sides(image, result.best)
    return result


def _holder_mismatch(image, frame):
    """Reject an oversized vertical span between black holder rails."""
    w, h = frame.right-frame.left, frame.bottom-frame.top
    if w*100 < image.width*80 or h*100 < image.height*84 or h < 40:
        return False
    base = median(image.px(x, image.height*i//40) for i in range(4, 36) for x in (1, image.width-2))
    if base < .40:
        return False
    sample = rotated_sampler(image, frame.angle_degrees)
    for inside, outside in ((frame.top+3, max(0, frame.top-4)), (frame.bottom-4, frame.bottom+3)):
        if sum(abs(sample(x, inside)-base) < .04 and sample(x, outside) < base-.09
               for x in (image.width*i//40 for i in range(4, 36))) >= 20:
            return True
    return False


def _verified_level_gate(image: WorkingImage, frame: Candidate) -> bool:
    w, h = frame.right - frame.left, frame.bottom - frame.top
    return (frame.boundary_valid and frame.confidence >= .85 and abs(frame.angle_degrees) <= 1.
            and w * 4 >= image.width * 3 and h * 4 >= image.height * 3
            and abs(w / h / 1.5 - 1.) <= .025
            and min(frame_boundary_support(image, frame.left, frame.top, frame.right,
                                           frame.bottom, frame.angle_degrees)) >= .45)


def _auto_search(image: WorkingImage, max_rotation_degrees: float) -> Optional[DetectionEvaluation]:
    presets = [FORMAT_PRESETS[family] for family in AUTO_FAMILIES]
    evaluations = detect_presets(image, max_rotation_degrees, presets)
    found = []
    for family, evaluation in zip(AUTO_FAMILIES, evaluations):
        if evaluation is None:
            continue
        best = evaluation.best
        if best.boundary_valid:
            # Judge competing families by the refined frame's aspect, not the
            # seed rectangle's (confidence carries 0.88 * 0.65 * 0.18 * aspect).
            aspect = aspect_score(best.right - best.left, best.bottom - best.top, FORMAT_PRESETS[family])
            best.confidence = clamp(best.confidence + 0.88 * 0.65 * 0.18 * (aspect - best.aspect_score), 0.0, 1.0)
            best.aspect_score = aspect
            if evaluation.top_candidates and same_candidate(evaluation.top_candidates[0], best):
                evaluation.top_candidates[0] = best
        found.append(evaluation)
    if not found:
        return None
    return max(found, key=lambda e: (e.best.boundary_valid, candidate_selection_score(e.best)))

def detect_candidate_evaluation(image: WorkingImage, max_rotation_degrees: float, preset: Dict[str, Any], expanded: bool = False) -> Optional[DetectionEvaluation]:
    if preset == FORMAT_PRESETS["35mm"]:
        gate = close_negative(image, max_rotation_degrees)
        if gate:
            return gate
    if preset == FORMAT_PRESETS["6x6"]:
        square = strip_square(image, max_rotation_degrees)
        if square:
            return square
    result = detect_presets(image, max_rotation_degrees, [preset], expanded)[0]
    if preset == FORMAT_PRESETS["35mm"] and result:
        if _holder_mismatch(image, result.best):
            result.best.boundary_valid = False
        check_strip_sides(image, result.best)
    if preset == FORMAT_PRESETS["6x6"] and result and damaged_end(image, result.best):
        result.best.boundary_valid = False
    return result


def detect_presets(image: WorkingImage, max_rotation_degrees: float, presets: Sequence[dict],
                   expanded: bool = False) -> List[Optional[DetectionEvaluation]]:
    """Share image measurements, keeping each format's ranking and search independent."""
    if not image.luma or image.luma.count(image.luma[0]) == len(image.luma):
        return [None] * len(presets)
    fill_luma = border_luma_median(image)
    limit = clamp(abs(max_rotation_degrees), 0.0, 12.0)
    cache: Dict[Tuple[int, float], AngleResult] = {}
    originals = {}
    profiles = {}
    fits = {}
    results = [None] * len(presets)
    pending = list(range(len(presets)))

    def sweep(plans):
        jobs = {}
        for i, angles in plans.items():
            for angle in angles:
                known = cache.get((i, angle))
                if known is None or (expanded and not known.complete):
                    jobs.setdefault(angle, []).append(i)
        for angle, indices in jobs.items():
            # Keep profiles and finalists, never the full rotated pixels.
            rotated = rotate_working_image(image, angle, fill_luma)
            if angle not in originals:
                originals[angle] = AngleProfile(rotated)
            measurements = {}
            for i in indices:
                cache[i, angle] = evaluated_candidates(
                    rotated, originals[angle], angle, presets[i], expanded, measurements)
            del rotated

    while pending:
        plans = {i: search_angles(limit) for i in pending}
        sweep(plans)
        if limit >= .25:
            for i, angles in plans.items():
                # First successful angle at each four-decimal search key
                # wins, including near-integer fractional limits.
                coarse = {}
                for angle in angles:
                    if cache[i, angle].best:
                        coarse.setdefault(round(angle, 4), cache[i, angle].best)
                if not coarse:
                    continue
                angles[:] = [c.angle_degrees for c in coarse.values()]
                angle = max(coarse.values(), key=candidate_selection_score).angle_degrees
                start = max(-limit, angle - 1.)
                end = min(limit, angle + 1.)
                for step in range(round((end-start)/.25) + 1):
                    a = start + step * .25
                    if round(a, 4) not in coarse:
                        angles.append(a)
            sweep(plans)

        for i, angles in plans.items():
            valid = [cache[i, angle] for angle in angles if cache[i, angle].best]
            if valid:
                results[i] = _refine_candidates(image, max_rotation_degrees, valid, expanded, fits)

        # The four stability variants depend on the winning angle, not the
        # film format. Keep only their short edge profiles between passes.
        active = [i for i in pending if results[i] is not None]
        angles = {i: results[i].best.angle_degrees for i in active}
        for i, angle in angles.items():
            if abs(angle) < .125:
                angles[i] = 0.
        needed = set(angles.values()) - profiles.keys()
        if needed:
            for angle in needed:
                if angle not in originals:
                    originals[angle] = AngleProfile(rotate_working_image(image, angle, fill_luma))
                profiles[angle] = [originals[angle]]
            for variant in preprocessing_variants(image):
                fill = border_luma_median(variant)
                for angle in needed:
                    profiles[angle].append(AngleProfile(rotate_working_image(variant, angle, fill)))
        for i in active:
            apply_preprocessing_stability_score(results[i].best, profiles[angles[i]], presets[i], image)
        if expanded:
            break
        pending = [i for i in active if not results[i].best.boundary_valid or results[i].best.confidence < .65]
        expanded = True
    return results


def _refine_candidates(image, max_rotation_degrees, angle_results, expanded, fits):
    diagnostic_candidates = [c for result in angle_results for c in result.distinct]
    # Validate several distinct rectangles: the strongest scene edge may not be film.
    distinct = []
    for candidate in sorted(diagnostic_candidates, key=candidate_selection_score, reverse=True):
        if any(candidate_iou(candidate, other) > .97 and abs(candidate.angle_degrees-other.angle_degrees) < .5 for other in distinct):
            continue
        distinct.append(candidate)
        if len(distinct) == (64 if expanded else 24):
            break
    refined = [refine_frame(candidate, image, max_rotation_degrees, cache=fits) for candidate in distinct]
    best = max(refined, key=candidate_selection_score)
    return DetectionEvaluation(
        best=best,
        candidate_count=sum(result.count for result in angle_results),
        top_candidates=top_candidates_with_winner(best, diagnostic_candidates),
        evaluated_angle_count=len(angle_results),
    )
