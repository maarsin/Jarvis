"""Vygeneruje ikonu jarvis.ico (svítící reaktor) – bez dalších knihoven."""
import struct
import sys
import zlib
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent.parent / "jarvis.ico"


def render(size: int) -> np.ndarray:
    s = size * 4  # supersampling pro hladké hrany
    y, x = np.mgrid[0:s, 0:s] / s * 2 - 1
    r = np.hypot(x, y)
    ang = np.arctan2(y, x)
    img = np.zeros((s, s, 4))
    cyan = np.array([0.35, 0.9, 1.0])

    def add(mask, color, alpha):
        a = np.clip(alpha, 0, 1) * mask
        img[..., :3] = img[..., :3] * (1 - a[..., None]) + color * a[..., None]
        img[..., 3] = np.maximum(img[..., 3], a)

    add(r < 0.98, np.array([0.05, 0.08, 0.12]), 1.0)                       # tmavý disk
    add((r > 0.86) & (r < 0.94), np.array([0.55, 0.6, 0.65]), 1.0)          # kovový okraj
    seg = (np.cos(ang * 10) > -0.2)
    add((r > 0.55) & (r < 0.78) & seg, cyan * 0.85, 1.0)                    # 10 cívek
    add((r > 0.30) & (r < 0.40), cyan, 1.0)                                 # vnitřní kruh
    add(r < 0.98, cyan, np.exp(-((r - 0.0) / 0.28) ** 2) * 0.95)            # záře
    add(r < 0.16, np.array([0.9, 1.0, 1.0]), 1.0)                           # jádro

    img = img.reshape(size, 4, size, 4, 4).mean(axis=(1, 3))
    return (np.clip(img, 0, 1) * 255).astype(np.uint8)


def png(rgba: np.ndarray) -> bytes:
    h, w, _ = rgba.shape
    raw = b"".join(b"\x00" + rgba[i].tobytes() for i in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def main():
    sizes = [16, 32, 48, 256]
    pngs = [png(render(s)) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries, data = b"", b""
    for s, p in zip(sizes, pngs):
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(p), offset + len(data))
        data += p
    OUT.write_bytes(header + entries + data)
    (OUT.with_suffix(".png")).write_bytes(pngs[-1])
    print("Ikona:", OUT)


if __name__ == "__main__":
    sys.exit(main())
