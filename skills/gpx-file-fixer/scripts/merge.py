#!/usr/bin/env python3
"""Merge GPX files (or combine the tracks inside one file) into one track.

Takes any mix of GPX, KML/KMZ, GeoJSON, TCX and FIT files. Orders the pieces
by start time when every piece has timestamps (or in the order given), and
reports overlaps and the gap between each piece. --join chooses the layout:
  segments     one track, each piece kept as its own segment (default)
  one-segment  one track, one segment (what most apps and devices want)
  tracks       one file, each piece kept as its own track
Waypoints from every file are kept (exact duplicates removed). If every piece
is a route, the result is a route.

Examples:
  python3 scripts/merge.py day1.gpx day2.gpx day3.gpx -o trip.gpx
  python3 scripts/merge.py a.fit b.gpx --join one-segment --name "Full ride"
  python3 scripts/merge.py multi-track.gpx --join one-segment
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gpxkit as gk  # noqa: E402


def _span(line):
    ts = [p.time for p in line.points() if p.time is not None]
    return (min(ts), max(ts)) if ts else (None, None)


def merge(docs, order="auto", join="segments", name=None):
    """docs: list of (label, Doc). Returns (merged Doc, changes, warnings)."""
    pieces = [(label, line) for label, d in docs for line in d.lines]
    if not pieces:
        raise gk.GpxError("nothing to merge: no tracks or routes in the input")
    changes, warnings = [], []
    timed = all(_span(ln)[0] is not None for _, ln in pieces)
    if order == "time" and not timed:
        raise gk.GpxError("--order time needs timestamps on every track; use --order given")
    use_time = order == "time" or (order == "auto" and timed)
    if use_time:
        pieces.sort(key=lambda x: _span(x[1])[0])
        changes.append(f"Ordered {len(pieces)} piece(s) by start time.")
    else:
        changes.append(f"Kept {len(pieces)} piece(s) in the order given"
                       + ("" if order == "given" else " (not every piece has timestamps)") + ".")
    # gaps and overlaps between consecutive pieces
    for (la, a), (lb, b) in zip(pieces, pieces[1:]):
        pa = [p for s in a.segments for p in s]
        pb = [p for s in b.segments for p in s]
        jump = gk.dist(pa[-1], pb[0])
        sa, sb = _span(a), _span(b)
        msg = f"{la} ({a.name or 'unnamed'}) -> {lb} ({b.name or 'unnamed'}): {gk.fmt_dist(jump)} apart"
        if sa[1] is not None and sb[0] is not None and sb[0] >= sa[1]:
            msg += f", {gk.fmt_dur(sb[0] - sa[1])} later"
        changes.append(msg + ".")
        if jump > 1000:
            warnings.append(f"{gk.fmt_dist(jump)} gap between {la} and {lb}: the joined line will draw a straight "
                            "jump there" + (" (kept as separate segments, so distance ignores it)."
                                            if join != "one-segment" else " and count it as distance."))
    # time overlaps between any two pieces, not only neighbours
    spans = [(label, ln, _span(ln)) for label, ln in pieces]
    for k in range(len(spans)):
        for j in range(k + 1, len(spans)):
            (la, a, (a0, a1)), (lb, b, (b0, b1)) = spans[k], spans[j]
            if None in (a0, a1, b0, b1):
                continue
            overlap = min(a1, b1) - max(a0, b0)
            if overlap > 0:
                warnings.append(f"Time overlap: {la} ({a.name or 'unnamed'}) and {lb} ({b.name or 'unnamed'}) "
                                f"were both recording for {gk.fmt_dur(overlap)}. Is one file a duplicate of the "
                                "other, or from a second device?")
    first_label, first_doc = next(((lb, d) for lb, d in docs if d.lines), docs[0])
    out = first_doc.shell()
    out.waypoints = []
    for _, d in docs:
        out.nsmap.update({k: v for k, v in d.nsmap.items() if k not in out.nsmap})
        for w in d.waypoints:
            if not any(w.name == x.name and gk.dist(w, x) < 1.0 for x in out.waypoints):
                out.waypoints.append(w.copy())
            else:
                changes.append(f"Dropped duplicate waypoint {w.name or 'unnamed'}.")
        for n in d.notes:
            out.note(n)
    if len(docs) > 1:
        changes.append(f"Metadata (name, author, links) taken from {first_label}.")
    if join == "tracks":
        out.lines = [ln for _, ln in pieces]
    else:
        kinds = {ln.kind for _, ln in pieces}
        kind = "rte" if kinds == {"rte"} else "trk"
        if kinds == {"trk", "rte"}:
            changes.append("Routes were turned into track segments (a GPX file can't mix them in one line).")
        merged = pieces[0][1].shell()
        merged.kind = kind
        merged.fields["name"] = name or merged.fields.get("name") or first_doc.name or "Merged track"
        segs = [list(s) for _, ln in pieces for s in ln.segments if s]
        if join == "one-segment" or kind == "rte":
            joined, dups = [], 0
            for s in segs:
                if joined and gk.dist(joined[-1], s[0]) < 1.0 and (
                        joined[-1].time is None or s[0].time is None or joined[-1].time == s[0].time):
                    s = s[1:]
                    dups += 1
                joined.extend(s)
            merged.segments = [joined]
            changes.append(f"Joined {len(segs)} segment(s) into one segment"
                           + (f"; dropped {dups} duplicate point(s) where pieces met." if dups else "."))
            ts = [p.time for p in joined if p.time is not None]
            back = sum(1 for a, b in zip(ts, ts[1:]) if b < a)
            if back:
                warnings.append(f"The output is NOT in time order: time goes backwards at {back:,} place(s) in the "
                                "joined segment, because the pieces overlap in time (or were given out of order). "
                                "Many apps reject or mis-measure such a file. Remove the duplicate piece, or use "
                                "--join segments (the default) to keep the pieces apart.")
        else:
            merged.segments = segs
            changes.append(f"One track with {len(segs)} segment(s).")
        out.lines = [merged]
        if name:
            out.set_name(name)
    return out, changes, warnings


def main(argv=None):
    p = gk.parser(__doc__.split("\n\n")[0], __doc__.split("\n\n", 1)[1])
    p.add_argument("inputs", nargs="+", help="files to merge (one file merges the tracks inside it)")
    p.add_argument("--order", choices=("auto", "time", "given"), default="auto",
                   help="auto (default): by start time when all pieces have times, else as given")
    p.add_argument("--join", choices=("segments", "one-segment", "tracks"), default="segments")
    p.add_argument("--name", help="name for the merged track")
    gk.add_output_args(p)
    args = p.parse_args(argv)
    docs = [(path, gk.load(path, args.json, need_points=False)) for path in args.inputs]
    if not any(d.point_count() for _, d in docs):
        gk.die("none of the inputs has track or route points to merge", args.json)
    only_wpts = [path for path, d in docs if not d.point_count()]
    out = args.output or gk.default_output(args.inputs[0], "merged")
    gk.check_output(out, args.inputs, args)
    before = {k: 0 for k in ("points", "tracks", "routes", "segments", "waypoints", "distance_m", "gain_m",
                             "loss_m", "ele_points", "time_points", "file_bytes")}
    spans = {"start": [], "end": []}
    for path, d in docs:
        b = gk.brief(gk.stats(d), path)
        for k in before:
            before[k] += b.get(k) or 0
        for k in spans:
            if b.get(k):
                spans[k].append(f"{b[k]} ({os.path.basename(path)})")
    for k in ("distance_m", "gain_m", "loss_m"):
        before[k] = round(before[k], 1)
    for k, vals in spans.items():  # start and end of each input, labeled with its file name
        if vals:
            before[k] = "; ".join(vals)
    try:
        doc, changes, warnings = merge(docs, args.order, args.join, args.name)
    except gk.GpxError as e:
        gk.die(str(e), args.json)
    if only_wpts:
        changes.append("Added the waypoints from " + ", ".join(only_wpts) + " (no track points in that file).")
    rep = {"tool": "merge", "title": f"Merge {len(docs)} file(s)", "inputs": args.inputs,
           "changes": changes, "warnings": warnings + list(doc.notes)}
    gk.save(doc, out, args, rep)
    rep["before"], rep["after"] = before, gk.after_brief(out, rep)
    gk.emit(rep, args.json)
    return 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):  # Windows pipes default to cp1252, which can't print emoji
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
