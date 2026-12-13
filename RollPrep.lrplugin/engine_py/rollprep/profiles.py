from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

MAX_WORKING_DIMENSION = 1200

QLMANAGE = "/usr/bin/qlmanage"

RENDERED_IMAGE_EXTENSIONS = {".bmp", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".heic", ".heif"}

FORMAT_PRESETS = {
    "auto": {"ratios": (1.5, 2.0 / 3.0, 1.0, 4.0 / 3.0, 3.0 / 4.0, 70.0 / 56.0, 56.0 / 70.0, 76.0 / 56.0, 56.0 / 76.0), "area": 0.50},
    "35mm": {"ratios": (1.5, 2.0 / 3.0), "area": 0.43},
    "half_frame": {"ratios": (0.75, 4.0 / 3.0, 0.60), "area": 0.40},
    "6x4.5": {"ratios": (4.0 / 3.0, 3.0 / 4.0), "area": 0.52},
    "6x6": {"ratios": (1.0,), "area": 0.40},
    "6x7": {"ratios": (70.0 / 56.0, 56.0 / 70.0), "area": 0.55},
    "6x8": {"ratios": (76.0 / 56.0, 56.0 / 76.0), "area": 0.55},
    "6x9": {"ratios": (1.5, 2.0 / 3.0), "area": 0.55},
    # Panoramic gates. Kept out of Auto so the Auto ratio prior stays unchanged.
    "65x24": {"ratios": (65.0 / 24.0, 24.0 / 65.0), "area": 0.40},
    "6x12": {"ratios": (112.0 / 56.0, 56.0 / 112.0), "area": 0.45},
    "6x17": {"ratios": (168.0 / 56.0, 56.0 / 168.0), "area": 0.40},
}

TARGET_INSET_PERCENT = {
    "inside_image": 1.0,
    "thin_border": -0.75,
    "rebate": -4.0,
    "sprockets": -8.0,
}

MASK_SAFETY_PRESETS = {
    "minimal": {"baseInsetPercent": 1.0, "maxExtraPercent": 0.0, "bandPercent": 2.5, "stepPercent": 1.25},
    "nlp_safe": {"baseInsetPercent": 2.0, "maxExtraPercent": 8.0, "bandPercent": 2.5, "stepPercent": 1.25},
    "aggressive": {"baseInsetPercent": 3.0, "maxExtraPercent": 12.0, "bandPercent": 3.0, "stepPercent": 1.5},
}

ASPECT_REPAIR_TOLERANCE = 0.035

ASPECT_REPAIR_MAX_PERCENT = {"minimal": 6.0, "nlp_safe": 8.0, "aggressive": 12.0}

MAX_DIAGNOSTIC_CANDIDATES = 5

EXPENSIVE_CANDIDATE_LIMIT = 100

def format_preset(settings: Dict[str, Any]) -> Dict[str, Any]:
    format_name = str(settings.get("format", "35mm"))
    return FORMAT_PRESETS.get(format_name, FORMAT_PRESETS["auto"])

def target_inset_percent(settings: Dict[str, Any]) -> float:
    target = str(settings.get("target", "inside_image"))
    if target == "inside_image" and "insetPercent" in settings:
        return float(settings.get("insetPercent", 1.0))
    if target == "inside_image":
        return MASK_SAFETY_PRESETS[mask_safety(settings)]["baseInsetPercent"]
    return TARGET_INSET_PERCENT.get(target, TARGET_INSET_PERCENT["inside_image"])

def mask_safety(settings: Any) -> str:
    if not isinstance(settings, dict):
        return "minimal"
    value = str(settings.get("maskSafety", "minimal"))
    if value not in MASK_SAFETY_PRESETS:
        return "minimal"
    return value

def aspect_lock(settings: Any) -> bool:
    if not isinstance(settings, dict):
        return True
    return bool(settings.get("aspectLock", True))

def aspect_repair_max_percent(settings: Any) -> float:
    return float(ASPECT_REPAIR_MAX_PERCENT[mask_safety(settings)])
