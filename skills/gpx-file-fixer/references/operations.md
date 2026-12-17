# How each operation works (and its defaults)

Every script reads the file into the same model (tracks with segments, routes, waypoints, metadata), changes it, writes a new file and prints a before/after table: points, segments, waypoints, distance, smoothed elevation gain and loss, points with elevation and time, start and end time, file size. The "after" column is computed by reading the written file back, so anything the output format could not hold (times in a KML `LineString`, extensions in GeoJSON) shows up in the numbers. The input file is never overwritten unless `--overwrite-input` is given.

## Distance and elevation gain

- Distance: haversine between consecutive points **within** a segment. Jumps between segments or tracks are not counted (they are listed by `info.py`).
- Elevation gain/loss "smoothed": a change is counted once it reaches 5 m from the last counted level (hysteresis), plus the final stretch. "Raw" adds every up and down, so GPS and barometric noise push it up on recorded tracks. Both are shown; neither is "the" true gain.

## info.py

Problems it flags: several tracks/routes/segments (with the jump distance between them), time gaps over 5 minutes or position jumps over 1 km inside a segment, GPS spikes, elevation spikes, exact duplicates, time running backwards, missing elevation or time, more than 10,000 points, routes over 250 points, crossing the 180th meridian, extensions that GeoJSON/KML would lose. Each comes with the command that fixes it. A jump over 1 km made faster than 200 km/h (a few seconds between the fixes) is a bad GPS fix, so `clean.py --spikes` is suggested for it rather than `split.py --gap-minutes`.

## simplify.py (Ramer-Douglas-Peucker)

- Each distance from a point to a candidate line is measured in a flat plane tangent to the earth at that point (meters; longitudes unwrapped across 180 degrees), so long legs and high latitudes are measured correctly.
- A priority queue repeatedly adds the point farthest from the current simplified line. `--tolerance-m` stops when every removed point is within that distance; `--max-points` fills the budget (fewer only when the input already has fewer points, or extra points would not lie off the line). Both can be combined.
- The reported "largest deviation" is the farthest any removed point lies from the simplified line, measured as above. Checked against an independent calculation to within 0.01% on a 60-85 degrees N leg.
- Always kept: first and last point of every segment, and points with a name (route turn instructions).
- Internally, helper split points every 1,000 points keep worst-case run time low on 100,000-point files; helpers that are not needed are removed again under the same deviation bound.
- Simplifying shortens the measured distance slightly (corners are cut and GPS zigzag goes away); the report shows by how much.
- File size: also try `--precision 6` (or 5) and `--strip-extensions`.

Typical tolerances: 1-3 m keeps nearly everything visible; 5-10 m for loading onto a device or sharing; 20 m+ for an overview map.

## clean.py

- **GPS spike**: a point whose links to both neighbors are implausible (faster than `--max-speed-kmh`, default 200; or without timestamps, longer than `--max-jump-m` 500 m and 10x the median spacing) **and** the neighbors are close to each other (an out-and-straight-back needle). Excursions of 2 or 3 consecutive bad fixes are caught too: every one of them must be implausibly far (by the same speed or jump rule) from both the good point before and the good point after, and those two must be close together. Fast straight travel is not a spike, and neither is a sharp switchback at a plausible speed. A bad first or last fix is also caught, but only when the first (or last) three points have timestamps: without times a long first or last leg is normal in a planned route. Route points (`rtept`) and named points are never removed. Up to 3 passes. For walking or running files use `--max-speed-kmh 30` to `50`.
- **Elevation spike**: elevation jumps more than `--max-ele-jump-m` (75 m, and more than the horizontal distance) away from both neighbors and back. The point is kept; its elevation is interpolated.
- **Duplicates**: consecutive points at the same place (under 5 cm), same elevation and same (or no) time. Named points are never removed.
- **Pauses**: from a point, every following point within `--pause-radius-m` (10 m) is part of the stop; if the stop lasts at least `--min-pause-s` (60 s), only its first and last point are kept. Timestamps are not shifted, so elapsed time is unchanged. Needs timestamps.

## merge.py

- Order: `auto` uses start times when every piece has them, else the order given. `--order time` errors if any piece lacks times.
- `--join segments` (default) keeps each piece as a segment of one track; `one-segment` makes one continuous line and drops a duplicated point where pieces meet; `tracks` keeps separate tracks in one file. When pieces overlap in time, `one-segment` output has time going backwards; the report says so explicitly (how many places) and suggests removing the duplicate piece or keeping separate segments.
- The "Before" start and end times list each input's own value with its file name.
- Reports each junction (distance and time between pieces), time overlaps between any two pieces, not only neighbors (often a duplicate file or two devices), and jumps over 1 km.
- Waypoints from all files are kept; exact duplicates (same name within 1 m) are dropped and listed. Metadata comes from the first file that has a track or route. A file with only waypoints (a POI list) can be merged in; at least one input needs points.
- All routes in, route out; routes mixed with tracks become track segments.

## split.py

- `--by-day`: local calendar days. With `--tz` (IANA name) days are exact; with `--utc-offset` they use a fixed offset; with neither, the offset is estimated from the circular mean longitude (longitude / 15, rounded; -12 becomes +12, so Fiji and New Zealand get the right day) and the report says so.
- `--gap-minutes`, `--every-km`, `--per-track`, `--per-segment`.
- `--at-waypoint` (exact name, else substring; must be within 200 m of the track), `--at-highest`, `--at-latlon`, `--at-point` (1-based). On an out-and-back the nearest track point is used; the first one wins on ties.
- Point splits share the split point (end of one part, start of the next) so total distance is unchanged. Time and day splits do not duplicate points.
- Waypoints go to every part they are within 500 m of; one near no part is copied to all parts and listed.
- Output names: `STEM-part01.gpx` (or `STEM-2026-07-18.gpx` by day) next to the input. `-o DIR/NAME.EXT` sets the folder, the stem `NAME` and the format (`-o parts/ride.kml` gives `parts/ride-part01.kml`...); `-o DIR/` only the folder, like `--output-dir`. A folder in both `-o` and `--output-dir`, or an `-o` extension that contradicts `--format`, is an error. With `--single-file`, `-o` is the one output file.

## trim.py

- `--cut-start-km` / `--cut-end-km` measure along the track and add an interpolated point (position, elevation, time) exactly at the cut.
- `--after` / `--before` keep a time window; points without time are kept and counted.
- `--bbox=S,W,N,E` keeps points inside; leaving and re-entering the box starts a new segment (no false straight line). W greater than E means the box crosses the 180th meridian.
- `--keep-points A:B` keeps a range of point numbers.

## reverse.py

Reverses points, segments and track order. Times: `mirror` (default) maps each time t to start + (end - t), so the reversed file runs forward with the same intervals; `strip` removes them; `keep` leaves them running backwards (most apps reject that). Point names that give directions ("Turn left", "Keep right", "Take the 2nd exit") describe the original direction; the report lists them so they can be fixed or removed. Track and route points named as the start or the finish ("Start", "Arrive at hut", "Finish", "End") are listed too: after reversing they are at the other end.

## convert.py

Format by output extension or `--to`. `--as-route` makes one route per track segment (routes cannot have segments); `--as-track` turns routes into tracks; `--max-points` simplifies first. Warns when a route has more than 250 points. FIT/TCX power is written as Garmin `<gpxpx:PowerInWatts>` (valid GPX 1.1); `--power-tag strava` writes a bare `<power>` instead, which Strava and some tools read but which makes the file invalid GPX 1.1 (the report says so).

## elevation.py

- Source: AWS Terrain Tiles, Terrarium encoding, `https://elevation-tiles-prod.s3.amazonaws.com/terrarium/{z}/{x}/{y}.png`. Elevation = R x 256 + G + B / 256 - 32768 meters. The dataset is a public mosaic of sources such as SRTM, USGS 3DEP/NED, GMTED and ETOPO1; resolution and accuracy vary by region (finer in the US than in many other places).
- Bilinear interpolation between the four nearest pixels, zoom 14 by default (pixel size about 9.6 m x cos(latitude)); `--zoom 15` is finer.
- Tiles are cached in the system temp folder (`gpx-file-fixer-tiles`) or `--cache-dir`.
- `--mode replace` (default) overwrites every elevation and reports the mean and largest difference from the old values; `--mode add` fills only missing values, shifted by the median offset between the recorded values and the terrain model (when 3-150 m) so there is no false step at each join; `--mode strip` removes elevation (no network).
- Works on waypoint-only files (a POI list, a FIT locations file) as well as tracks and routes; `--tracks-only` leaves waypoints alone.
- Offline or blocked: exit code 2 and no output file. Never invent elevations; tell the user the tiles could not be reached.
- Beyond 85 degrees latitude there are no tiles; those points are left unchanged and counted.
- Terrain elevation is ground level: on bridges, in tunnels, on cliffs and in steep narrow terrain it can differ from where the person actually was.

## privacy.py

Default: remove all timestamps, metadata (author, email, links, copyright, keywords, time, creator app) and point extensions (heart rate, cadence, temperature, device data); keep names. Giving any `--strip-*` option removes only what is named; `--keep-times`, `--keep-metadata` and `--keep-extensions` keep one thing from the defaults. `--strip-names` also removes names and descriptions.

**Dates in names.** Removing times also removes the metadata time and dates and times written into names, descriptions and comments (track, route and waypoint names and the file name in the metadata), because those give the time away too. Recognized forms: ISO (`2026-07-18`, `2026-07-18T06:00:00Z`), `2019/08/18`, `18/08/2019`, `08/18/2019`, `18.08.19`, `18-08-2019`, Garmin `03-OCT-10`, `3 Oct 2010`, `Oct 3, 2010`, `October 3rd 2010`, compact `20190818`, and times `16:01:13`, `6:05`, `6:05 pm`, `6pm`, `18h30`. A name that was only a date plus a counter (Garmin's default `03-OCT-10 #2`, desc `02-OCT-10 16:01:13`) is removed entirely; otherwise the rest is kept (`Lunch Ride 18/08/2019` becomes `Lunch Ride`). The report gives the count and up to three before/after examples. Detection is pattern-based: dates spelled out in words ("third of October") or weekday names are not caught, so check the names (or use `--strip-names`).

**Hiding the ends.** `--hide-ends-m N` (on top of the defaults) removes every track and route point within N meters **in a straight line** of the original first point or the original last point. Both ends are checked against both points, so on a loop or an out-and-back (start and end at home) neither new end is within N m of home, however the track winds. Where the track passes near either end again in the middle, those points are removed too and the track is broken into segments there, so no line is drawn through the hidden area. The report gives the straight-line distance actually achieved for the new first and last point. Waypoints within N m of the original start or end (a "Trailhead" pin, a device's waypoint `001` at the first fix) are removed and listed; `--keep-waypoints` keeps them with a warning. Someone who knows N could still estimate the hidden place from where the track now begins and ends; an uneven N (437 rather than 400) makes that harder, and the report says so.

Without `--hide-ends-m` the report warns that, unless the ends were already cut off (for example with `trim.py`), the track still starts and ends exactly where it was recorded. privacy.py cannot tell whether an earlier trim already hid them.

## Exit codes (all scripts)

- 0: done.
- 1: bad arguments, unreadable or empty file, nothing to do, or an output that would overwrite the input.
- 2: elevation tiles could not be downloaded (network).
