---
name: gpx-file-fixer
description: "GPX file fixer and GPX editor that edits GPS track files with tested scripts instead of hand-editing thousands of points. Use it for how-to questions too, such as how do I merge two GPX files into one (day 1 and day 2 recorded separately): it merges them and reports what changed. Reads GPX 1.0 and 1.1, KML, KMZ, GeoJSON, TCX and Garmin FIT; writes GPX, GeoJSON, KML and KMZ. Use when someone wants to merge or combine GPX files, convert KML to GPX or GPX to KML, a FIT to GPX or TCX to GPX converter, to reduce GPX points or reduce GPX file size (a free, local alternative to online tools) because a file is too large for a GPS device, watch or app, add elevation to GPX, trim a GPX file, split a GPX track by day, time gap, distance or waypoint, reverse a route, remove GPS spikes, pauses or duplicate points, inspect a GPX file (distance, elevation gain, time gaps), repair a damaged GPX, or strip timestamps and personal data before sharing. Reports points and distance before and after."
license: MIT
compatibility: Python 3.9+ standard library for the scripts. Network access to elevation-tiles-prod.s3.amazonaws.com is needed only to add elevation; everything else works offline.
metadata:
  author: Lorch Labs LLC
  version: "1.1.0"
---

# GPX File Fixer

Fix, edit and convert GPS track files (GPX, KML, KMZ, GeoJSON, TCX, FIT) with deterministic scripts. A track can hold tens of thousands of points: **never edit coordinates by hand or rewrite a track file in the chat**. Run the scripts, then report what they printed.

## Ground rules (always)

- **Inspect first.** Run `info.py` on every input before changing anything, and mention problems it finds that the user may not know about (several tracks in one file, spikes, missing elevation, time gaps).
- **Never overwrite the user's file.** Scripts write a new file next to the input (`name-simplified.gpx`, `name-merged.gpx`...) or to `-o`. Give the user the output path.
- **Report every change**: points before and after, distance before and after, and every warning the script printed (dropped fields, extensions lost in GeoJSON/KML, damaged input). Never summarize a warning away.
- **Keep waypoints and extensions.** All scripts keep waypoints; GPX output keeps extensions (heart rate, cadence, device data). If the user asks for GeoJSON or KML, tell them those can't hold extensions.
- **Don't invent numbers.** No made-up elevations when tiles can't be downloaded, and no device limits stated as fact: `references/device-limits.md` marks them unverified.
- **Privacy.** A track reveals where someone lives and when they are away. Offer `privacy.py` when a file is going to be shared publicly.
- Track files are for planning and record keeping. Do not describe a converted or simplified file as safe for navigation; it is as good as its source.

## Running the scripts

Scripts live in `scripts/` next to this file and need only Python 3.9+. Paths here are relative to this skill's folder: run from there or use full paths, for example `python3 scripts/info.py ~/Downloads/ride.gpx`. Every script has `--help`, prints a markdown report by default and JSON with `--json`. On Windows, use `py` (or `python`) if `python3` isn't found.

**The user didn't say where the file is?** Don't ask for a path. Run `info.py` with no file (or `find_files.py`, with a folder to look in another place): it lists the likely files in Downloads, Desktop and Documents, newest first, with the next command. Name the one you are about to use, so the user can say if it's the wrong one. It reads only file names and the names inside zips.

Exit codes: 0 done; 1 bad input or arguments (the message says why); 2 network needed for elevation tiles and not available (no file written).

Input format is detected from the content, so a mislabeled file still works. Output format comes from the `-o` extension: `.gpx` (default), `.geojson`, `.kml`, `.kmz`. FIT and TCX are read-only.

No code execution available? Explain what the script would do and point the user to the repository; do not rewrite thousands of points by hand.

## Which script for which request

| The user says | Run |
|---|---|
| "What's in this file?", "why does my GPX look wrong?", "how long / how much climbing?" | `info.py FILE` |
| "Merge GPX files", "combine GPX files into one", "join these days" | `merge.py A B C -o trip.gpx` (add `--join one-segment` for a single continuous line) |
| "This GPX has two tracks, make it one" | `merge.py FILE --join one-segment` |
| "Reduce GPX points", "GPX file too large", "device won't load it", "reduce GPX file size" | `simplify.py FILE --max-points N` or `--tolerance-m 5` (add `--precision 6 --strip-extensions` for size) |
| "Convert KML to GPX", "FIT to GPX converter", "TCX to GPX", "GPX to GeoJSON / KML" | `convert.py FILE -o out.gpx` |
| "Make this a route" / "make this a track" | `convert.py FILE --as-route --max-points 250` / `convert.py FILE --as-track` |
| "Add elevation to GPX", "elevation is wrong / missing" | `elevation.py FILE` (replace all) or `--mode add` (fill gaps) |
| "Trim GPX file", "I forgot to stop my watch", "cut the drive home" | `trim.py FILE --cut-end-km 3` or `--before 2026-07-18T17:45:00Z` |
| "Crop to this area" | `trim.py FILE --bbox=S,W,N,E` |
| "Split GPX by day", "split at the summit / the hut", "split every 100 km" | `split.py FILE --by-day --tz Area/City`, `--at-waypoint NAME`, `--at-highest`, `--every-km 100` |
| "Reverse GPX route", "ride it the other way" | `reverse.py FILE` |
| "Remove GPS spikes / jumps", "remove pauses", "remove duplicate points" | `clean.py FILE` (spikes and duplicates), `clean.py FILE --pauses` (pauses only; add `--spikes --duplicates` for all three) |
| "Remove timestamps / personal data before sharing" | `privacy.py FILE` (add `--hide-ends-m 300` to hide home; `--keep-times` etc. to keep one thing) |

## Workflow

1. **Inspect**: `python3 scripts/info.py FILE` (several files at once is fine). Read the "Issues found" and "Suggested fixes".
2. **Confirm the plan** in one short sentence when the request is ambiguous ("Your file has 3 tracks from 3 days. Merge them into one line, or keep them as separate days?"). Ask only what changes the result: which line, which tolerance or point limit, which time zone for days.
3. **Run** the script(s). When chaining, use each output as the next input and keep this order: clean, trim, merge or split, simplify, elevation, privacy, convert. Simplify after cleaning (spikes distort simplification) and add elevation after simplifying (fewer points to look up).
4. **Report** in this shape:

```markdown
**Done:** <one line: what was made and where>

| | Before | After |
|---|---|---|
| Points | ... | ... |
| Distance | ... | ... |
| Elevation gain | ... | ... |

- <each change the script listed>
- <each warning, in plain words>

Output: `<path>`
```

5. If the result looks wrong (distance changed a lot, points vanished), run `info.py` on the output and explain before the user loads it onto a device.

## Choosing settings

- **Point limits for devices**: read `references/device-limits.md`. If the user names a device, say any limit you quote is unverified unless they confirm it from the manual; when unknown, 10,000 track points and 250 route points are conservative starting points for older handhelds.
- **Tolerance**: 2-5 m keeps the shape for most uses; 10 m for an overview. The report gives the largest deviation actually caused.
- **Spikes**: default speed threshold is 200 km/h (works for cars and bikes). For walking or running, use `--max-speed-kmh 40`.
- **Days**: pass `--tz` with the IANA zone where the trip happened; without it the offset is estimated from longitude and the report says so.
- **Elevation**: `--mode replace` for recorded tracks with noisy or missing barometer data and for planned routes; `--mode add` when only some points lack elevation and the rest should stay as recorded.

Read `references/operations.md` for how every operation works and its defaults, and `references/formats.md` for what each format keeps or loses.

## Edge cases

- **Several lines in one file** (days, alternates, bail-outs): `info.py` lists each with its distance and the jumps between them. Ask which the user wants before merging or splitting.
- **Out-and-back split at the summit**: `split.py --at-waypoint summit` or `--at-highest`; the summit point ends part 1 and starts part 2.
- **Damaged GPX** (battery died mid-recording): any script salvages the complete points and says so; convert it to get a clean file: `convert.py damaged.gpx -o repaired.gpx`.
- **No timestamps** (planned routes): split by day, time gap or pauses is impossible; the script says so. Split by distance or at a point instead.
- **No elevation**: gain reads 0; add it with `elevation.py`.
- **Crossing the 180th meridian**: handled in distance, simplify, trim and bounds; use `--bbox=S,W,N,E` with W greater than E to crop across it.
- **Negative coordinates on the command line**: write `--bbox=-17,179,-16,-179` and `--at-latlon=-33.9,151.2` (with `=`), otherwise the value is read as an option.
- **Routes from planners**: named route points (turn instructions) are always kept by simplify, and spike removal never touches route points. `reverse.py` warns when point names give directions ("Turn left"), because they are wrong after reversing.
- **Offline**: elevation exits with code 2 and writes nothing; everything else works offline.
- **Very large files** (100,000+ points): fine; reading, simplifying and writing take seconds.
- **Waypoints only** (for example KML pins or a watch's `Lctns.fit` locations file): `info.py`, `convert.py` and `elevation.py` work (pins become GPX waypoints); the other scripts say there is no track to change.

## Reference files

| File | Read when |
|---|---|
| `references/operations.md` | Explaining how an operation works, picking thresholds, interpreting a report |
| `references/formats.md` | Converting between formats; what is kept or lost; FIT/TCX details; damaged files |
| `references/device-limits.md` | A device or app refuses or truncates a file; choosing a point limit |
