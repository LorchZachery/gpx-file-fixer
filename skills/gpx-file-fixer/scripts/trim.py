#!/usr/bin/env python3
"""Trim a GPX track: cut distance off the start or end, keep a time window,
crop to a box, or keep a range of points.

  --cut-start-km X      remove the first X km (0.3 = 300 m; hides where you live)
  --cut-end-km Y        remove the last Y km (forgot to stop the watch)
  --after / --before    keep points recorded within a time window (ISO 8601)
  --bbox=S,W,N,E        keep only points inside a box (W > E crosses the 180th meridian);
                        the track is broken into segments where it leaves the box
  --keep-points A:B     keep point numbers A to B (1-based, inclusive)
Distance cuts add an interpolated point exactly at the cut. Waypoints are kept.

Examples:
  python3 scripts/trim.py run.gpx --cut-start-km 0.5 --cut-end-km 0.5
  python3 scripts/trim.py ride.gpx --before 2026-07-18T17:45:00Z
  python3 scripts/trim.py track.gpx --bbox 39.55,-105.75,39.62,-105.65
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gpxkit as gk  # noqa: E402
from split import flatten  # noqa: E402


def rebuild(doc, items):
    """items: [(line index, segment key, Point)] in order -> new lines on doc."""
    lines, last = [], (None, None)
    for li, key, p in items:
        if li != last[0]:
            lines.append(doc.lines[li].shell())
            lines[-1].segments.append([])
        elif key != last[1]:
            lines[-1].segments.append([])
        lines[-1].segments[-1].append(p)
        last = (li, key)
    doc.lines = lines
    doc.prune()


def _cum(flat):
    cum = [0.0]
    for i in range(1, len(flat)):
        d = gk.dist(flat[i - 1][2], flat[i][2]) if flat[i][:2] == flat[i - 1][:2] else 0.0
        cum.append(cum[-1] + d)
    return cum


def cut_distance(doc, start_m=0.0, end_m=0.0):
    flat = flatten(doc)
    cum = _cum(flat)
    total = cum[-1]
    if start_m + end_m >= total:
        raise gk.GpxError(f"cutting {gk.fmt_dist(start_m + end_m)} would remove the whole "
                          f"{gk.fmt_dist(total)} track")
    lo, hi = start_m, total - end_m
    items = []
    for i, (li, si, p) in enumerate(flat):
        if lo <= cum[i] <= hi:
            if not items and start_m > 0 and i > 0 and flat[i - 1][:2] == (li, si) and cum[i] > lo:
                f = (lo - cum[i - 1]) / (cum[i] - cum[i - 1])
                items.append((li, si, gk.interpolate(flat[i - 1][2], p, f)))
            items.append((li, si, p))
        elif cum[i] > hi:
            if end_m > 0 and items and flat[i - 1][:2] == (li, si) and cum[i - 1] < hi:
                f = (hi - cum[i - 1]) / (cum[i] - cum[i - 1])
                items.append((li, si, gk.interpolate(flat[i - 1][2], p, f)))
            break
    rebuild(doc, items)


def keep_time(doc, after=None, before=None):
    flat = flatten(doc)
    if not any(p.time is not None for _, _, p in flat):
        raise gk.GpxError("this file has no timestamps, so it can't be trimmed by time")
    untimed = sum(1 for _, _, p in flat if p.time is None)
    items = [(li, si, p) for li, si, p in flat
             if p.time is None or ((after is None or p.time >= after) and (before is None or p.time <= before))]
    rebuild(doc, items)
    return untimed


def inside(p, s, w, n, e):
    if not s <= p.lat <= n:
        return False
    return (w <= p.lon <= e) if w <= e else (p.lon >= w or p.lon <= e)


def crop(doc, box):
    items, run = [], 0
    for li, si, p in flatten(doc):
        if inside(p, *box):
            items.append((li, (si, run), p))
        else:
            run += 1
    rebuild(doc, items)
    return sum(1 for w in doc.waypoints if not inside(w, *box))


def keep_range(doc, a, b):
    flat = flatten(doc)
    if not (1 <= a <= b <= len(flat)):
        raise gk.GpxError(f"--keep-points must be within 1:{len(flat)} with start <= end")
    rebuild(doc, flat[a - 1:b])


def main(argv=None):
    p = gk.parser(__doc__.split("\n\n")[0], __doc__.split("\n\n", 1)[1])
    p.add_argument("input")
    p.add_argument("--cut-start-km", type=float, default=0.0)
    p.add_argument("--cut-end-km", type=float, default=0.0)
    p.add_argument("--after", help="keep points at or after this time (ISO 8601, e.g. 2026-07-18T06:30:00-06:00)")
    p.add_argument("--before", help="keep points at or before this time")
    p.add_argument("--bbox", help="S,W,N,E in decimal degrees; write --bbox=S,W,N,E when S is negative")
    p.add_argument("--keep-points", metavar="A:B")
    gk.add_output_args(p)
    args = p.parse_args(argv)
    if args.cut_start_km < 0 or args.cut_end_km < 0:
        p.error("cut distances must be 0 or more")
    if not (args.cut_start_km or args.cut_end_km or args.after or args.before or args.bbox or args.keep_points):
        p.error("nothing to do: give --cut-start-km, --cut-end-km, --after, --before, --bbox or --keep-points")
    doc = gk.load(args.input, args.json)
    out = args.output or gk.default_output(args.input, "trimmed")
    gk.check_output(out, [args.input], args)
    before = gk.brief(gk.stats(doc), args.input)
    changes, warnings = [], list(doc.notes)
    try:
        if args.keep_points:
            try:
                a, b = (int(x) for x in args.keep_points.split(":"))
            except ValueError:
                raise gk.GpxError("--keep-points expects A:B, e.g. 120:4500") from None
            keep_range(doc, a, b)
            changes.append(f"Kept points {a:,} to {b:,}.")
        if args.after or args.before:
            ta = gk.parse_time(args.after) if args.after else None
            tb = gk.parse_time(args.before) if args.before else None
            if (args.after and ta is None) or (args.before and tb is None):
                raise gk.GpxError("could not read --after/--before; use ISO 8601 like 2026-07-18T06:30:00Z")
            untimed = keep_time(doc, ta, tb)
            changes.append("Kept points " + " and ".join(x for x in (
                f"at or after {gk.format_time(ta)}" if ta is not None else "",
                f"at or before {gk.format_time(tb)}" if tb is not None else "") if x) + ".")
            if untimed:
                warnings.append(f"{untimed:,} point(s) without a timestamp were kept as they are.")
        if args.bbox:
            try:
                box = [float(x) for x in args.bbox.split(",")]
                assert len(box) == 4 and box[0] <= box[2]
            except (ValueError, AssertionError):
                raise gk.GpxError("--bbox expects S,W,N,E with S <= N") from None
            outside = crop(doc, box)
            changes.append(f"Cropped to the box S {box[0]}, W {box[1]}, N {box[2]}, E {box[3]}"
                           + (" (crossing the 180th meridian)" if box[1] > box[3] else "")
                           + "; the track is broken into separate segments wherever it left the box.")
            if outside:
                warnings.append(f"{outside} waypoint(s) lie outside the box; they were kept.")
        if args.cut_start_km or args.cut_end_km:
            cut_distance(doc, args.cut_start_km * 1000, args.cut_end_km * 1000)
            changes.append(f"Cut {gk.fmt_dist(args.cut_start_km * 1000)} from the start and "
                           f"{gk.fmt_dist(args.cut_end_km * 1000)} from the end (new end points interpolated).")
    except gk.GpxError as e:
        gk.die(str(e), args.json)
    if doc.point_count() == 0:
        gk.die("the trim leaves no points; nothing written", args.json)
    rep = {"tool": "trim", "title": "Trim", "inputs": [args.input], "changes": changes, "warnings": warnings}
    gk.save(doc, out, args, rep)
    rep["before"], rep["after"] = before, gk.after_brief(out, rep)
    gk.emit(rep, args.json)
    return 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):  # Windows pipes default to cp1252, which can't print emoji
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
