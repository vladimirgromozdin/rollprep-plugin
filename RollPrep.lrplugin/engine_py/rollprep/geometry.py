from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Sequence

@dataclass
class WorkingImage:
    width: int
    height: int
    luma: List[float]
    source_path: str

    def px(self, x: int, y: int) -> float:
        return self.luma[y * self.width + x]

@dataclass
class Candidate:
    left: int
    top: int
    right: int
    bottom: int
    angle_degrees: float
    confidence: float
    edge_score: float
    aspect_score: float
    center_score: float
    area_score: float
    texture_score: float
    symmetry_score: float
    inside_outside_score: float = 0.0
    edge_support_score: float = 0.0
    edge_continuity_score: float = 0.0
    stability_score: float = 0.0
    boundary_valid: bool = True

@dataclass
class DetectionEvaluation:
    best: Candidate
    candidate_count: int
    top_candidates: List[Candidate]
    evaluated_angle_count: int

def percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = int(round((len(ordered) - 1) * pct))
    return ordered[max(0, min(len(ordered) - 1, index))]

def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))

def moving_average(values: Sequence[float], radius: int) -> List[float]:
    if radius <= 0 or len(values) <= 2:
        return list(values)

    return [sum(values[max(0, i-radius):min(len(values), i+radius+1)]) /
            (min(len(values), i+radius+1) - max(0, i-radius)) for i in range(len(values))]

def border_luma_median(image: WorkingImage) -> float:
    values: List[float] = []
    width = image.width
    height = image.height
    sample_step = max(1, min(width, height) // 160)

    for x in range(0, width, sample_step):
        values.append(image.px(x, 0))
        values.append(image.px(x, height - 1))
    for y in range(0, height, sample_step):
        values.append(image.px(0, y))
        values.append(image.px(width - 1, y))

    return percentile(values, 0.5)

class RotatedView:
    """Bilinear samples for edge fits, which visit only narrow strips of a scan."""
    def __init__(self, image: WorkingImage, angle: float, fill: float):
        self.width, self.height = image.width, image.height
        cx, cy = (image.width - 1) / 2.0, (image.height - 1) / 2.0
        co, si = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        self._columns = [(co * (x - cx), -si * (x - cx)) for x in range(image.width)]
        self._rows = [(si * (y - cy), co * (y - cy)) for y in range(image.height)]
        self._cx, self._cy = cx, cy
        self._fill = fill
        self._pixels = image.luma

    def px(self, x: int, y: int) -> float:
        if x < 0 or x >= self.width:
            # Match WorkingImage.px's flat indexing at the ends of rows.
            y, x = divmod(y * self.width + x, self.width)
        xx, xy = self._columns[x]
        yx, yy = self._rows[y]
        sx, sy = xx + yx + self._cx, xy + yy + self._cy
        width = self.width
        if not (0 <= sx < width - 1 and 0 <= sy < self.height - 1):
            return self._fill
        x0, y0 = int(sx), int(sy)
        fx, fy = sx - x0, sy - y0
        i = y0 * width + x0
        pixels = self._pixels
        return (((1-fx)*pixels[i] + fx*pixels[i+1]) * (1-fy)
                + ((1-fx)*pixels[i+width] + fx*pixels[i+width+1]) * fy)

    def render(self) -> List[float]:
        # The same interpolation as px, with row terms and bounds hoisted
        # out of the scanline so a dense pass needs no per-pixel dispatch.
        pixels, width = self._pixels, self.width
        cx, cy = self._cx, self._cy
        x_limit, y_limit = width-1, self.height-1
        out = []
        for yx, yy in self._rows:
            for xx, xy in self._columns:
                sx, sy = xx + yx + cx, xy + yy + cy
                if 0 <= sx < x_limit and 0 <= sy < y_limit:
                    x0, y0 = int(sx), int(sy)
                    fx, fy = sx - x0, sy - y0
                    i = y0 * width + x0
                    out.append(((1-fx)*pixels[i] + fx*pixels[i+1]) * (1-fy)
                               + ((1-fx)*pixels[i+width] + fx*pixels[i+width+1]) * fy)
                else:
                    out.append(self._fill)
        return out


def rotated_view(image: WorkingImage, angle_degrees: float, fill_luma: float):
    if abs(angle_degrees) < 1e-9:
        return image
    return RotatedView(image, angle_degrees, fill_luma)


def rotate_working_image(image: WorkingImage, angle_degrees: float, fill_luma: float) -> WorkingImage:
    view = rotated_view(image, angle_degrees, fill_luma)
    if view is image:
        return image
    return WorkingImage(image.width, image.height, view.render(), image.source_path)

def crop_pixel_bounds(crop: Dict[str, float], image: WorkingImage) -> Dict[str, int]:
    return {
        "left": int(round(float(crop["left"]) * image.width)),
        "top": int(round(float(crop["top"]) * image.height)),
        "right": int(round(float(crop["right"]) * image.width)),
        "bottom": int(round(float(crop["bottom"]) * image.height)),
    }

def normalized_crop_from_pixels(bounds: Dict[str, int], image: WorkingImage, angle_degrees: float) -> Dict[str, float]:
    return {
        "left": round(clamp(bounds["left"] / float(image.width), 0.0, 1.0), 6),
        "top": round(clamp(bounds["top"] / float(image.height), 0.0, 1.0), 6),
        "right": round(clamp(bounds["right"] / float(image.width), 0.0, 1.0), 6),
        "bottom": round(clamp(bounds["bottom"] / float(image.height), 0.0, 1.0), 6),
        "angleDegrees": angle_degrees,
    }

def bounds_ratio(bounds: Dict[str, int]) -> float:
    return max(1, bounds["right"] - bounds["left"]) / float(max(1, bounds["bottom"] - bounds["top"]))

def aspect_ratio_error(ratio: float, expected: float) -> float:
    if ratio <= 0 or expected <= 0:
        return 0.0
    return abs(math.log(ratio / expected))

def candidate_iou(a: Candidate, b: Candidate) -> float:
    left = max(a.left, b.left)
    top = max(a.top, b.top)
    right = min(a.right, b.right)
    bottom = min(a.bottom, b.bottom)
    intersection = max(0, right - left) * max(0, bottom - top)
    area_a = max(0, a.right - a.left) * max(0, a.bottom - a.top)
    area_b = max(0, b.right - b.left) * max(0, b.bottom - b.top)
    union = area_a + area_b - intersection
    if union <= 0:
        return 0.0
    return intersection / float(union)

def same_candidate(a: Candidate, b: Candidate) -> bool:
    return (
        a.left == b.left
        and a.top == b.top
        and a.right == b.right
        and a.bottom == b.bottom
        and abs(a.angle_degrees - b.angle_degrees) < 0.0001
    )
