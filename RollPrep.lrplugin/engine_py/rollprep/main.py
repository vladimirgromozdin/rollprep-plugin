from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

import json
import sys

from .batch import detect_photo, load_manifest, stabilize_roll, write_progress

def main(argv: Sequence[str]) -> int:
    if len(argv) != 2:
        print("usage: rollprep-engine <manifest.json>", file=sys.stderr)
        return 2

    manifest = load_manifest(argv[1])
    settings = manifest.get("settings") or {}
    photos = manifest.get("photos") or []
    progress_path = settings.get("progressPath")
    results: List[Dict[str, Any]] = []

    write_progress(progress_path, 0, len(photos), "Starting detection")

    for index, photo in enumerate(photos, start=1):
        try:
            results.append(detect_photo(photo, settings))
        except Exception as exc:  # Keep batch processing moving.
            results.append(
                {
                    "id": str(photo.get("id", "")),
                    "status": "failed",
                    "reason": str(exc),
                    "reasonCode": "engine_error",
                }
            )
        write_progress(
            progress_path,
            index,
            len(photos),
            "Detecting film frame %d of %d" % (index, len(photos)),
        )

    if bool(settings.get("stabilizeRoll", False)):
        write_progress(progress_path, len(photos), len(photos), "Stabilizing similar scans")
    results = stabilize_roll(results, settings)
    write_progress(progress_path, len(photos), len(photos), "Detection complete")
    print(json.dumps({"version": 1, "results": results}, separators=(",", ":")))
    return 0

if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
