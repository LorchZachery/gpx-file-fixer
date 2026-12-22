#!/usr/bin/env python3
"""Remove personal data from a GPX file before sharing it.

  --strip-times       remove every timestamp (when you were where)
  --strip-metadata    remove author, email, links, copyright, keywords, the
                      creating app/device and descriptions, comments and sources
  --strip-extensions  remove point extensions (heart rate, cadence, temperature,
                      device data)
  --strip-names       also remove track, route and waypoint names and descriptions
  --hide-ends-m N     remove every point within N meters (straight line) of the
                      original start or end (hides home or work, also on loops),
                      and waypoints within N meters of them (--keep-waypoints keeps those)
With no --strip-* option, times, metadata and extensions are removed (names are
kept); --keep-times, --keep-metadata or --keep-extensions leave one of them, and
--hide-ends-m adds to the defaults. Removing times also removes dates and times
written into names and descriptions (2019-08-18, 18/08/2019, 03-OCT-10, Oct 3,
2010, 16:01:13...); a name that was only a date ("03-OCT-10 #2") is removed.

Examples:
  python3 scripts/privacy.py run.gpx
  python3 scripts/privacy.py run.gpx --hide-ends-m 400 -o run-share.gpx
  python3 scripts/privacy.py route.gpx --strip-metadata
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gpxkit as gk  # noqa: E402
from split import flatten  # noqa: E402
from trim import rebuild  # noqa: E402

PERSONAL_POINT_FIELDS = ("cmt", "src")
NAME_FIELDS = ("name", "desc", "cmt")


_MON = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
        r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_DAY = r"(?:0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?"
_DATE_PATTERNS = [
    # ISO 8601: 2026-07-18, 2026-07-18T06:00:00Z, 2026-07-18 06:00
    r"\d{4}-\d\d-\d\d(?:[T ]\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:?\d\d)?)?",
    # 2019/08/18, 2019.08.18
    r"\d{4}[/.]\d{1,2}[/.]\d{1,2}",
    # 18/08/2019, 08/18/2019, 18.08.19, 18-08-2019
    r"\d{1,2}[/.-]\d{1,2}[/.-](?:\d{4}|\d\d)",
    # Garmin 03-OCT-10, 3 Oct 2010, 03 OCT 10, 3rd October
    _DAY + r"[-/ .]?" + _MON + r"\.?(?:[-/ ,.]{1,2}(?:\d{4}|\d\d))?",
    # Oct 3, 2010; October 3rd 2010; Oct 2010; Oct-03-2010
    _MON + r"\.?[-/ ]" + r"(?:" + _DAY + r"(?:[-/ ,.]{1,2}(?:\d{4}|\d\d))?|\d{4})",
    # compact 20190818
    r"(?:19|20)\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])",
    # times: 16:01:13, 6:05, 6:05 pm, 6pm, 18h30
    r"(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?(?:\s?[ap]\.?m\.?)?",
    r"(?:1[0-2]|0?[1-9])\s?[ap]\.?m\.?",
    r"(?:[01]?\d|2[0-3])h[0-5]\d",
]
# digits and letters may not continue the match on either side ("A1-2-3" or "Route 66/12" are not
# split up), but separators such as "_" or "-" may: "Run_2019-08-18" loses its date.
DATE_RE = re.compile(r"(?<![0-9A-Za-z])(?:" + "|".join(_DATE_PATTERNS) + r")(?![0-9A-Za-z])", re.I)
# what is left of a default device name once its date is gone: "#2", "(1)", "-", ""
LEFTOVER = re.compile(r"^[\s#\-_.,;:()\[\]/]*\d{0,3}[\s#\-_.,;:()\[\]/]*$")


# Names apps generate from the start time ("Friday Evening Run", "Sunday Morning Ride") still tell
# people when you are usually away; flagged, not changed, because the user may have chosen them.
WHEN_RE = re.compile(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday|morning|afternoon|"
                     r"evening|night|lunch|midday)\b", re.I)


def when_names(doc):
    """Names and descriptions still saying a weekday or time of day."""
    found = []
    for f in [ln.fields for ln in doc.lines]:
        for k in ("name", "desc", "cmt"):
            v = f.get(k)
            if v and WHEN_RE.search(v) and v not in found:
                found.append(v)
    for e in doc.metadata:
        if gk._local(e.tag) in ("name", "desc") and e.text and WHEN_RE.search(e.text) and e.text not in found:
            found.append(e.text)
    return found


def _undate(text):
    """text with dates and times removed; None when nothing meaningful is left (a default name)."""
    new = DATE_RE.sub(" ", text)
    new = re.sub(r"\s{2,}", " ", new).strip(" -_,;:()[]@")
    new = re.sub(r"\(\s*\)|\[\s*\]", "", new).strip(" -_,;:@")
    if LEFTOVER.match(new):
        return None
    return new


def scrub_dates(doc, pts):
    """Remove dates and times from names and descriptions (often generated from the start time).

    Returns (count, examples) where examples are (before, after or None) pairs.
    """
    n, examples = 0, []

    def fix(v):
        nonlocal n
        new = _undate(v)
        n += 1
        if len(examples) < 5 and (v, new) not in examples:
            examples.append((v, new))
        return new
    holders = [ln.fields for ln in doc.lines] + [p.fields for p in pts if p.fields]
    for f in holders:
        for k in ("name", "desc", "cmt"):
            v = f.get(k)
            if v and DATE_RE.search(v):
                new = fix(v)
                if new:
                    f[k] = new
                else:
                    f.pop(k)
    for e in doc.metadata:
        if gk._local(e.tag) in ("name", "desc", "keywords") and e.text and DATE_RE.search(e.text):
            e.text = fix(e.text)
    doc.metadata = [e for e in doc.metadata
                    if not (gk._local(e.tag) in ("name", "desc", "keywords") and not e.text)]
    return n, examples


def hide_ends(doc, radius_m, keep_waypoints=False):
    """Remove every track/route point within radius_m (straight line) of the original first or last point.

    Where the track passes close to either end in the middle, it is broken into separate segments there.
    Waypoints within the radius are removed too unless keep_waypoints. Returns a dict of what happened.
    """
    flat = flatten(doc)
    home_a, home_b = flat[0][2], flat[-1][2]

    def near(p):
        return gk.dist(p, home_a) < radius_m or gk.dist(p, home_b) < radius_m
    segs_before = sum(len(ln.segments) for ln in doc.lines)
    items, run, removed = [], 0, 0
    for li, si, p in flat:
        if near(p):
            run += 1
            removed += 1
        else:
            items.append((li, (si, run), p))
    if not items:
        raise gk.GpxError(f"every point lies within {gk.fmt_dist(radius_m)} of the start or the end; "
                          "nothing would be left (use a smaller --hide-ends-m)")
    # leading/trailing removal is the end-hiding; anything else is the track passing near home mid-way
    lead = next(k for k, (_, _, p) in enumerate(flat) if not near(p))
    trail = next(k for k, (_, _, p) in enumerate(reversed(flat)) if not near(p))
    rebuild(doc, items)
    first, last = items[0][2], items[-1][2]
    res = {"removed": removed, "middle": removed - lead - trail,
           "new_segments": sum(len(ln.segments) for ln in doc.lines) - segs_before,
           "start_m": min(gk.dist(first, home_a), gk.dist(first, home_b)),
           "end_m": min(gk.dist(last, home_a), gk.dist(last, home_b)),
           "loop": gk.dist(home_a, home_b) < radius_m, "waypoints": [], "kept_waypoints": []}
    close = [w for w in doc.waypoints if near(w)]
    if keep_waypoints:
        res["kept_waypoints"] = [w.name or "unnamed" for w in close]
    else:
        res["waypoints"] = [w.name or "unnamed" for w in close]
        doc.waypoints = [w for w in doc.waypoints if not near(w)]
    return res


def scrub(doc, times=False, metadata=False, extensions=False, names=False):
    c = {"times": 0, "extensions": 0, "metadata": 0, "names": 0, "links": 0, "dated_names": 0,
         "dated_examples": []}
    pts = list(doc.all_points()) + doc.waypoints
    if times:
        for p in pts:
            if p.time is not None:
                p.time = None
                c["times"] += 1
        before = len(doc.metadata)
        doc.metadata = [e for e in doc.metadata if gk._local(e.tag) != "time"]
        c["times"] += before - len(doc.metadata)
        c["dated_names"], c["dated_examples"] = scrub_dates(doc, pts)
    if extensions:
        for p in pts:
            if p.ext:
                p.ext = None
                c["extensions"] += 1
        for ln in doc.lines:
            ln.ext = []
        doc.ext = []
    if metadata:
        keep = [] if names else [e for e in doc.metadata if gk._local(e.tag) == "name"]
        c["metadata"] = len(doc.metadata) - len(keep)
        doc.metadata = keep
        doc.creator = "gpx-file-fixer"
        doc.ext = []
        for ln in doc.lines:
            c["links"] += len(ln.links)
            ln.links = []
            for k in ("cmt", "src", "desc", "number"):
                ln.fields.pop(k, None)
        for p in pts:
            if p.links:
                c["links"] += len(p.links)
                p.links = None
            if p.fields:
                for k in PERSONAL_POINT_FIELDS:
                    p.fields.pop(k, None)
    if names:
        for ln in doc.lines:
            for k in NAME_FIELDS:
                if ln.fields.pop(k, None) is not None:
                    c["names"] += 1
        for p in pts:
            if p.fields:
                for k in NAME_FIELDS:
                    if p.fields.pop(k, None) is not None:
                        c["names"] += 1
        doc.metadata = [e for e in doc.metadata if gk._local(e.tag) not in ("name", "desc")]
    return c


def main(argv=None):
    p = gk.parser(__doc__.split("\n\n")[0], __doc__.split("\n\n", 1)[1])
    p.add_argument("input")
    p.add_argument("--strip-times", action="store_true")
    p.add_argument("--strip-metadata", action="store_true")
    p.add_argument("--strip-extensions", action="store_true")
    p.add_argument("--strip-names", action="store_true")
    p.add_argument("--keep-times", action="store_true", help="leave timestamps (default: removed)")
    p.add_argument("--keep-metadata", action="store_true", help="leave metadata (default: removed)")
    p.add_argument("--keep-extensions", action="store_true", help="leave extensions (default: removed)")
    p.add_argument("--hide-ends-m", type=float, default=0.0, metavar="N",
                   help="remove points and waypoints within N m (straight line) of the original start or end")
    p.add_argument("--keep-waypoints", action="store_true",
                   help="with --hide-ends-m: keep waypoints near the start or end (default: removed)")
    gk.add_output_args(p)
    args = p.parse_args(argv)
    for what in ("times", "metadata", "extensions"):
        if getattr(args, "strip_" + what) and getattr(args, "keep_" + what):
            p.error(f"--strip-{what} and --keep-{what} contradict each other")
    if not (args.strip_times or args.strip_metadata or args.strip_extensions or args.strip_names):
        # defaults stay on; --hide-ends-m adds to them, only --keep-* narrows them
        args.strip_times = not args.keep_times
        args.strip_metadata = not args.keep_metadata
        args.strip_extensions = not args.keep_extensions
    if args.hide_ends_m < 0:
        p.error("--hide-ends-m must be 0 or more")
    doc = gk.load(args.input, args.json)
    out = args.output or gk.default_output(args.input, "private")
    gk.check_output(out, [args.input], args)
    before = gk.brief(gk.stats(doc), args.input)
    c = scrub(doc, args.strip_times, args.strip_metadata, args.strip_extensions, args.strip_names)
    changes = []
    if args.strip_times:
        changes.append(f"Removed {c['times']:,} timestamp(s).")
        if c["dated_names"]:
            ex = "; ".join(f"{a!r} -> {repr(b) if b else 'removed'}" for a, b in c["dated_examples"][:3])
            changes.append(f"Removed dates/times from {c['dated_names']} name(s) or description(s), often "
                           f"generated from the start time ({ex}). A name or description that was only a date "
                           "(a device default) was removed.")
    if args.strip_metadata:
        changes.append(f"Removed {c['metadata']} metadata item(s) (author, links, time, keywords...), "
                       f"{c['links']} link(s), comments, sources and the creator app; kept the name.")
    if args.strip_extensions:
        changes.append(f"Removed extensions from {c['extensions']:,} point(s) (heart rate, cadence, device data).")
    if args.strip_names:
        changes.append(f"Removed {c['names']} name/description field(s).")
    warnings = list(doc.notes)
    if args.hide_ends_m:
        try:
            h = hide_ends(doc, args.hide_ends_m, args.keep_waypoints)
        except gk.GpxError as e:
            gk.die(str(e), args.json)
        r = gk.fmt_dist(args.hide_ends_m)
        changes.append(f"Removed {h['removed']:,} point(s) within {r} (straight line) of the original start or "
                       f"end{' (a loop: start and end are the same place)' if h['loop'] else ''}. The new first "
                       f"point is {gk.fmt_dist(h['start_m'])} and the new last point "
                       f"{gk.fmt_dist(h['end_m'])} in a straight line from the nearer of the two.")
        if h["middle"]:
            changes.append(f"{h['middle']:,} of those were not at the very start or end: the track passes close to "
                           "the start or end again (or a later track or segment starts there)"
                           + (f"; it was broken into {h['new_segments']} more segment(s) there, so no line is "
                              "drawn through the hidden area." if h["new_segments"] > 0 else "."))
        if h["waypoints"]:
            changes.append(f"Removed {len(h['waypoints'])} waypoint(s) within {r} of the start or end: "
                           + ", ".join(h["waypoints"]) + ".")
        if h["kept_waypoints"]:
            warnings.append(f"{len(h['kept_waypoints'])} waypoint(s) within {r} of the original start or end were "
                            "kept (--keep-waypoints) and can give the hidden place away: "
                            + ", ".join(h["kept_waypoints"]) + ".")
        warnings.append(f"Anyone who knows the radius ({r}) could estimate the hidden place from where the "
                        "track now begins and ends; an uneven number (e.g. 437 instead of 400) makes that harder.")
    else:
        warnings.append("Unless the ends were already cut off (for example with trim.py), the track still starts "
                        "and ends exactly where it was recorded; if either is a home or workplace, add "
                        "--hide-ends-m 300 (or more).")
    if args.strip_times and not args.strip_names:
        wn = when_names(doc)
        if wn:
            warnings.append("Kept name(s) that still say a weekday or time of day ("
                            + ", ".join(repr(x) for x in wn[:3]) + "), which can show when you are usually away. "
                            "Rename the track or add --strip-names.")
    if doc.waypoints and not args.strip_names:
        warnings.append(f"{len(doc.waypoints)} waypoint(s) kept with their names; check none mark a private place.")
    rep = {"tool": "privacy", "title": "Privacy clean-up", "inputs": [args.input],
           "changes": changes, "warnings": warnings}
    gk.save(doc, out, args, rep)
    rep["before"], rep["after"] = before, gk.after_brief(out, rep)
    gk.emit(rep, args.json)
    return 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):  # Windows pipes default to cp1252, which can't print emoji
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
