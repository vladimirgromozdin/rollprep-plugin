from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

import html
import os

from .geometry import Candidate, WorkingImage
from .profiles import mask_safety

def normalized_candidate(candidate: Candidate, image: WorkingImage) -> Dict[str, float]:
    return {
        "left": round(candidate.left / float(image.width), 6),
        "top": round(candidate.top / float(image.height), 6),
        "right": round(candidate.right / float(image.width), 6),
        "bottom": round(candidate.bottom / float(image.height), 6),
        "angleDegrees": round(candidate.angle_degrees, 2),
        "confidence": round(candidate.confidence, 4),
    }

def diagnostics_for_candidate(
    candidate: Candidate,
    settings: Dict[str, Any],
    candidate_count: int,
    evaluated_angle_count: int,
    mask_cleanup: Optional[Dict[str, Any]] = None,
    aspect_repair: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    diagnostics = {
        "engineVersion": "py-v0.5.1",
        "format": str(settings.get("format", "35mm")),
        "target": str(settings.get("target", "inside_image")),
        "maskSafety": mask_safety(settings),
        "candidateCount": candidate_count,
        "evaluatedAngleCount": evaluated_angle_count,
        "scores": {
            "edge": round(candidate.edge_score, 4),
            "aspect": round(candidate.aspect_score, 4),
            "area": round(candidate.area_score, 4),
            "center": round(candidate.center_score, 4),
            "symmetry": round(candidate.symmetry_score, 4),
            "texture": round(candidate.texture_score, 4),
            "insideOutsideContrast": round(candidate.inside_outside_score, 4),
            "edgeSupport": round(candidate.edge_support_score, 4),
            "edgeContinuity": round(candidate.edge_continuity_score, 4),
            "stability": round(candidate.stability_score, 4),
        },
    }
    if mask_cleanup is not None:
        diagnostics["maskCleanup"] = mask_cleanup
    if aspect_repair is not None:
        diagnostics["aspectRepair"] = aspect_repair
    return diagnostics

def attach_candidate_diagnostics(
    result: Dict[str, Any],
    candidate: Candidate,
    image: WorkingImage,
    settings: Dict[str, Any],
    candidates: Sequence[Candidate],
    candidate_count: int,
    evaluated_angle_count: int,
    mask_cleanup: Optional[Dict[str, Any]] = None,
    aspect_repair: Optional[Dict[str, Any]] = None,
) -> None:
    result["diagnostics"] = diagnostics_for_candidate(candidate, settings, candidate_count, evaluated_angle_count, mask_cleanup, aspect_repair)
    result["candidates"] = [normalized_candidate(item, image) for item in candidates]

def overlay_turn(angle_degrees: float, image: WorkingImage) -> str:
    """A rectangle is measured on the image turned by `angle_degrees` about
    its centre. Drawn over the unturned image, it is turned back."""
    if angle_degrees == 0.0:
        return ""
    return ' transform="rotate(%.2f %.2f %.2f)"' % (
        -angle_degrees,
        (image.width - 1) / 2.0,
        (image.height - 1) / 2.0,
    )


def write_debug_overlay(
    debug_dir: str,
    photo_id: str,
    image: WorkingImage,
    candidate: Optional[Candidate],
    crop: Optional[Dict[str, float]],
    reason: str,
    candidates: Optional[Sequence[Candidate]] = None,
) -> None:
    os.makedirs(debug_dir, exist_ok=True)
    svg_path = os.path.join(debug_dir, "%s.svg" % safe_filename(photo_id))
    image_href = html.escape("file://" + os.path.abspath(image.source_path), quote=True)

    rect = ""
    if crop:
        x = crop["left"] * image.width
        y = crop["top"] * image.height
        w = (crop["right"] - crop["left"]) * image.width
        h = (crop["bottom"] - crop["top"]) * image.height
        turn = overlay_turn(float(crop.get("angleDegrees") or 0.0), image)
        rect = '<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" fill="none" stroke="#00ff66" stroke-width="4"%s/>' % (x, y, w, h, turn)

    raw_rect = ""
    if candidate:
        raw_rect = '<rect x="%d" y="%d" width="%d" height="%d" fill="none" stroke="#ff3b30" stroke-width="2" stroke-dasharray="8 6"%s/>' % (
            candidate.left,
            candidate.top,
            candidate.right - candidate.left,
            candidate.bottom - candidate.top,
            overlay_turn(candidate.angle_degrees, image),
        )

    candidate_rects = ""
    if candidates:
        rects: List[str] = []
        for index, item in enumerate(candidates):
            if candidate and item == candidate:
                continue
            rects.append(
                '<rect x="%d" y="%d" width="%d" height="%d" fill="none" stroke="#0a84ff" stroke-width="2" opacity="%.2f"%s/>'
                % (
                    item.left,
                    item.top,
                    item.right - item.left,
                    item.bottom - item.top,
                    0.45 if index == 0 else 0.28,
                    overlay_turn(item.angle_degrees, image),
                )
            )
        candidate_rects = "\n  ".join(rects)

    label = html.escape(reason, quote=False)

    with open(svg_path, "w", encoding="utf-8") as handle:
        handle.write(
            """<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">
  <image href="{href}" x="0" y="0" width="{w}" height="{h}" preserveAspectRatio="none"/>
  {candidate_rects}
  {raw_rect}
  {rect}
  <rect x="12" y="12" width="760" height="56" fill="rgba(0,0,0,0.72)"/>
  <text x="24" y="48" font-family="Menlo, monospace" font-size="22" fill="#ffffff">{label}</text>
</svg>
""".format(
                w=image.width,
                h=image.height,
                href=image_href,
                candidate_rects=candidate_rects,
                raw_rect=raw_rect,
                rect=rect,
                label=label,
            )
        )

def safe_filename(value: str) -> str:
    return "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in value)
