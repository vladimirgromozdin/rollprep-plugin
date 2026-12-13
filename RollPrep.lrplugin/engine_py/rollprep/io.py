from __future__ import annotations

import math
import os
import struct
import subprocess
import tempfile
from typing import Dict, List, Optional, Tuple

from .geometry import WorkingImage, percentile
from .profiles import MAX_WORKING_DIMENSION, QLMANAGE, RENDERED_IMAGE_EXTENSIONS

def sips_dimensions(source_path: str) -> Optional[Tuple[int, int]]:
    proc = subprocess.run(
        ["/usr/bin/sips", "-g", "pixelWidth", "-g", "pixelHeight", source_path],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if proc.returncode != 0:
        return None

    values: Dict[str, int] = {}
    for line in proc.stdout.splitlines():
        if ":" not in line:
            continue
        key, raw_value = line.strip().split(":", 1)
        key = key.strip()
        if key not in ("pixelWidth", "pixelHeight"):
            continue
        try:
            values[key] = int(raw_value.strip())
        except ValueError:
            return None

    width = values.get("pixelWidth")
    height = values.get("pixelHeight")
    if not width or not height:
        return None
    return width, height

def sips_downsample_limit(width: int, height: int) -> Optional[int]:
    step = max(1, int(math.ceil(max(width, height) / float(MAX_WORKING_DIMENSION))))
    if step <= 1:
        return None
    return max(1, width // step, height // step)

def convert_to_bmp(source_path: str) -> str:
    command = ["/usr/bin/sips"]
    dimensions = sips_dimensions(source_path)
    downsample_limit = sips_downsample_limit(*dimensions) if dimensions else None
    if downsample_limit:
        # Downsample large previews on the C side without upscaling small ones.
        command += ["-Z", str(downsample_limit)]

    # The caller can only clean up a path after conversion succeeds.
    fd, bmp_path = tempfile.mkstemp(prefix="rollprep-", suffix=".bmp")
    try:
        os.close(fd)
        command += ["-s", "format", "bmp", source_path, "--out", bmp_path]
        proc = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if proc.returncode != 0:
            raise RuntimeError("sips could not decode image: " + (proc.stderr or proc.stdout).strip())
        return bmp_path
    except BaseException:
        try:
            os.remove(bmp_path)
        except OSError:
            pass
        raise

def convert_quicklook_to_bmp(source_path: str) -> str:
    if not os.path.exists(QLMANAGE):
        raise RuntimeError("Quick Look thumbnail generator is not available")

    with tempfile.TemporaryDirectory() as tmp:
        proc = subprocess.run(
            [QLMANAGE, "-t", "-s", "1800", "-o", tmp, source_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError("Quick Look could not decode image: " + (proc.stderr or proc.stdout).strip())

        thumbnails = sorted(os.path.join(tmp, name) for name in os.listdir(tmp))
        thumbnails = [path for path in thumbnails if os.path.isfile(path)]
        if not thumbnails:
            raise RuntimeError("Quick Look did not write a thumbnail")

        return convert_to_bmp(thumbnails[0])

def read_bmp_luma(path: str, source_path: str) -> WorkingImage:
    with open(path, "rb") as handle:
        data = handle.read()

    if len(data) < 54 or data[:2] != b"BM":
        raise RuntimeError("Unsupported BMP response from decoder")

    pixel_offset = struct.unpack_from("<I", data, 10)[0]
    dib_size = struct.unpack_from("<I", data, 14)[0]
    if dib_size < 40:
        raise RuntimeError("Unsupported BMP DIB header")

    width = struct.unpack_from("<i", data, 18)[0]
    height_raw = struct.unpack_from("<i", data, 22)[0]
    planes = struct.unpack_from("<H", data, 26)[0]
    bits_per_pixel = struct.unpack_from("<H", data, 28)[0]
    compression = struct.unpack_from("<I", data, 30)[0]

    if planes != 1 or compression != 0 or bits_per_pixel not in (24, 32):
        raise RuntimeError(
            "Unsupported BMP format: bpp=%s compression=%s" % (bits_per_pixel, compression)
        )

    height = abs(height_raw)
    top_down = height_raw < 0
    source_width = abs(width)
    source_height = height

    step = max(1, int(math.ceil(max(source_width, source_height) / float(MAX_WORKING_DIMENSION))))
    work_width = max(1, source_width // step)
    work_height = max(1, source_height // step)
    bytes_per_pixel = bits_per_pixel // 8
    row_stride = ((source_width * bits_per_pixel + 31) // 32) * 4

    if not source_width or not source_height or pixel_offset + row_stride * source_height > len(data):
        raise RuntimeError("Empty or truncated BMP pixel data")

    # sips normally hands us an image at the working size. Unpack each
    # scanline once, excluding its alignment bytes and any alpha channel.
    if step == 1:
        unpack = struct.Struct("BBB" if bits_per_pixel == 24 else "BBBx").iter_unpack
        pixels = memoryview(data)
        luma = []
        rows = range(source_height) if top_down else reversed(range(source_height))
        for row in rows:
            start = pixel_offset + row * row_stride
            scanline = pixels[start:start + source_width * bytes_per_pixel]
            luma.extend((0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0 for b, g, r in unpack(scanline))
        return WorkingImage(work_width, work_height, luma, source_path)

    luma: List[float] = [0.0] * (work_width * work_height)

    for wy in range(work_height):
        sy = min(source_height - 1, wy * step)

        for wx in range(work_width):
            sx = min(source_width - 1, wx * step)
            total = 0.0
            count = 0
            for by in range(sy, min(source_height, sy + step)):
                bmp_by = by if top_down else (source_height - 1 - by)
                block_row_start = pixel_offset + bmp_by * row_stride
                for bx in range(sx, min(source_width, sx + step)):
                    offset = block_row_start + bx * bytes_per_pixel
                    b = data[offset]
                    g = data[offset + 1]
                    r = data[offset + 2]
                    total += (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
                    count += 1
            luma[wy * work_width + wx] = total / max(1, count)

    return WorkingImage(work_width, work_height, luma, source_path)

def image_has_visible_detail(image: WorkingImage) -> bool:
    if not image.luma:
        return False
    if max(image.luma) - min(image.luma) >= 0.03:
        return True
    return percentile(image.luma, 0.98) - percentile(image.luma, 0.02) >= 0.02

def should_try_quicklook_fallback(source_path: str, image: WorkingImage) -> bool:
    ext = os.path.splitext(source_path.lower())[1]
    return ext not in RENDERED_IMAGE_EXTENSIONS and not image_has_visible_detail(image)

def load_image(path: str) -> WorkingImage:
    ext = os.path.splitext(path.lower())[1]
    bmp_path = path if ext == ".bmp" else convert_to_bmp(path)

    try:
        image = read_bmp_luma(bmp_path, path)
        if should_try_quicklook_fallback(path, image):
            fallback_bmp = convert_quicklook_to_bmp(path)
            try:
                fallback_image = read_bmp_luma(fallback_bmp, path)
            finally:
                try:
                    os.remove(fallback_bmp)
                except OSError:
                    pass
            if image_has_visible_detail(fallback_image):
                return fallback_image
        return image
    finally:
        if bmp_path != path:
            try:
                os.remove(bmp_path)
            except OSError:
                pass
