#!/usr/bin/env python3
"""Split a GPX track into several files (by day, time gap, distance, or at a point).

Choose one way to split:
  --by-day             one file per calendar day (local time; see --tz)
  --gap-minutes N      wherever the recording paused for more than N minutes
  --every-km N         every N km
  --at-waypoint NAME   at the track point nearest a waypoint (repeatable)
  --at-highest         at the highest point (summit of an out-and-back)
  --at-latlon=LAT,LON  at the track point nearest a coordinate (repeatable; keep the =
                       so a negative latitude is not read as an option)
  --at-point N[,N...]  at point number N (1-based, as info.py reports)
  --per-track          one file per track/route in the file
  --per-segment        one file per segment
Point splits share the split point: it ends one part and starts the next, so no
distance is lost. Waypoints go to the part(s) they are near (or to every part
if they are not near any). Parts are named STEM-part01.gpx, STEM-2026-07-18.gpx...
next to the input; -o DIR/NAME.EXT sets the folder, the stem and the format
(-o parts/ride.kml writes parts/ride-part01.kml ...), --output-dir only the folder.
--single-file writes all parts as tracks in one file (-o names that file).

Examples:
  python3 scripts/split.py trip.gpx --by-day --tz America/Denver
  python3 scripts/split.py hike.gpx --at-waypoint "summit"
  python3 scripts/split.py ride.fit --every-km 100 --output-dir parts/
  python3 scripts/split.py trip.gpx --per-track -o days/trip.gpx
"""
import math
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gpxkit as gk  # noqa: E402

WAYPOINT_MATCH_M = 200.0
NEAR_PART_M = 500.0


def flatten(doc):
    return [(li, si, p) for li, line in enumerate(doc.lines) for si, seg in enumerate(line.segments) for p in seg]


def nearest(flat, lat, lon):
    """(index, distance_m) of the flat point nearest lat/lon (first on ties)."""
    k = math.cos(math.radians(lat))
    best, bi = None, -1
    for i, (_, _, p) in enumerate(flat):
        dl = abs(p.lon - lon)
        if dl > 180:
            dl = 360 - dl
        d = (p.lat - lat) ** 2 + (dl * k) ** 2
        if best is None or d < best:
            best, bi = d, i
    return bi, gk.haversine_m(lat, lon, flat[bi][2].lat, flat[bi][2].lon)


def build_parts(doc, starts, shared, names=None):
    """Cut the flattened point stream before each start index. Returns a list of Docs."""
    flat = flatten(doc)
    cuts = [0] + sorted({s for s in starts if 0 < s < len(flat)}) + [len(flat)]
    parts = []
    for k in range(len(cuts) - 1):
        a, b = cuts[k], cuts[k + 1]
        chunk = flat[a:b]
        if shared and b < len(flat) and flat[b - 1][:2] == flat[b][:2]:
            li, si, p = flat[b]
            chunk = chunk + [(li, si, p.copy())]
        part = doc.shell()
        part.waypoints = []
        last = (None, None)
        for li, si, p in chunk:
            if li != last[0]:
                part.lines.append(doc.lines[li].shell())
                part.lines[-1].segments.append([])
            elif si != last[1]:
                part.lines[-1].segments.append([])
            part.lines[-1].segments[-1].append(p)
            last = (li, si)
        if names and k < len(names) and names[k]:
            for ln in part.lines:
                ln.fields["name"] = f"{ln.name or doc.name or 'Track'} ({names[k]})"
        parts.append(part)
    return parts


def assign_waypoints(doc, parts):
    lost = []
    for w in doc.waypoints:
        hits = []
        for part in parts:
            pts = list(part.all_points())
            if pts and nearest([(0, 0, p) for p in pts], w.lat, w.lon)[1] <= NEAR_PART_M:
                hits.append(part)
        for part in (hits or parts):
            part.waypoints.append(w.copy())
        if not hits:
            lost.append(w.name or "unnamed")
    return lost


def day_offset(doc, tz, utc_offset):
    """Function epoch -> local date, and a description of the time zone used."""
    if tz:
        try:
            from zoneinfo import ZoneInfo
            z = ZoneInfo(tz)
        except Exception:
            raise gk.GpxError(f"unknown time zone {tz!r} (or no time zone database); use --utc-offset HOURS") from None
        return (lambda t: datetime.fromtimestamp(t, z).date()), tz
    if utc_offset is None:
        pts = list(doc.all_points())
        # circular mean, so a trip across the 180th meridian (Fiji) does not average to 0
        sx = sum(math.cos(math.radians(p.lon)) for p in pts)
        sy = sum(math.sin(math.radians(p.lon)) for p in pts)
        mean_lon = math.degrees(math.atan2(sy, sx))
        utc_offset = int(round(mean_lon / 15))
        if utc_offset == -12:  # UTC-12 has no inhabited land; places near 180 (Fiji, NZ, Tuvalu) use +12
            utc_offset = 12
        desc = f"UTC{utc_offset:+d} (estimated from longitude; pass --tz for exact local days)"
    else:
        desc = f"UTC{utc_offset:+g}"
    off = timezone(timedelta(hours=utc_offset))
    return (lambda t: datetime.fromtimestamp(t, off).date()), desc


def split_points(doc, args):
    """Returns (start indices, shared?, part names, notes)."""
    flat = flatten(doc)
    notes = []
    if args.per_track or args.per_segment:
        starts, prev = [], None
        for i, (li, si, _) in enumerate(flat):
            key = li if args.per_track else (li, si)
            if prev is not None and key != prev:
                starts.append(i)
            prev = key
        return starts, False, None, notes
    if args.by_day or args.gap_minutes is not None:
        if not any(p.time is not None for _, _, p in flat):
            raise gk.GpxError("this file has no timestamps, so it can't be split by day or time gap; "
                              "split by --every-km or at a point instead")
        starts, names = [], []
        if args.by_day:
            day_of, desc = day_offset(doc, args.tz, args.utc_offset)
            notes.append(f"Days use {desc}.")
            cur = None
            for i, (_, _, p) in enumerate(flat):
                if p.time is None:
                    continue
                d = day_of(p.time)
                if cur is None:
                    names.append(d.isoformat())
                elif d != cur:
                    starts.append(i)
                    names.append(d.isoformat())
                cur = d
            return starts, False, names, notes
        last = None
        for i, (_, _, p) in enumerate(flat):
            if p.time is None:
                continue
            if last is not None and p.time - last > args.gap_minutes * 60:
                starts.append(i)
            last = p.time
        return starts, False, None, notes
    if args.every_km is not None:
        if args.every_km <= 0:
            raise gk.GpxError("--every-km must be more than 0")
        starts, total, nxt = [], 0.0, args.every_km * 1000
        for i in range(1, len(flat)):
            if flat[i][:2] == flat[i - 1][:2]:
                total += gk.dist(flat[i - 1][2], flat[i][2])
            if total >= nxt and i < len(flat) - 1:
                starts.append(i)
                while nxt <= total:
                    nxt += args.every_km * 1000
        return starts, True, None, notes
    starts = []
    for name in args.at_waypoint or []:
        low = name.lower()
        cands = [w for w in doc.waypoints if (w.name or "").lower() == low] or \
                [w for w in doc.waypoints if low in (w.name or "").lower()]
        if not cands:
            have = ", ".join(repr(w.name) for w in doc.waypoints if w.name) or "none"
            raise gk.GpxError(f"no waypoint named {name!r} (waypoints: {have})")
        w = cands[0]
        i, d = nearest(flat, w.lat, w.lon)
        if d > WAYPOINT_MATCH_M:
            raise gk.GpxError(f"waypoint {w.name!r} is {gk.fmt_dist(d)} from the track; "
                              "use --at-latlon or --at-point instead")
        notes.append(f"Waypoint {w.name!r} matched point {i + 1:,} ({d:.0f} m away).")
        starts.append(i)
    for ll in args.at_latlon or []:
        try:
            lat, lon = (float(x) for x in ll.split(","))
        except ValueError:
            raise gk.GpxError(f"--at-latlon expects LAT,LON, got {ll!r}") from None
        i, d = nearest(flat, lat, lon)
        notes.append(f"{lat},{lon} matched point {i + 1:,} ({d:.0f} m away).")
        starts.append(i)
    if args.at_highest:
        eles = [(p.ele, i) for i, (_, _, p) in enumerate(flat) if p.ele is not None]
        if not eles:
            raise gk.GpxError("no elevation in this file; add it with elevation.py first")
        e, i = max(eles, key=lambda x: (x[0], -x[1]))
        notes.append(f"Highest point is point {i + 1:,} at {gk.fmt_ele(e)}.")
        starts.append(i)
    for spec in args.at_point or []:
        for tok in spec.split(","):
            try:
                n = int(tok)
            except ValueError:
                raise gk.GpxError(f"--at-point expects point numbers, got {tok!r}") from None
            if not 1 <= n <= len(flat):
                raise gk.GpxError(f"point {n} is out of range (1-{len(flat)})")
            starts.append(n - 1)
    bad = [s for s in starts if s in (0, len(flat) - 1)]
    if bad:
        notes.append("A split point is the first or last point of the file, so it makes no extra part there.")
    return starts, True, None, notes


def main(argv=None):
    p = gk.parser(__doc__.split("\n\n")[0], __doc__.split("\n\n", 1)[1])
    p.add_argument("input")
    g = p.add_argument_group("how to split (choose one kind)")
    g.add_argument("--by-day", action="store_true")
    g.add_argument("--gap-minutes", type=float)
    g.add_argument("--every-km", type=float)
    g.add_argument("--at-waypoint", action="append", metavar="NAME")
    g.add_argument("--at-highest", action="store_true")
    g.add_argument("--at-latlon", action="append", metavar="LAT,LON", help="write as --at-latlon=LAT,LON")
    g.add_argument("--at-point", action="append", metavar="N[,N...]")
    g.add_argument("--per-track", action="store_true")
    g.add_argument("--per-segment", action="store_true")
    p.add_argument("--tz", help="IANA time zone for --by-day, e.g. America/Denver")
    p.add_argument("--utc-offset", type=float, help="UTC offset in hours for --by-day (if --tz is unavailable)")
    p.add_argument("--output-dir", help="folder for the parts (default: next to the input)")
    p.add_argument("--format", choices=("gpx", "geojson", "kml", "kmz"),
                   help="format of the parts (default: from the -o extension, else gpx)")
    p.add_argument("--single-file", action="store_true", help="write all parts as separate tracks in one file (-o)")
    p.add_argument("-o", "--output", metavar="PATH",
                   help="parts: folder and file-name stem, e.g. parts/ride.gpx -> parts/ride-part01.gpx (a "
                        "path ending in / or an existing folder is used as the folder); with --single-file: "
                        "the output file")
    gk.add_output_args(p, single=False)
    args = p.parse_args(argv)
    kinds = [bool(args.by_day), args.gap_minutes is not None, args.every_km is not None,
             bool(args.at_waypoint or args.at_latlon or args.at_point or args.at_highest),
             bool(args.per_track), bool(args.per_segment)]
    if sum(kinds) != 1:
        p.error("choose exactly one kind of split (--by-day, --gap-minutes, --every-km, --at-..., "
                "--per-track or --per-segment)")
    doc = gk.load(args.input, args.json)
    before = gk.brief(gk.stats(doc), args.input)
    try:
        starts, shared, names, notes = split_points(doc, args)
    except gk.GpxError as e:
        gk.die(str(e), args.json)
    parts = build_parts(doc, starts, shared, names)
    if len(parts) < 2:
        gk.die("nothing to split: the file would come out as a single part"
               + (f" ({'; '.join(notes)})" if notes else ""), args.json)
    lost_wpts = assign_waypoints(doc, parts) if doc.waypoints else []
    stem = os.path.splitext(os.path.basename(args.input))[0]
    outdir = args.output_dir or os.path.dirname(os.path.abspath(args.input))
    fmt = args.format or "gpx"
    if args.output and not args.single_file:
        o = args.output
        if o.endswith(("/", os.sep)) or os.path.isdir(o):
            odir, ostem, oext = o, "", ""
        else:
            odir, base = os.path.split(o)
            ostem, oext = os.path.splitext(base)
            if oext and oext.lower() not in gk.WRITABLE:
                ostem, oext = base, ""  # "ride.v2" is a stem, not an extension
        if odir and args.output_dir:
            gk.die("give the folder once: either --output-dir or a folder in -o, not both", args.json)
        if oext:
            ofmt = {".json": "geojson"}.get(oext.lower(), oext.lower()[1:])
            if args.format and args.format != ofmt:
                gk.die(f"-o {o} says {ofmt} but --format says {args.format}; choose one", args.json)
            fmt = ofmt
        outdir = odir or outdir
        stem = ostem or stem
    rep = {"tool": "split", "title": f"Split into {len(parts)} parts", "inputs": [args.input],
           "changes": [], "warnings": list(doc.notes), "before": before, "parts": []}
    rep["changes"] += notes
    if shared:
        rep["changes"].append("Each split point ends one part and starts the next (shared), so no distance is lost.")
    if lost_wpts:
        rep["warnings"].append(f"Waypoint(s) not near any part, copied to every part: {', '.join(lost_wpts)}.")
    if args.single_file:
        out = args.output or gk.default_output(args.input, "split", "." + fmt)
        gk.check_output(out, [args.input], args)
        merged = doc.shell()
        merged.lines = [ln for part in parts for ln in part.lines]
        for k, part in enumerate(parts, 1):
            for ln in part.lines:
                if not names:
                    ln.fields["name"] = f"{ln.name or doc.name or 'Track'} (part {k})"
        gk.save(merged, out, args, rep)
        files = [out] * len(parts)
    else:
        files = []
        for k, part in enumerate(parts, 1):
            tag = names[k - 1] if names and k - 1 < len(names) else f"part{k:02d}"
            out = os.path.join(outdir, f"{stem}-{tag}.{fmt}")
            gk.check_output(out, [args.input], args)
            gk.save(part, out, args, rep)
            files.append(out)
    total = 0.0
    for part, f in zip(parts, files):
        try:  # measure what was written, unless all parts share one file
            s = gk.stats(part if args.single_file else gk.read_file(f))
        except gk.GpxError as e:
            rep["warnings"].append(f"{f} could not be read back for checking: {e}")
            s = gk.stats(part)
        total += s["distance_m"]
        rep["parts"].append({"file": f, "points": s["points"], "distance_m": s["distance_m"],
                             "start": s["start"], "end": s["end"], "waypoints": s["waypoints"]})
    rep["after"] = {"points": sum(x["points"] for x in rep["parts"]), "distance_m": round(total, 1)}
    rep["changes"].append(f"{before['points']:,} points became {len(parts)} parts with "
                          f"{rep['after']['points']:,} points in total"
                          + (f" ({len(parts) - 1} shared split point(s))." if shared else ".")
                          + f" Distance: {gk.fmt_dist(before['distance_m'])} before, "
                            f"{gk.fmt_dist(total)} across the parts.")
    del rep["after"]
    gk.emit(rep, args.json)
    return 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):  # Windows pipes default to cp1252, which can't print emoji
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
