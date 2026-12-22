#!/usr/bin/env python3
"""Reduce GPX points and file size (Ramer-Douglas-Peucker simplification).

Keeps the shape of the track within a tolerance in meters, or keeps at most a
target number of points. Reports how many points were removed and the largest
distance between any removed point and the simplified line. Named route points
(turn instructions) and every segment's first and last point are always kept.

Examples:
  python3 scripts/simplify.py big.gpx --tolerance-m 5
  python3 scripts/simplify.py big.gpx --max-points 500 -o small.gpx
  python3 scripts/simplify.py big.gpx --tolerance-m 2 --precision 5 --strip-extensions
"""
import heapq
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gpxkit as gk  # noqa: E402


def project(seg):
    """Latitudes and unwrapped longitudes in radians, plus cos(latitude), for every point."""
    la, lo, cs = [], [], []
    prev = None
    for p in seg:
        lon = p.lon
        if prev is not None:
            while lon - prev > 180:
                lon -= 360
            while lon - prev < -180:
                lon += 360
        prev = lon
        r = math.radians(p.lat)
        la.append(r)
        lo.append(math.radians(lon))
        cs.append(math.cos(r))
    return la, lo, cs


def _farthest(P, a, b):
    """(distance m, index) of the point between a and b farthest from the chord a-b.

    Each distance is measured in a flat plane tangent at the point itself, so it stays
    accurate on long north-south legs and at high latitudes.
    """
    la, lo, cs = P
    lat_a, lon_a, lat_b, lon_b = la[a], lo[a], la[b], lo[b]
    best, bi = -1.0, -1
    for i in range(a + 1, b):
        c, li, oi = cs[i], la[i], lo[i]
        ax, ay = (lon_a - oi) * c, lat_a - li
        dx, dy = (lon_b - oi) * c - ax, lat_b - li - ay
        l2 = dx * dx + dy * dy
        if l2 > 0:
            t = -(ax * dx + ay * dy) / l2
            if t < 0:
                t = 0.0
            elif t > 1:
                t = 1.0
            ax += t * dx
            ay += t * dy
        d = ax * ax + ay * ay
        if d > best:
            best, bi = d, i
    return math.sqrt(best) * gk.EARTH_RADIUS_M, bi


CHUNK = 1000  # helper split points every CHUNK points keep the worst case fast; removed again afterwards


def _refine(segs, tol, max_points):
    """Add the farthest points until within tol or at max_points. Returns the largest remaining deviation."""
    heap, counter = [], 0
    for idx, e in enumerate(segs):
        if "P" not in e:
            continue
        ks = sorted(e["keep"])
        for a, b in zip(ks, ks[1:]):
            if b - a > 1:
                d, i = _farthest(e["P"], a, b)
                heapq.heappush(heap, (-d, counter, idx, a, b, i))
                counter += 1
    total = sum(len(e["keep"]) for e in segs)
    while heap:
        if -heap[0][0] <= tol or (max_points is not None and total >= max_points):
            break
        _, _, idx, a, b, i = heapq.heappop(heap)
        e = segs[idx]
        e["keep"].add(i)
        total += 1
        for lo, hi in ((a, i), (i, b)):
            if hi - lo > 1:
                dd, j = _farthest(e["P"], lo, hi)
                heapq.heappush(heap, (-dd, counter, idx, lo, hi, j))
                counter += 1
    return max(-heap[0][0], 0.0) if heap else 0.0


def simplify(doc, tolerance_m=None, max_points=None):
    """Simplify every segment in place. Returns a dict with counts and the max deviation (m).

    Priority Ramer-Douglas-Peucker: the point farthest from the current simplified
    line is added first, until every removed point is within the tolerance or the
    point budget is used up. Segment ends and named points are always kept.
    """
    tol = tolerance_m if tolerance_m is not None else 0.0
    before = doc.point_count()
    chunk = CHUNK if max_points is None else max(CHUNK, math.ceil(before * 4 / max(max_points, 1)))
    segs = []
    required_total = 0
    for line in doc.lines:
        for si, seg in enumerate(line.segments):
            n = len(seg)
            if n <= 2:
                segs.append({"line": line, "si": si, "seg": seg, "keep": set(range(n)), "helpers": set()})
                required_total += n
                continue
            required = {0, n - 1} | {i for i, p in enumerate(seg) if p.fields and p.fields.get("name")}
            helpers = set(range(chunk, n - 1, chunk)) - required
            required_total += len(required)
            segs.append({"line": line, "si": si, "seg": seg, "keep": required | helpers, "helpers": helpers,
                         "P": project(seg)})
    max_dev = _refine(segs, tol, max_points)
    # drop helper points that are not needed (keeps the same deviation bound)
    limit = max(tol, max_dev)
    dropped = 0
    for e in segs:
        if not e["helpers"]:
            continue
        ks = sorted(e["keep"])
        out = [ks[0]]
        for j in range(1, len(ks) - 1):
            k = ks[j]
            if k in e["helpers"]:
                d, _ = _farthest(e["P"], out[-1], ks[j + 1])
                if d <= limit:
                    max_dev = max(max_dev, d)
                    dropped += 1
                    continue
            out.append(k)
        out.append(ks[-1])
        e["keep"] = set(out)
    if dropped and max_points is not None:
        max_dev = _refine(segs, tol, max_points)  # spend the freed budget; the heap gives the exact maximum
    for e in segs:
        e["line"].segments[e["si"]] = [e["seg"][i] for i in sorted(e["keep"])]
    return {"before": before, "after": doc.point_count(), "max_deviation_m": round(max_dev, 2),
            "forced": required_total}


def main(argv=None):
    p = gk.parser(__doc__.split("\n\n")[0], __doc__.split("\n\n", 1)[1])
    p.add_argument("input")
    p.add_argument("--tolerance-m", type=float, help="largest allowed deviation in meters (try 2-10)")
    p.add_argument("--max-points", type=int, help="keep at most this many track/route points in total")
    p.add_argument("--strip-extensions", action="store_true",
                   help="also drop point extensions (heart rate, cadence...) to shrink the file")
    gk.add_output_args(p)
    args = p.parse_args(argv)
    if args.tolerance_m is None and args.max_points is None:
        p.error("give --tolerance-m and/or --max-points")
    if args.tolerance_m is not None and args.tolerance_m < 0:
        p.error("--tolerance-m must be 0 or more")
    if args.max_points is not None and args.max_points < 2:
        p.error("--max-points must be at least 2")
    doc = gk.load(args.input, args.json)
    out = args.output or gk.default_output(args.input, "simplified")
    gk.check_output(out, [args.input], args)
    before = gk.brief(gk.stats(doc), args.input)
    r = simplify(doc, args.tolerance_m, args.max_points)
    changes = [f"Removed {r['before'] - r['after']:,} of {r['before']:,} points "
               f"({(r['before'] - r['after']) / max(r['before'], 1) * 100:.1f}%); kept {r['after']:,}.",
               f"Largest distance from a removed point to the simplified line: {r['max_deviation_m']:.2f} m."]
    warnings = list(doc.notes)
    if args.max_points is not None and r["forced"] > args.max_points:
        warnings.append(f"{r['forced']:,} points must be kept (segment ends and named route points), "
                        f"more than --max-points {args.max_points:,}. Merge segments first or remove names.")
    if args.strip_extensions:
        n = 0
        for pt in doc.all_points():
            if pt.ext:
                pt.ext = None
                n += 1
        changes.append(f"Dropped extensions from {n:,} point(s) (--strip-extensions).")
    if args.precision < 7:
        changes.append(f"Coordinates rounded to {args.precision} decimal places.")
    rep = {"tool": "simplify", "title": "Simplify", "inputs": [args.input], "changes": changes,
           "warnings": warnings, "removed_points": r["before"] - r["after"],
           "max_deviation_m": r["max_deviation_m"]}
    gk.save(doc, out, args, rep)
    rep["before"], rep["after"] = before, gk.after_brief(out, rep)
    d = rep["before"]["distance_m"] - rep["after"]["distance_m"]
    if d > 0:
        rep["changes"].append(f"Distance shrinks by {gk.fmt_dist(d)}: corners are cut, and GPS zigzag is removed.")
    gk.emit(rep, args.json)
    return 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):  # Windows pipes default to cp1252, which can't print emoji
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
