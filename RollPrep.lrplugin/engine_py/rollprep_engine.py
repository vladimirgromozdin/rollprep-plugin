#!/usr/bin/env python3
"""Executable wrapper for the modular RollPrep Python engine."""

from __future__ import annotations

import sys
from pathlib import Path

_ENGINE_DIR = Path(__file__).resolve().parent
if str(_ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(_ENGINE_DIR))

from rollprep import io as _io
from rollprep import profiles as _profiles
from rollprep.geometry import Candidate, DetectionEvaluation, WorkingImage
from rollprep.main import main
from rollprep.refinement import (
    crop_from_candidate,
    crop_from_candidate_with_diagnostics,
    mask_cleanup_diagnostics,
    repair_crop_aspect,
)

MAX_WORKING_DIMENSION = 1200


def _sync_public_settings() -> None:
    _profiles.MAX_WORKING_DIMENSION = MAX_WORKING_DIMENSION
    _io.MAX_WORKING_DIMENSION = MAX_WORKING_DIMENSION


def convert_to_bmp(source_path: str) -> str:
    _sync_public_settings()
    return _io.convert_to_bmp(source_path)


def read_bmp_luma(path: str, source_path: str) -> WorkingImage:
    _sync_public_settings()
    return _io.read_bmp_luma(path, source_path)


def image_has_visible_detail(image: WorkingImage) -> bool:
    return _io.image_has_visible_detail(image)


def should_try_quicklook_fallback(source_path: str, image: WorkingImage) -> bool:
    return _io.should_try_quicklook_fallback(source_path, image)

__all__ = [
    "Candidate",
    "DetectionEvaluation",
    "MAX_WORKING_DIMENSION",
    "WorkingImage",
    "convert_to_bmp",
    "crop_from_candidate",
    "crop_from_candidate_with_diagnostics",
    "image_has_visible_detail",
    "main",
    "mask_cleanup_diagnostics",
    "read_bmp_luma",
    "repair_crop_aspect",
    "should_try_quicklook_fallback",
]


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
