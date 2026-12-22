#!/usr/bin/env python3
"""Reverse a GPX route or track (ride or hike it the other way).

Reverses point order in every segment, and the order of segments and tracks.
Timestamps would run backwards, so by default they are mirrored (the reversed
file keeps the same intervals between points, starting at the original start
time); use --times strip to remove them or --times keep to leave them as is.
Waypoints are kept unchanged.

Examples:
  python3 scripts/reverse.py loop.gpx
  python3 scripts/reverse.py route.gpx --times strip -o route-reversed.gpx
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gpxkit as gk  # noqa: E402


TURN_WORDS = re.compile(r"\b(left|right|turn|turns|continue|straight|keep|bear|u-?turn|exit|roundabout|fork|"
                        r"head (?:north|south|east|west)|merge|sharp|slight)\b", re.I)


END_WORDS = re.compile(r"\b(start|begin|depart|departure|arrive|arrival|finish|end|destination|ziel|départ|"
                       r"arrivée)\b", re.I)


def end_labels(doc):
    """Track/route point names that call a point the start or finish (swapped once reversed)."""
    hits = []
    for p in doc.all_points():
        for k in ("name", "desc", "cmt"):
            v = (p.fields or {}).get(k)
            if v and END_WORDS.search(v) and not TURN_WORDS.search(v):
                hits.append(v)
                break
    return hits


def turn_instructions(doc):
    """Names, descriptions or types that read like directions (wrong once the route is reversed)."""
    hits = []
    for p in list(doc.all_points()) + doc.waypoints:
        for k in ("name", "desc", "cmt", "type", "sym"):
            v = (p.fields or {}).get(k)
            if v and TURN_WORDS.search(v):
                hits.append(v)
                break
    return hits


def reverse(doc, times="mirror"):
    changes = []
    for line in doc.lines:
        line.segments = [list(reversed(s)) for s in reversed(line.segments)]
    doc.lines.reverse()
    pts = list(doc.all_points())
    ts = [p.time for p in pts if p.time is not None]
    changes.append(f"Reversed {len(pts):,} points in {sum(len(ln.segments) for ln in doc.lines)} segment(s)"
                   + (f" and the order of {len(doc.lines)} tracks/routes" if len(doc.lines) > 1 else "") + ".")
    if ts:
        if times == "mirror":
            t0, t1 = min(ts), max(ts)
            for p in pts:
                if p.time is not None:
                    p.time = t0 + (t1 - p.time)
            changes.append(f"Mirrored {len(ts):,} timestamps so time runs forward from the original start "
                           f"({gk.format_time(t0)}); intervals between points are unchanged.")
        elif times == "strip":
            for p in pts:
                p.time = None
            changes.append(f"Removed {len(ts):,} timestamps.")
        else:
            changes.append("Kept original timestamps: they now run backwards, which many apps reject.")
    return changes


def main(argv=None):
    p = gk.parser(__doc__.split("\n\n")[0], __doc__.split("\n\n", 1)[1])
    p.add_argument("input")
    p.add_argument("--times", choices=("mirror", "strip", "keep"), default="mirror",
                   help="what to do with timestamps (default mirror)")
    gk.add_output_args(p)
    args = p.parse_args(argv)
    doc = gk.load(args.input, args.json)
    out = args.output or gk.default_output(args.input, "reversed")
    gk.check_output(out, [args.input], args)
    before = gk.brief(gk.stats(doc), args.input)
    rep = {"tool": "reverse", "title": "Reverse", "inputs": [args.input],
           "changes": reverse(doc, args.times), "warnings": list(doc.notes)}
    turns = turn_instructions(doc)
    if turns:
        shown = ", ".join(repr(t) for t in turns[:5]) + (" ..." if len(turns) > 5 else "")
        rep["warnings"].append(f"{len(turns)} point(s) carry directions ({shown}). They describe the original "
                               "direction and are now wrong (left is right, start is finish): rename or remove "
                               "them, or re-plan the route in the new direction.")
    ends = end_labels(doc)
    if ends:
        shown = ", ".join(repr(t) for t in ends[:5]) + (" ..." if len(ends) > 5 else "")
        rep["warnings"].append(f"{len(ends)} route/track point(s) are named as the start or finish ({shown}). "
                               "After reversing, the point called start is at the finish and the other way "
                               "round: rename them.")
    gk.save(doc, out, args, rep)
    rep["before"], rep["after"] = before, gk.after_brief(out, rep)
    gk.emit(rep, args.json)
    return 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):  # Windows pipes default to cp1252, which can't print emoji
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
