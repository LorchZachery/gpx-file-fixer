"""Build small, valid Garmin FIT files for the tests (standard library only).

The sample file exercises: a 14-byte header with header CRC, little- and
big-endian definitions, a definition with developer fields (skipped by the
reader), compressed-timestamp headers including a 5-bit rollover, a record
with an invalid (missing) position, a course point, and the file CRC.
"""
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "skills", "gpx-file-fixer", "scripts"))

from gpxkit import fit_crc  # noqa: E402

T0 = 1000000023  # FIT seconds; (T0 + 5) & 31 == 28 so the next compressed timestamp rolls over
SEMI = 2 ** 31 / 180.0
# (lat, lon, altitude m, FIT time)
SAMPLE_POINTS = [(46.0, -121.5, 1000.0, T0), (46.0005, -121.5, 1001.0, T0 + 1), (46.001, -121.5, 1002.4, T0 + 2),
                 (46.0015, -121.5, 1003.0, T0 + 4), (46.002, -121.5, 1004.0, T0 + 5), (46.0025, -121.5, 1005.0, T0 + 30)]


def semi(v):
    return int(round(v * SEMI))


def alt(m):
    return int(round((m + 500) * 5))


def definition(local, gnum, fields, big=False, dev=None):
    hdr = 0x40 | local | (0x20 if dev else 0)
    e = ">" if big else "<"
    out = bytes([hdr, 0, 1 if big else 0]) + struct.pack(e + "H", gnum) + bytes([len(fields)])
    for num, size, btype in fields:
        out += bytes([num, size, btype])
    if dev:
        out += bytes([len(dev)]) + b"".join(bytes([n, s, i]) for n, s, i in dev)
    return out


def build_sample():
    p = SAMPLE_POINTS
    body = b""
    # file_id: type=activity(4), time_created
    body += definition(0, 0, [(0, 1, 0x00), (4, 4, 0x86)])
    body += bytes([0]) + struct.pack("<BI", 4, T0)
    # records with developer data (2 bytes each, skipped by the reader)
    body += definition(1, 20, [(253, 4, 0x86), (0, 4, 0x85), (1, 4, 0x85), (78, 4, 0x86), (3, 1, 0x02)],
                       dev=[(0, 2, 0)])
    for k, hr in ((0, 120), (1, 121), (2, 122)):
        lat, lon, a, t = p[k]
        body += bytes([1]) + struct.pack("<IiiIB", t, semi(lat), semi(lon), alt(a), hr) + b"\x34\x12"
    # a record with no GPS fix (invalid position values)
    body += bytes([1]) + struct.pack("<IiiIB", T0 + 3, 0x7FFFFFFF, 0x7FFFFFFF, 0xFFFFFFFF, 123) + b"\0\0"
    # big-endian record with the 16-bit altitude field
    body += definition(2, 20, [(253, 4, 0x86), (0, 4, 0x85), (1, 4, 0x85), (2, 2, 0x84)], big=True)
    lat, lon, a, t = p[3]
    body += bytes([2]) + struct.pack(">IiiH", t, semi(lat), semi(lon), alt(a))
    # records with compressed timestamp headers (no timestamp field)
    body += definition(3, 20, [(0, 4, 0x85), (1, 4, 0x85), (2, 2, 0x84)])
    for k in (4, 5):
        lat, lon, a, t = p[k]
        body += bytes([0x80 | (3 << 5) | (t & 0x1F)]) + struct.pack("<iiH", semi(lat), semi(lon), alt(a))
    # course point: summit
    body += definition(0, 32, [(1, 4, 0x86), (2, 4, 0x85), (3, 4, 0x85), (5, 1, 0x00), (6, 8, 0x07)])
    body += bytes([0]) + struct.pack("<Iiib", T0 + 5, semi(46.002), semi(-121.5), 1) + b"Top\0\0\0\0\0"
    return wrap(body)


def wrap(body):
    header = struct.pack("<BBHI4s", 14, 0x20, 2132, len(body), b".FIT")
    header += struct.pack("<H", fit_crc(header))
    data = header + body
    return data + struct.pack("<H", fit_crc(data))


def build_track(points):
    """A minimal FIT activity from (lat, lon, ele, fit_time) tuples."""
    body = definition(0, 20, [(253, 4, 0x86), (0, 4, 0x85), (1, 4, 0x85), (78, 4, 0x86)])
    for lat, lon, a, t in points:
        body += bytes([0]) + struct.pack("<IiiI", t, semi(lat), semi(lon), alt(a))
    return wrap(body)


if __name__ == "__main__":
    out = os.path.join(HERE, "fixtures", "sample.fit")
    with open(out, "wb") as f:
        f.write(build_sample())
    print("wrote", out)
