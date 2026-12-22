#!/usr/bin/env python3
"""Inspect GPX, KML/KMZ, GeoJSON, TCX or FIT files and list what needs fixing.

Prints points, segments, tracks and routes, distance, elevation gain and loss,
time span, time gaps, GPS spikes, duplicates, files that hold several lines,
and the script to run for each problem found. Changes nothing.

Examples:
  python3 scripts/info.py ride.gpx
  python3 scripts/info.py day1.gpx day2.fit --json
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gpxkit as gk  # noqa: E402

LARGE_POINTS = 10000
ROUTE_POINTS = 250
FAST_JUMP_MS = 200 / 3.6  # faster than 200 km/h between two fixes: a GPS error, not travel


def issues_for(s, path):
    """(issues, suggestions) for one file's stats."""
    issues, fixes = [], []
    q = f'"{path}"' if " " in path else path
    n = s["points"]
    if "damaged" in (s.get("format") or ""):
        issues.append("The file is damaged (not valid XML); only the complete points could be read. "
                      "See the notes below.")
        stem = os.path.splitext(path)[0]
        fixes.append(f"Save a repaired copy: `python3 scripts/convert.py {q} -o {stem}-repaired.gpx`.")
    if n == 0:
        issues.append("No track or route points" + (" (waypoints only)." if s["waypoints"] else "."))
        return issues, fixes
    if n == 1:
        issues.append("Only one point: there is no line to measure.")
    lines = s["tracks"] + s["routes"]
    if lines > 1 or s["segments"] > lines:
        issues.append(f"Multiple lines detected: {s['tracks']} track(s), {s['routes']} route(s), "
                      f"{s['segments']} segment(s). Distance counts each one but not the jumps between them.")
        big = [j for j in s["joins"] if j["jump_m"] > 1000]
        if big:
            issues.append("Jumps between lines: " + "; ".join(
                f"{j['from']} -> {j['to']}: {gk.fmt_dist(j['jump_m'])}" for j in big[:5])
                + ". These may be separate days, alternates or unrelated routes.")
        per = "--per-track" if lines > 1 else "--per-segment"
        fixes.append(f"Join them into one track: `python3 scripts/merge.py {q} --join one-segment`; "
                     f"or separate them: `python3 scripts/split.py {q} {per}`.")
    if s["gap_count"]:
        g = s["gaps"][0]
        what = []
        if g["gap_s"] is not None and g["gap_s"] > 300:
            what.append(f"{gk.fmt_dur(g['gap_s'])} without points")
        if g["jump_m"] > 1000:
            what.append(f"a {gk.fmt_dist(g['jump_m'])} jump")
        if g["gap_s"] is not None and 0 < g["gap_s"] <= 300 and g["jump_m"] > 1000:
            what.append(f"in {gk.fmt_dur(g['gap_s'])} ({g['jump_m'] / g['gap_s'] * 3.6:,.0f} km/h)")
        issues.append(f"{s['gap_count']} gap(s) inside segments (more than 5 min or 1 km between points); "
                      f"first at track {g['track']} point {g['point']:,}: {', '.join(what)}.")
        shown = s["gaps"]
        # a long jump in a few seconds is a bad GPS fix, not a pause: clean it, don't split there
        fast = [x for x in shown if x["gap_s"] is not None and x["jump_m"] > 1000
                and (x["gap_s"] <= 0 or x["jump_m"] / x["gap_s"] > FAST_JUMP_MS)]
        if fast:
            issues.append(f"{len(fast)} of these gaps are jumps faster than 200 km/h: bad GPS fixes, not pauses "
                          "or separate trips, so clean them rather than splitting there.")
            if not (s["spikes"] or s["elevation_spikes"]):  # otherwise the spike fix below already says this
                fixes.append(f"Remove the bad fixes: `python3 scripts/clean.py {q} --spikes`.")
        if len(fast) < len(shown):
            fixes.append(f"Split at gaps: `python3 scripts/split.py {q} --gap-minutes 30`.")
    if s["spikes"]:
        issues.append(f"{s['spikes']} likely GPS spike(s): points that jump out and straight back.")
    if s["elevation_spikes"]:
        issues.append(f"{s['elevation_spikes']} elevation spike(s).")
    if s["spikes"] or s["elevation_spikes"]:
        fixes.append(f"Remove spikes: `python3 scripts/clean.py {q} --spikes` "
                     "(lower `--max-speed-kmh` to 30-50 for walking files).")
    if s["duplicates"]:
        issues.append(f"{s['duplicates']} duplicate point(s) (same place, same time).")
        fixes.append(f"`python3 scripts/clean.py {q} --duplicates`.")
    if s["times_out_of_order"]:
        issues.append(f"{s['times_out_of_order']} place(s) where time goes backwards (merged in the wrong "
                      "order, or a reversed track that kept its times).")
        fixes.append("Re-merge in time order (`merge.py --order time`) or fix times with "
                     "`python3 scripts/reverse.py` (mirrors times) or `privacy.py --strip-times`.")
    if s["ele_points"] == 0:
        issues.append("No elevation data.")
        fixes.append(f"Add elevation from terrain tiles: `python3 scripts/elevation.py {q}`.")
    elif s["ele_points"] < n:
        issues.append(f"Elevation missing on {n - s['ele_points']:,} of {n:,} points.")
        fixes.append(f"Fill the missing values: `python3 scripts/elevation.py {q} --mode add`.")
    if s["time_points"] == 0:
        issues.append("No timestamps (normal for planned routes; needed for split by day or time).")
    elif s["time_points"] < n:
        issues.append(f"Timestamps missing on {n - s['time_points']:,} of {n:,} points.")
    if n > LARGE_POINTS:
        issues.append(f"{n:,} points. Some GPS units and apps handle only about {LARGE_POINTS:,} points per "
                      "track (varies by model; see references/device-limits.md).")
        fixes.append(f"Reduce points: `python3 scripts/simplify.py {q} --max-points {LARGE_POINTS}` "
                     "or `--tolerance-m 3`.")
    if s["routes"] and any(ln["kind"] == "route" and ln["points"] > ROUTE_POINTS for ln in s["lines"]):
        issues.append(f"A route has more than {ROUTE_POINTS} points; many handheld GPS units cap route points "
                      "(see references/device-limits.md).")
        fixes.append(f"`python3 scripts/simplify.py {q} --max-points {ROUTE_POINTS}` or convert to a track: "
                     f"`python3 scripts/convert.py {q} --as-track`.")
    if s["crosses_antimeridian"]:
        issues.append("The file crosses the 180th meridian (bounds are shown wrapping across it).")
    if s["points_with_extensions"]:
        issues.append(f"{s['points_with_extensions']:,} point(s) carry extensions (heart rate, cadence, "
                      "temperature or device data): kept in GPX output, lost in GeoJSON and KML.")
    return issues, fixes


def render(rep):
    out = []
    for f in rep["files"]:
        if "error" in f:
            out += [f"## {f['file']}", "", f"Could not read: {f['error']}", ""]
            continue
        s = f["stats"]
        out += [f"## {f['file']}", ""]
        fmt = s["format"] + (f" (creator: {s['creator']})" if s.get("creator") else "")
        rows = [("Format", fmt), ("File size", gk.fmt_bytes(f.get("file_bytes"))),
                ("Tracks / routes / segments", f"{s['tracks']} / {s['routes']} / {s['segments']}"),
                ("Track and route points", gk.fmt_int(s["points"])),
                ("Waypoints", gk.fmt_int(s["waypoints"])),
                ("Distance", gk.fmt_dist(s["distance_m"]))]
        if s["ele_points"]:
            rows += [("Elevation gain / loss (smoothed, 5 m)",
                      f"{gk.fmt_ele(s['gain_m'])} / {gk.fmt_ele(s['loss_m'])}"),
                     ("Elevation gain / loss (raw)", f"{gk.fmt_ele(s['gain_raw_m'])} / {gk.fmt_ele(s['loss_raw_m'])}"),
                     ("Lowest / highest", f"{gk.fmt_ele(s['min_ele_m'])} / {gk.fmt_ele(s['max_ele_m'])}")]
        rows.append(("Points with elevation", f"{s['ele_points']:,} of {s['points']:,}"))
        if s["time_points"]:
            rows += [("Time span", f"{s['start']} to {s['end']} ({gk.fmt_dur(s['duration_s'])})")]
        rows.append(("Points with time", f"{s['time_points']:,} of {s['points']:,}"))
        if s["bounds"]:
            b = s["bounds"]
            rows.append(("Bounds (S, W, N, E)", f"{b['minlat']:.5f}, {b['minlon']:.5f}, {b['maxlat']:.5f}, {b['maxlon']:.5f}"))
        out += ["| | |", "|---|---|"] + [f"| {k} | {v} |" for k, v in rows] + [""]
        if len(s["lines"]) > 1:
            out += ["| # | Kind | Name | Segments | Points | Distance | Start | End |",
                    "|---|---|---|---|---|---|---|---|"]
            for k, ln in enumerate(s["lines"], 1):
                out.append(f"| {k} | {ln['kind']} | {ln['name'] or '-'} | {ln['segments']} | {ln['points']:,} | "
                           f"{gk.fmt_dist(ln['distance_m'])} | {ln['start'] or '-'} | {ln['end'] or '-'} |")
            out.append("")
        if f["issues"]:
            out += ["### Issues found"] + [f"- {x}" for x in f["issues"]] + [""]
        else:
            out += ["No problems found.", ""]
        if f["fixes"]:
            out += ["### Suggested fixes"] + [f"- {x}" for x in f["fixes"]] + [""]
        if s["notes"]:
            out += ["### Notes from reading the file"] + [f"- {x}" for x in s["notes"]] + [""]
    return "\n".join(out).rstrip() + "\n"


def main(argv=None):
    p = gk.parser(__doc__.split("\n\n")[0], __doc__.split("\n\n", 1)[1])
    p.add_argument("inputs", nargs="*", help="GPX, KML, KMZ, GeoJSON, TCX or FIT file(s)")
    p.add_argument("--gap-minutes", type=float, default=5.0, help="report time gaps longer than this (default 5)")
    args = p.parse_args(argv)
    if not args.inputs:
        import find_files
        return find_files.main(["--json"] if args.json else [])
    rep = {"tool": "info", "files": []}
    failed = 0
    for path in args.inputs:
        try:
            doc = gk.read_file(path)
        except gk.GpxError as e:
            rep["files"].append({"file": path, "error": str(e)})
            failed += 1
            continue
        s = gk.stats(doc, gap_minutes=args.gap_minutes)
        issues, fixes = issues_for(s, path)
        rep["files"].append({"file": path, "file_bytes": gk.file_size(path), "stats": s,
                             "issues": issues, "fixes": fixes})
    gk.emit(rep, args.json, render)
    return gk.EXIT_INPUT if failed == len(args.inputs) else 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):  # Windows pipes default to cp1252, which can't print emoji
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
