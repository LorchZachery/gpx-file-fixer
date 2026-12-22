#!/usr/bin/env python3
"""Convert between GPS file formats, and between routes and tracks.

Reads GPX 1.0/1.1, KML, KMZ, GeoJSON, TCX and Garmin FIT; writes GPX 1.1,
GeoJSON, KML or KMZ (chosen by the -o extension or --to). FIT and TCX can be
read but not written. --as-route turns tracks into routes (one route per
segment; many GPS units cap route points, so pair it with --max-points);
--as-track turns routes into tracks. FIT/TCX power is written as Garmin's
<gpxpx:PowerInWatts> (valid GPX 1.1); --power-tag strava writes a bare <power>
element instead, which some apps expect but which is not valid GPX 1.1.

Examples:
  python3 scripts/convert.py hike.kml -o hike.gpx
  python3 scripts/convert.py activity.fit --to gpx
  python3 scripts/convert.py track.gpx --as-route --max-points 250 -o route.gpx
  python3 scripts/convert.py route.gpx --as-track
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gpxkit as gk  # noqa: E402
from simplify import simplify  # noqa: E402


def to_routes(doc):
    lines, made = [], 0
    for line in doc.lines:
        if line.kind == "rte":
            lines.append(line)
            continue
        for k, seg in enumerate(line.segments, 1):
            r = line.shell()
            r.kind = "rte"
            r.segments = [seg]
            if len(line.segments) > 1:
                r.fields["name"] = f"{line.name or 'Route'} (part {k})"
            lines.append(r)
            made += 1
    doc.lines = lines
    return made


def to_tracks(doc):
    made = 0
    for line in doc.lines:
        if line.kind == "rte":
            line.kind = "trk"
            made += 1
    return made


def strava_power(doc):
    """Rewrite Garmin <PowerInWatts> extensions as bare <power> elements. Returns how many."""
    n = 0
    for p in list(doc.all_points()) + doc.waypoints:
        if not p.ext:
            continue
        for k, x in enumerate(p.ext):
            if x.tag == f"{{{gk.PWR}}}PowerInWatts":
                el = gk.ET.Element("power")
                el.text = x.text
                p.ext[k] = el
                n += 1
    return n


def main(argv=None):
    p = gk.parser(__doc__.split("\n\n")[0], __doc__.split("\n\n", 1)[1])
    p.add_argument("input")
    p.add_argument("--to", choices=("gpx", "geojson", "kml", "kmz"), help="output format when -o is not given")
    p.add_argument("--as-route", action="store_true", help="write tracks as routes")
    p.add_argument("--as-track", action="store_true", help="write routes as tracks")
    p.add_argument("--max-points", type=int, help="simplify to at most this many points (RDP)")
    p.add_argument("--name", help="set the file and track name")
    p.add_argument("--power-tag", choices=("garmin", "strava"), default="garmin",
                   help="power from FIT/TCX: garmin (default) <gpxpx:PowerInWatts>, valid GPX 1.1; strava: a "
                        "bare <power> element, read by Strava and some tools but NOT valid GPX 1.1")
    gk.add_output_args(p)
    args = p.parse_args(argv)
    if args.as_route and args.as_track:
        p.error("choose --as-route or --as-track, not both")
    doc = gk.load(args.input, args.json, need_points=False)
    if doc.point_count() == 0 and not doc.waypoints:
        gk.die(f"{args.input} has no points or waypoints", args.json)
    ext = "." + (args.to or "gpx")
    out = args.output or gk.default_output(args.input, "converted", ext)
    if not args.output and os.path.splitext(args.input)[1].lower() != ext:
        out = os.path.splitext(args.input)[0] + ext
    gk.check_output(out, [args.input], args)
    before = gk.brief(gk.stats(doc), args.input)
    changes = [f"Read {doc.source_format}; wrote {os.path.splitext(out)[1][1:].upper()}."]
    warnings = list(doc.notes)
    if args.as_track:
        n = to_tracks(doc)
        changes.append(f"Turned {n} route(s) into track(s).")
    if args.max_points:
        r = simplify(doc, None, args.max_points)
        changes.append(f"Simplified {r['before']:,} -> {r['after']:,} points "
                       f"(largest deviation {r['max_deviation_m']:.1f} m).")
    if args.as_route:
        n = to_routes(doc)
        changes.append(f"Turned {n} track segment(s) into route(s).")
        has_t = sum(1 for pt in doc.all_points() if pt.time is not None)
        if has_t:
            changes.append(f"Route points keep their {has_t:,} timestamps; navigation apps ignore them.")
        big = [ln for ln in doc.lines if ln.kind == "rte" and len(ln.segments[0]) > 250]
        if big:
            warnings.append(f"{len(big)} route(s) have more than 250 points; many handheld GPS units cap or "
                            "refuse long routes (see references/device-limits.md). Use --max-points.")
    if args.name:
        doc.set_name(args.name)
        for ln in doc.lines:
            ln.fields["name"] = args.name
        changes.append(f"Named it {args.name!r}.")
    if args.power_tag == "strava":
        n = strava_power(doc)
        if n:
            doc.notes = [x for x in doc.notes if not x.startswith("Power on ")]
            warnings = [x for x in warnings if not x.startswith("Power on ")]
            changes.append(f"Wrote power on {n:,} point(s) as a bare <power> element (--power-tag strava).")
            warnings.append("With --power-tag strava the file is not strictly valid GPX 1.1: <power> has no "
                            "namespace, so schema validators reject it. Strava and some tools read it; use the "
                            "default (--power-tag garmin) if anything refuses the file.")
    rep = {"tool": "convert", "title": "Convert", "inputs": [args.input], "changes": changes, "warnings": warnings}
    gk.save(doc, out, args, rep)
    rep["before"], rep["after"] = before, gk.after_brief(out, rep)
    gk.emit(rep, args.json)
    return 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):  # Windows pipes default to cp1252, which can't print emoji
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
