"""Generate ``icon.ico`` (and a PNG preview) without any image dependency.

The mark is the same one the favicon uses: a rounded square in the brand blue,
white spokes, white nodes. Everything is drawn analytically in the 64x64 space
of ``favicon.svg`` and supersampled 4x, which is plenty for an app icon and
keeps the build reproducible on a machine with nothing installed.

    python packaging/make_icon.py
"""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent
SIZES = (16, 24, 32, 48, 64, 128, 256)
SS = 4  # supersampling factor per axis

BRAND = (59, 91, 219)  # #3b5bdb, same as the favicon and the accent token
WHITE = (255, 255, 255)

CORNER_RADIUS = 14.0
SPOKE_WIDTH = 3.2
SPOKES = ((16, 22, 32, 32), (32, 32, 48, 22), (16, 22, 16, 42),
          (16, 42, 32, 52), (48, 22, 48, 42), (48, 42, 32, 52))
NODES = ((16, 22, 4.4), (48, 22, 4.4), (32, 32, 4.4),
         (16, 42, 3.4), (48, 42, 3.4), (32, 52, 3.4))


def _inside_round_rect(x: float, y: float, size: float = 64.0) -> bool:
    r = CORNER_RADIUS
    if not (0.0 <= x <= size and 0.0 <= y <= size):
        return False
    cx = min(max(x, r), size - r)
    cy = min(max(y, r), size - r)
    return math.hypot(x - cx, y - cy) <= r


def _segment_distance(px: float, py: float, x1: float, y1: float,
                      x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    length = dx * dx + dy * dy
    if length == 0.0:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / length))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _white_coverage(x: float, y: float) -> float:
    """1.0 where the sample lands on the white part of the mark."""
    half = SPOKE_WIDTH / 2.0
    for x1, y1, x2, y2 in SPOKES:
        if _segment_distance(x, y, x1, y1, x2, y2) <= half:
            return 1.0
    for cx, cy, r in NODES:
        if math.hypot(x - cx, y - cy) <= r:
            return 1.0
    return 0.0


def render(size: int) -> list[list[tuple[int, int, int, int]]]:
    """Return ``size`` rows of RGBA tuples (top row first)."""
    scale = 64.0 / size
    rows = []
    for py in range(size):
        row = []
        for px in range(size):
            rect_hits = 0
            white_hits = 0
            for sy in range(SS):
                for sx in range(SS):
                    x = (px + (sx + 0.5) / SS) * scale
                    y = (py + (sy + 0.5) / SS) * scale
                    if _inside_round_rect(x, y):
                        rect_hits += 1
                        if _white_coverage(x, y):
                            white_hits += 1
            total = SS * SS
            alpha = round(255 * rect_hits / total)
            if alpha == 0:
                row.append((0, 0, 0, 0))
                continue
            blend = white_hits / rect_hits if rect_hits else 0.0
            color = tuple(round(BRAND[i] + (WHITE[i] - BRAND[i]) * blend) for i in range(3))
            row.append((color[0], color[1], color[2], alpha))
        rows.append(row)
    return rows


def png_bytes(rows: list[list[tuple[int, int, int, int]]]) -> bytes:
    height = len(rows)
    width = len(rows[0])
    raw = bytearray()
    for row in rows:
        raw.append(0)  # filter: none
        for r, g, b, a in row:
            raw.extend((r, g, b, a))

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + tag + payload
                + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def ico_bytes(images: dict[int, bytes]) -> bytes:
    """Pack PNG payloads into an ICO container (Vista+ reads PNG entries)."""
    count = len(images)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    entries, blobs = b"", b""
    for size, payload in sorted(images.items()):
        dimension = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dimension, dimension, 0, 0, 1, 32,
                               len(payload), offset + len(blobs))
        blobs += payload
    return header + entries + blobs


def build(out_dir: Path = OUT_DIR) -> dict[str, Path]:
    images = {size: png_bytes(render(size)) for size in SIZES}
    ico = out_dir / "icon.ico"
    ico.write_bytes(ico_bytes(images))
    png = out_dir / "icon.png"
    png.write_bytes(images[256])
    return {"ico": ico, "png": png}


if __name__ == "__main__":
    made = build()
    for kind, path in made.items():
        print("%-4s %s (%d bytes)" % (kind, path, path.stat().st_size))
