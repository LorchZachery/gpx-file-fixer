#!/usr/bin/env python3
"""Add, replace or strip elevation in a GPX track from terrain data.

Samples AWS Terrain Tiles (Terrarium PNG, open data on elevation-tiles-prod
S3, built from SRTM, USGS 3DEP/NED, ETOPO1 and other public sources) with
bilinear interpolation at zoom 14 by default (about 10 m pixels at the equator,
7 m at 45 degrees). Tiles are cached in a temp folder. Needs network access to
elevation-tiles-prod.s3.amazonaws.com; offline it exits with code 2 and writes
nothing.

  --mode replace  overwrite every elevation (default; fixes noisy GPS/barometer data)
  --mode add      fill only points that have no elevation
  --mode strip    remove all elevation (no network needed)

Examples:
  python3 scripts/elevation.py route.gpx
  python3 scripts/elevation.py track.gpx --mode add -o track-ele.gpx
  python3 scripts/elevation.py track.gpx --mode strip
"""
import math
import os
import socket
import struct
import sys
import tempfile
import urllib.error
import urllib.request
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gpxkit as gk  # noqa: E402

TILE_URL = "https://elevation-tiles-prod.s3.amazonaws.com/terrarium/{z}/{x}/{y}.png"
MAX_LAT = 85.05112878  # Web Mercator limit


class OfflineError(Exception):
    pass


def fetch_url(url, timeout=30):
    """Download a URL (tests replace this function)."""
    req = urllib.request.Request(url, headers={"User-Agent": "gpx-file-fixer/" + gk.VERSION})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def png_rows(data):
    """Decode an 8-bit RGB/RGBA non-interlaced PNG into (rows, bytes per pixel)."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos, idat, w, h, bpp = 8, [], None, None, None
    while pos < len(data):
        ln, typ = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + ln]
        if typ == b"IHDR":
            w, h, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", body)
            if depth != 8 or ctype not in (2, 6) or interlace:
                raise ValueError(f"unsupported PNG (depth {depth}, color type {ctype}, interlace {interlace})")
            bpp = 3 if ctype == 2 else 4
        elif typ == b"IDAT":
            idat.append(body)
        elif typ == b"IEND":
            break
        pos += 12 + ln
    raw = zlib.decompress(b"".join(idat))
    stride = w * bpp
    rows, prev = [], bytearray(stride)
    i = 0
    for _ in range(h):
        f = raw[i]
        line = bytearray(raw[i + 1:i + 1 + stride])
        i += 1 + stride
        if f == 1:
            for x in range(bpp, stride):
                line[x] = (line[x] + line[x - bpp]) & 255
        elif f == 2:
            line = bytearray((a + b) & 255 for a, b in zip(line, prev))
        elif f == 3:
            for x in range(stride):
                a = line[x - bpp] if x >= bpp else 0
                line[x] = (line[x] + ((a + prev[x]) >> 1)) & 255
        elif f == 4:
            for x in range(stride):
                a = line[x - bpp] if x >= bpp else 0
                b = prev[x]
                c = prev[x - bpp] if x >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                line[x] = (line[x] + pr) & 255
        rows.append(line)
        prev = line
    return rows, bpp


class Terrain:
    """Terrarium tile sampler with an on-disk cache."""

    def __init__(self, zoom=14, cache_dir=None, fetch=None):
        self.zoom = zoom
        self.cache_dir = cache_dir or os.path.join(tempfile.gettempdir(), "gpx-file-fixer-tiles")
        self.fetch = fetch or (lambda url: fetch_url(url))
        self.tiles = {}
        self.downloaded = 0
        self.from_cache = 0

    def _tile(self, tx, ty):
        key = (tx, ty)
        if key in self.tiles:
            return self.tiles[key]
        path = os.path.join(self.cache_dir, str(self.zoom), str(tx), f"{ty}.png")
        data = None
        if os.path.exists(path):
            with open(path, "rb") as f:
                data = f.read()
            self.from_cache += 1
        if data is None:
            url = TILE_URL.format(z=self.zoom, x=tx, y=ty)
            try:
                data = self.fetch(url)
            except (urllib.error.URLError, socket.timeout, OSError, ConnectionError) as e:
                raise OfflineError(f"could not download {url}: {getattr(e, 'reason', e)}") from None
            self.downloaded += 1
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as f:
                    f.write(data)
            except OSError:
                pass  # caching is best effort
        try:
            tile = png_rows(data)
        except (ValueError, zlib.error, struct.error) as e:
            try:
                os.remove(path)
            except OSError:
                pass
            raise OfflineError(f"tile {self.zoom}/{tx}/{ty} is not a readable PNG ({e})") from None
        self.tiles[key] = tile
        return tile

    def _px(self, gx, gy):
        n = 2 ** self.zoom
        tx, ty = (gx // 256) % n, gy // 256
        ty = min(max(ty, 0), n - 1)
        rows, bpp = self._tile(tx, ty)
        r = rows[min(max(gy - ty * 256, 0), 255)]
        o = (gx % 256) * bpp
        return r[o] * 256 + r[o + 1] + r[o + 2] / 256 - 32768

    def elevation(self, lat, lon):
        if abs(lat) > MAX_LAT:
            return None
        n = 2 ** self.zoom * 256
        px = (lon + 180) / 360 * n - 0.5
        lr = math.radians(lat)
        py = (1 - math.log(math.tan(lr) + 1 / math.cos(lr)) / math.pi) / 2 * n - 0.5
        x0, y0 = math.floor(px), math.floor(py)
        fx, fy = px - x0, py - y0
        e00, e10 = self._px(x0, y0), self._px(x0 + 1, y0)
        e01, e11 = self._px(x0, y0 + 1), self._px(x0 + 1, y0 + 1)
        return (e00 * (1 - fx) * (1 - fy) + e10 * fx * (1 - fy)
                + e01 * (1 - fx) * fy + e11 * fx * fy)


MAX_FILL_OFFSET_M = 150.0  # beyond this the recorded values are suspect; warn instead of shifting


def apply(doc, mode="replace", terrain=None, waypoints=True):
    """Change elevations in place. Returns a dict of counts and differences."""
    targets = [(p, False) for p in doc.all_points()] + [(w, True) for w in (doc.waypoints if waypoints else [])]
    res = {"changed": 0, "waypoints": 0, "skipped_polar": 0, "diffs": []}
    if mode == "strip":
        for p, is_wpt in targets:
            if p.ele is not None:
                p.ele = None
                res["waypoints" if is_wpt else "changed"] += 1
        return res
    cache = {}
    offset = 0.0
    if mode == "add":
        recorded = [p for p, is_wpt in targets if not is_wpt and p.ele is not None]
        missing = any(p.ele is None for p, _ in targets)
        if recorded and missing:
            # Recorded elevations (often barometric) can sit tens of meters off the terrain model.
            # Filling gaps with raw terrain values would add a false step (and false climbing) at
            # each join, so shift the filled values by the median recorded-minus-terrain offset.
            step = max(1, len(recorded) // 200)
            d = []
            for p in recorded[::step]:
                key = (round(p.lat, 7), round(p.lon, 7))
                if key not in cache:
                    cache[key] = terrain.elevation(p.lat, p.lon)
                if cache[key] is not None:
                    d.append(p.ele - cache[key])
            if d:
                d.sort()
                med = d[len(d) // 2] if len(d) % 2 else (d[len(d) // 2 - 1] + d[len(d) // 2]) / 2
                if 3 <= abs(med) <= MAX_FILL_OFFSET_M:
                    offset = med
                    res["offset_m"] = round(offset, 1)
                    res["offset_points"] = len(d)
                elif abs(med) > MAX_FILL_OFFSET_M:
                    res["offset_too_large_m"] = round(med, 1)
    for p, is_wpt in targets:
        if mode == "add" and p.ele is not None:
            continue
        key = (round(p.lat, 7), round(p.lon, 7))
        if key not in cache:
            cache[key] = terrain.elevation(p.lat, p.lon)
        e = cache[key]
        if e is None:
            res["skipped_polar"] += 1
            continue
        e = round(e + (offset if not is_wpt else 0.0), 1)
        if p.ele is not None:
            res["diffs"].append(e - p.ele)
        p.ele = e
        res["waypoints" if is_wpt else "changed"] += 1
    return res


def main(argv=None):
    p = gk.parser(__doc__.split("\n\n")[0], __doc__.split("\n\n", 1)[1])
    p.add_argument("input")
    p.add_argument("--mode", choices=("replace", "add", "strip"), default="replace")
    p.add_argument("--zoom", type=int, default=14, choices=range(1, 16), metavar="1-15",
                   help="tile zoom (default 14; 15 is the most detailed)")
    p.add_argument("--cache-dir", help="tile cache folder (default: system temp folder)")
    p.add_argument("--tracks-only", action="store_true", help="leave waypoint elevations alone")
    gk.add_output_args(p)
    args = p.parse_args(argv)
    doc = gk.load(args.input, args.json, need_points=False)
    if doc.point_count() == 0 and (not doc.waypoints or args.tracks_only):
        gk.die(f"{args.input} has no track or route points"
               + (" (only waypoints, and --tracks-only leaves those alone)" if doc.waypoints else "")
               + "; nothing to change", args.json)
    out = args.output or gk.default_output(args.input, "noele" if args.mode == "strip" else "ele")
    gk.check_output(out, [args.input], args)
    before = gk.brief(gk.stats(doc), args.input)
    terrain = None if args.mode == "strip" else Terrain(args.zoom, args.cache_dir)
    try:
        res = apply(doc, args.mode, terrain, waypoints=not args.tracks_only)
    except OfflineError as e:
        gk.die(f"{e}. Elevation tiles need network access to elevation-tiles-prod.s3.amazonaws.com. "
               "No file was written.", args.json, gk.EXIT_NETWORK)
    changes, warnings = [], list(doc.notes)
    if args.mode == "strip":
        changes.append(f"Removed elevation from {res['changed']:,} track/route point(s) "
                       f"and {res['waypoints']} waypoint(s).")
    else:
        changes.append(f"{'Set' if args.mode == 'replace' else 'Filled'} elevation on {res['changed']:,} track/route point(s) "
                       f"and {res['waypoints']} waypoint(s) from AWS Terrain Tiles (Terrarium, zoom {args.zoom}, bilinear).")
        changes.append(f"Tiles: {terrain.downloaded} downloaded, {terrain.from_cache} from cache "
                       f"({terrain.cache_dir}).")
        if res["diffs"]:
            d = res["diffs"]
            mean = sum(abs(x) for x in d) / len(d)
            bias = sum(d) / len(d)
            changes.append(f"Compared with the old values on {len(d):,} point(s): mean absolute difference "
                           f"{mean:.1f} m, largest {max(abs(x) for x in d):.1f} m, average shift {bias:+.1f} m "
                           "(terrain minus old).")
        if res.get("offset_m"):
            changes.append(f"The recorded elevations sit {res['offset_m']:+.1f} m from the terrain model (median of "
                           f"{res['offset_points']:,} recorded point(s)), so the filled track points were shifted by "
                           "that much to avoid a false step at each join. Use --mode replace to put every point on "
                           "the terrain model instead.")
        if res.get("offset_too_large_m") is not None:
            warnings.append(f"The recorded elevations differ from the terrain model by {res['offset_too_large_m']:+.0f} m "
                            "(median), so the filled points will not line up with them and the elevation gain will "
                            "include false steps. Use --mode replace to put every point on the terrain model.")
        if res["skipped_polar"]:
            warnings.append(f"{res['skipped_polar']} point(s) beyond 85 degrees latitude have no tile coverage "
                            "and were left unchanged.")
        warnings.append("Terrain elevation is ground level from a digital elevation model: it can be off by "
                        "several meters in steep terrain, on bridges, in tunnels and near cliffs.")
    rep = {"tool": "elevation", "title": f"Elevation ({args.mode})", "inputs": [args.input],
           "changes": changes, "warnings": warnings}
    if res.get("offset_m") is not None:
        rep["fill_offset_m"] = res["offset_m"]
    if res.get("diffs"):
        d = res["diffs"]
        rep["difference_m"] = {"mean_abs": round(sum(abs(x) for x in d) / len(d), 2),
                               "max_abs": round(max(abs(x) for x in d), 2), "points": len(d)}
    gk.save(doc, out, args, rep)
    rep["before"], rep["after"] = before, gk.after_brief(out, rep)
    gk.emit(rep, args.json)
    return 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):  # Windows pipes default to cp1252, which can't print emoji
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
