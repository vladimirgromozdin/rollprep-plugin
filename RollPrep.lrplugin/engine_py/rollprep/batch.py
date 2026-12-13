from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

import json
import os

from .detection import detect_auto_evaluation, detect_candidate_evaluation
from .diagnostics import attach_candidate_diagnostics, write_debug_overlay
from .io import load_image
from .profiles import format_preset
from .refinement import crop_from_candidate_with_diagnostics

def detect_photo(photo: Dict[str, Any], settings: Dict[str, Any]) -> Dict[str, Any]:
    photo_id = str(photo.get("id", ""))
    path = str(photo.get("path", ""))
    min_confidence = float(settings.get("minConfidence", 0.65))
    debug_dir = settings.get("debugPath")
    save_candidates = bool(settings.get("saveCandidates", False))

    if not path or not os.path.exists(path):
        return {
            "id": photo_id,
            "status": "failed",
            "reason": "Preview image does not exist",
            "reasonCode": "preview_missing",
        }

    image = load_image(path)
    max_rotation_degrees = float(settings.get("maxRotationDegrees", 0.0))
    preset = format_preset(settings)
    if str(settings.get("format", "35mm")) == "auto":
        evaluation = detect_auto_evaluation(image, max_rotation_degrees)
    else:
        evaluation = detect_candidate_evaluation(image, max_rotation_degrees, preset)

    if evaluation is None:
        reason = "No plausible film frame boundary found"
        if debug_dir:
            write_debug_overlay(debug_dir, photo_id, image, None, None, reason)
        return {
            "id": photo_id,
            "status": "skipped",
            "confidence": 0.0,
            "reason": reason,
            "reasonCode": "no_boundary",
        }

    candidate = evaluation.best
    crop, mask_cleanup, aspect_repair = crop_from_candidate_with_diagnostics(candidate, image, settings)
    reason = (
        "confidence %.2f angle %.2f edge %.2f aspect %.2f center %.2f area %.2f texture %.2f symmetry %.2f inside/outside %.2f support %.2f continuity %.2f"
        % (
            candidate.confidence,
            candidate.angle_degrees,
            candidate.edge_score,
            candidate.aspect_score,
            candidate.center_score,
            candidate.area_score,
            candidate.texture_score,
            candidate.symmetry_score,
            candidate.inside_outside_score,
            candidate.edge_support_score,
            candidate.edge_continuity_score,
        )
    )

    if debug_dir:
        write_debug_overlay(debug_dir, photo_id, image, candidate, crop, reason, evaluation.top_candidates)

    if candidate.confidence < min_confidence or not candidate.boundary_valid:
        result = {
            "id": photo_id,
            "status": "skipped",
            "confidence": round(candidate.confidence, 4),
            "reason": ("Unverified or incomplete frame boundary: " if not candidate.boundary_valid else "Low confidence: ") + reason,
            "reasonCode": "boundary_unverified" if not candidate.boundary_valid else "low_confidence",
        }
        if save_candidates:
            attach_candidate_diagnostics(
                result,
                candidate,
                image,
                settings,
                evaluation.top_candidates,
                evaluation.candidate_count,
                evaluation.evaluated_angle_count,
                mask_cleanup,
                aspect_repair,
            )
        return result

    result = {
        "id": photo_id,
        "status": "ok",
        "confidence": round(candidate.confidence, 4),
        "crop": crop,
    }
    if save_candidates:
        attach_candidate_diagnostics(
            result,
            candidate,
            image,
            settings,
            evaluation.top_candidates,
            evaluation.candidate_count,
            evaluation.evaluated_angle_count,
            mask_cleanup,
            aspect_repair,
        )
    return result

def load_manifest(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)

def write_progress(path: Optional[str], completed: int, total: int, caption: str) -> None:
    if not path:
        return

    payload = {
        "completed": int(completed),
        "total": int(max(1, total)),
        "caption": str(caption),
    }
    temp_path = path + ".tmp"
    try:
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, separators=(",", ":"))
        os.replace(temp_path, path)
    except OSError:
        pass

def median(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0

def median_normalized_crop(crops: Sequence[Dict[str, float]]) -> Dict[str, float]:
    return {
        "left": median([crop["left"] for crop in crops]),
        "top": median([crop["top"] for crop in crops]),
        "right": median([crop["right"] for crop in crops]),
        "bottom": median([crop["bottom"] for crop in crops]),
        "angleDegrees": median([crop.get("angleDegrees", 0.0) for crop in crops]),
    }

def crop_distance(a: Dict[str, float], b: Dict[str, float]) -> float:
    return max(
        abs(a["left"] - b["left"]),
        abs(a["top"] - b["top"]),
        abs(a["right"] - b["right"]),
        abs(a["bottom"] - b["bottom"]),
    )

ROLL_TOLERANCE = 0.08
SETUP_CONFIDENCE = 0.85
SETUP_TOLERANCE = 0.02
SETUP_SUPPORT = 3


def _repeated_setups(
    ok_results: Sequence[Dict[str, Any]],
) -> Optional[Tuple[Dict[str, float], Dict[str, float]]]:
    """Split on the widest repeated separation, then verify all four edges."""
    strong = [r["crop"] for r in ok_results if r.get("confidence", 0.0) >= SETUP_CONFIDENCE]
    if len(strong) < 2 * SETUP_SUPPORT:
        return None

    split = None
    widest = ROLL_TOLERANCE
    for edge in ("left", "top", "right", "bottom"):
        values = sorted(c[edge] for c in strong)
        low, high = values[SETUP_SUPPORT - 1], values[-SETUP_SUPPORT]
        if high - low > widest:
            widest = high - low
            split = edge, (low + high) / 2.0
    if split is None or len({r.get("id") for r in ok_results}) != len(ok_results):
        return None

    edge, pivot = split
    groups = ([c for c in strong if c[edge] <= pivot], [c for c in strong if c[edge] > pivot])
    a, b = map(median_normalized_crop, groups)
    if crop_distance(a, b) <= ROLL_TOLERANCE:
        return None
    for group, center in zip(groups, (a, b)):
        count = sum(crop_distance(c, center) <= SETUP_TOLERANCE for c in group)
        if count < SETUP_SUPPORT or count * 2 <= len(group):
            return None
    return a, b


def _same_gate(c: Dict[str, float], center: Dict[str, float]) -> bool:
    w, h = center["right"] - center["left"], center["bottom"] - center["top"]
    return (.62 <= h <= .86 and abs(w - h) <= .012
            and abs(c["right"] - c["left"] - w) <= .007
            and abs(c["bottom"] - c["top"] - h) <= .007
            and abs(c["top"] - center["top"]) <= .012
            and abs(c["bottom"] - center["bottom"]) <= .012
            and crop_distance(c, center) <= w * .15)


def _second_strip(ok: Sequence[Dict[str, Any]], height: float) -> Optional[Dict[str, float]]:
    """Verify a second magnification even if the film advances along the rails."""
    if len({r.get("id") for r in ok}) != len(ok):
        return None
    primary = 0
    other = []
    for r in ok:
        if r.get("confidence", 0.) < SETUP_CONFIDENCE:
            continue
        c = r["crop"]
        distance = abs(c["bottom"] - c["top"] - height)
        if distance <= SETUP_TOLERANCE:
            primary += 1
        elif distance > ROLL_TOLERANCE:
            other.append(c)
    if primary * 2 <= len(ok) or len(other) < SETUP_SUPPORT:
        return None
    center = median_normalized_crop(other)
    center["right"] = center["left"] + median([c["right"] - c["left"] for c in other])
    center["bottom"] = center["top"] + median([c["bottom"] - c["top"] for c in other])
    count = sum(_same_gate(c, center) for c in other)
    return center if count >= SETUP_SUPPORT and count * 2 > len(other) else None


def stabilize_roll(results: List[Dict[str, Any]], settings: Dict[str, Any]) -> List[Dict[str, Any]]:
    if not bool(settings.get("stabilizeRoll", False)):
        return results

    ok_results = [result for result in results if result.get("status") == "ok" and result.get("crop")]
    if len(ok_results) < 5:
        return results

    crops = [result["crop"] for result in ok_results]
    median_crop = median_normalized_crop(crops)
    width = median([c["right"] - c["left"] for c in crops])
    height = median([c["bottom"] - c["top"] for c in crops])

    def size_error(c):
        return max(abs(c["right"] - c["left"] - width), abs(c["bottom"] - c["top"] - height))

    stable_size = len(crops) >= 8 and sum(size_error(c) <= .012 for c in crops) * 4 >= len(crops) * 3
    setups = _repeated_setups(ok_results)
    second = _second_strip(ok_results, height) if not setups and len(crops) > 2 * SETUP_SUPPORT else None

    def same_strip(c):
        return (stable_size and height >= .80 and width < height*.8 and size_error(c) <= .012
                and abs(c["top"]-median_crop["top"]) <= .012
                and abs(c["bottom"]-median_crop["bottom"]) <= .012)

    for result in ok_results:
        crop = result["crop"]
        distance = crop_distance(crop, median_crop)
        # Roll diagnostics ride along only when diagnostics were requested
        # (saveCandidates); matches the Rust engine's response contract.
        diagnostics = result.get("diagnostics")
        if diagnostics is not None:
            diagnostics.setdefault("roll", {})["distanceFromMedian"] = round(distance, 6)
        outlier = distance > ROLL_TOLERANCE
        if setups:
            # Two x positions of the same strip can share the same rails.
            nearest = min(crop_distance(crop, center) for center in setups)
            strong = result.get("confidence", 0.0) >= SETUP_CONFIDENCE
            translated = (strong and nearest <= width/4 and same_strip(crop)
                          and all(same_strip(c) for c in setups))
            outlier = (nearest > SETUP_TOLERANCE and not translated) or (outlier and not strong)
        elif stable_size:
            # A square can move along the film while keeping both rails.
            square_shift = (same_strip(crop) and distance <= width/4
                            and result.get("confidence", 0.) >= .75)
            full_shift = (.62 <= height <= .86 and abs(width-height) <= .012
                          and size_error(crop) <= .007 and abs(crop["top"]-median_crop["top"]) <= .012
                          and abs(crop["bottom"]-median_crop["bottom"]) <= .012
                          and distance <= width*.15 and result.get("confidence", 0.) >= SETUP_CONFIDENCE)
            outlier = (outlier and not square_shift and not full_shift) or size_error(crop) > .035
        if outlier and not (second and result.get("confidence", 0.) >= SETUP_CONFIDENCE
                            and _same_gate(crop, second)):
            result["confidence"] = round(min(float(result.get("confidence", 0.0)), 0.84), 4)
            result["status"] = "skipped"
            result["reason"] = (
                "Roll outlier: crop could not be verified against either setup"
                if setups else "Roll outlier: crop differs from median setup"
            )
            result["reasonCode"] = "roll_outlier"
            result.pop("crop", None)
    return results
