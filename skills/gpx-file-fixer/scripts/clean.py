#!/usr/bin/env python3
"""Clean a GPS track: remove GPS spikes, duplicate points and pauses.

  --spikes      points that jump out and straight back at an implausible speed
                (or, without timestamps, a jump far longer than the usual spacing);
                route points, named points and (without timestamps) the first and
                last point are never removed;
                elevation spikes are smoothed (the point is kept, its elevation
                interpolated from its neighbors)
  --duplicates  consecutive points at the same place and the same time
  --pauses      points recorded while standing still (within --pause-radius-m for
                at least --min-pause-s); the first and last point of each stop are
                kept, so total time is unchanged
With no option, --spikes and --duplicates run. Naming any of the three runs only
those named: for pauses as well, use --spikes --duplicates --pauses. Every removal
is counted.

Examples:
  python3 scripts/clean.py run.gpx
  python3 scripts/clean.py hike.gpx --spikes --max-speed-kmh 40
  python3 scripts/clean.py ride.fit --pauses --pause-radius-m 15 -o ride-clean.gpx
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gpxkit as gk  # noqa: E402


def remove_spikes(doc, max_speed_kmh=200.0, max_jump_m=500.0, max_ele_jump_m=75.0):
    removed = fixed_ele = 0
    for line in doc.lines:
        if line.kind == "rte":  # planned route points are deliberate, never GPS noise
            continue
        for si, seg in enumerate(line.segments):
            for _ in range(3):
                bad = {i for i in gk.find_spikes(seg, max_speed_kmh, max_jump_m)
                       if not (seg[i].fields and seg[i].fields.get("name"))}
                if not bad or len(bad) >= len(seg) - 1:
                    break
                seg = [p for i, p in enumerate(seg) if i not in bad]
                removed += len(bad)
            for i in gk.find_ele_spikes(seg, max_ele_jump_m):
                a, b, c = seg[i - 1], seg[i], seg[i + 1]
                d1, d2 = gk.dist(a, b), gk.dist(b, c)
                f = d1 / (d1 + d2) if d1 + d2 > 0 else 0.5
                b.ele = a.ele + (c.ele - a.ele) * f
                fixed_ele += 1
            line.segments[si] = seg
    return removed, fixed_ele


def remove_duplicates(doc):
    removed = 0
    for line in doc.lines:
        for si, seg in enumerate(line.segments):
            out = []
            for p in seg:
                if out:
                    q = out[-1]
                    if gk.dist(q, p) < 0.05 and q.ele == p.ele and (q.time == p.time or p.time is None) \
                            and not (p.fields and p.fields.get("name")):
                        removed += 1
                        continue
                out.append(p)
            line.segments[si] = out
    return removed


def remove_pauses(doc, radius_m=10.0, min_pause_s=60.0):
    removed = stops = 0
    paused_s = 0.0
    for line in doc.lines:
        for si, seg in enumerate(line.segments):
            out, i, n = [], 0, len(seg)
            while i < n:
                out.append(seg[i])
                j = i
                while j + 1 < n and gk.dist(seg[i], seg[j + 1]) <= radius_m:
                    j += 1
                ti, tj = seg[i].time, seg[j].time
                if j - i >= 2 and ti is not None and tj is not None and tj - ti >= min_pause_s:
                    removed += j - i - 1
                    stops += 1
                    paused_s += tj - ti
                    i = j
                else:
                    i += 1
            line.segments[si] = out
    return removed, stops, paused_s


def main(argv=None):
    p = gk.parser(__doc__.split("\n\n")[0], __doc__.split("\n\n", 1)[1])
    p.add_argument("input")
    p.add_argument("--spikes", action="store_true", help="remove GPS spikes (on by default when no step is named)")
    p.add_argument("--duplicates", action="store_true",
                   help="remove duplicate points (on by default when no step is named)")
    p.add_argument("--pauses", action="store_true",
                   help="remove points recorded while standing still; runs only the steps named, so add "
                        "--spikes --duplicates to keep those")
    p.add_argument("--max-speed-kmh", type=float, default=200.0,
                   help="faster than this, out and back, is a spike (default 200; 30-50 for walking)")
    p.add_argument("--max-jump-m", type=float, default=500.0,
                   help="without timestamps: an out-and-back jump longer than this is a spike (default 500)")
    p.add_argument("--max-ele-jump-m", type=float, default=75.0,
                   help="elevation jump that counts as a spike (default 75)")
    p.add_argument("--pause-radius-m", type=float, default=10.0,
                   help="a stop is movement within this radius (default 10)")
    p.add_argument("--min-pause-s", type=float, default=60.0, help="shortest stop that is removed (default 60)")
    gk.add_output_args(p)
    args = p.parse_args(argv)
    if not (args.spikes or args.duplicates or args.pauses):
        args.spikes = args.duplicates = True
    doc = gk.load(args.input, args.json)
    out = args.output or gk.default_output(args.input, "clean")
    gk.check_output(out, [args.input], args)
    before = gk.brief(gk.stats(doc), args.input)
    changes, warnings = [], list(doc.notes)
    has_time = any(pt.time is not None for pt in doc.all_points())
    if args.duplicates:
        n = remove_duplicates(doc)
        changes.append(f"Removed {n:,} duplicate point(s).")
    if args.spikes:
        n, e = remove_spikes(doc, args.max_speed_kmh, args.max_jump_m, args.max_ele_jump_m)
        rule = f"faster than {args.max_speed_kmh:g} km/h" if has_time else \
            f"jumps longer than {args.max_jump_m:g} m and 10x the usual spacing"
        changes.append(f"Removed {n:,} GPS spike(s) ({rule}, out and straight back).")
        changes.append(f"Smoothed {e:,} elevation spike(s) (jumps over {args.max_ele_jump_m:g} m and back).")
    if args.pauses:
        if not has_time:
            warnings.append("No timestamps, so pauses can't be told apart from slow movement; skipped --pauses.")
        else:
            n, stops, secs = remove_pauses(doc, args.pause_radius_m, args.min_pause_s)
            changes.append(f"Removed {n:,} point(s) recorded during {stops} stop(s) totalling {gk.fmt_dur(secs)} "
                           f"(within {args.pause_radius_m:g} m for at least {args.min_pause_s:g} s). "
                           "Timestamps are unchanged, so the stops still count in elapsed time.")
    doc.prune()
    if doc.point_count() == 0:
        gk.die("cleaning would leave no points; nothing written", args.json)
    rep = {"tool": "clean", "title": "Clean", "inputs": [args.input], "changes": changes, "warnings": warnings}
    gk.save(doc, out, args, rep)
    rep["before"], rep["after"] = before, gk.after_brief(out, rep)
    gk.emit(rep, args.json)
    return 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):  # Windows pipes default to cp1252, which can't print emoji
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
