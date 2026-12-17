"""Synthetic Terrarium PNG tiles so elevation tests never touch the network."""
import math
import re
import struct
import zlib

ZOOM = 14


def plane(gx, gy):
    """Elevation (m) of the synthetic terrain at global pixel coordinates (zoom 14)."""
    return 100 + 0.01 * (gx % 1_000_000) + 0.002 * ((gy + 100_000) % 1_000_000)


def expected(lat, lon, zoom=ZOOM):
    n = 2 ** zoom * 256
    px = (lon + 180) / 360 * n - 0.5
    lr = math.radians(lat)
    py = (1 - math.log(math.tan(lr) + 1 / math.cos(lr)) / math.pi) / 2 * n - 0.5
    return plane(px, py)


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if pa <= pb and pa <= pc else (b if pb <= pc else c)


def encode_png(rows, bpp=3):
    """rows: list of bytearrays (unfiltered RGB). Uses filter type y % 5 on row y."""
    out = bytearray()
    prev = bytearray(len(rows[0]))
    for y, raw in enumerate(rows):
        f = y % 5
        enc = bytearray(len(raw))
        for x in range(len(raw)):
            a = raw[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            pred = (0, a, b, (a + b) >> 1, _paeth(a, b, c))[f]
            enc[x] = (raw[x] - pred) & 255
        out.append(f)
        out += enc
        prev = raw
    w, h = len(rows[0]) // bpp, len(rows)

    def chunk(t, body):
        return struct.pack(">I", len(body)) + t + body + struct.pack(">I", zlib.crc32(t + body) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2 if bpp == 3 else 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(out)))
            + chunk(b"IEND", b""))


def terrarium_tile(z, tx, ty, fn=plane):
    rows = []
    for r in range(256):
        row = bytearray()
        for c in range(256):
            v = fn(tx * 256 + c, ty * 256 + r) + 32768
            R = int(v // 256)
            G = int(v - R * 256)
            B = int(round((v - R * 256 - G) * 256))
            if B == 256:
                G, B = G + 1, 0
            row += bytes((R, G, B))
        rows.append(row)
    return encode_png(rows)


class FakeTiles:
    """Stands in for elevation.fetch_url; counts calls."""

    def __init__(self):
        self.calls = 0
        self.memo = {}

    def __call__(self, url, timeout=30):
        z, x, y = map(int, re.search(r"/(\d+)/(\d+)/(\d+)\.png$", url).groups())
        self.calls += 1
        if (z, x, y) not in self.memo:
            self.memo[(z, x, y)] = terrarium_tile(z, x, y)
        return self.memo[(z, x, y)]
