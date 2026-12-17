# File formats: what is read, what is written, what can be lost

| Format | Read | Write | Notes |
|---|---|---|---|
| GPX 1.1 | yes | yes (default) | Tracks (with segments), routes, waypoints, metadata, links and extensions are kept. Bounds are recomputed. |
| GPX 1.0 | yes | as GPX 1.1 | Top-level name/author/email/url move into `<metadata>`. `<speed>` and `<course>` do not exist in GPX 1.1 and are dropped **with a note**. Foreign-namespace elements become extensions. |
| KML | yes | yes | `LineString`, `MultiGeometry`, `gx:Track` (with times) and `gx:MultiTrack` become tracks; `Point` placemarks become waypoints; polygons are skipped with a note. Coordinates are `lon,lat[,alt]` (longitude first). If every altitude is 0 (clamped to ground) the file is treated as having no elevation. Written as `gx:Track` when every point has a time, else `LineString`. A point without elevation is written without an altitude (never a fake 0). |
| KMZ | yes | yes | A zip holding `doc.kml` (or the first `.kml`). Images and other files inside are ignored. A KML that unpacks to more than 50 MB, or more than 1 MB at over 100 times its compressed size, is refused as a possible zip bomb. |
| GeoJSON | yes | yes | `LineString` and `MultiLineString` become tracks, `Point`/`MultiPoint` waypoints. Times come from the `coordTimes` property (the convention used by togeojson and others). Written with a `gpx_type` property so routes stay routes on the way back. RFC 7946 positions are `[lon, lat, ele]`. |
| TCX | yes | no | Garmin Training Center. Each `Activity` or `Course` becomes a track and each lap's `Track` a segment. Heart rate and cadence become Garmin `TrackPointExtension` extensions in GPX. Trackpoints without a position (indoor, paused) are skipped with a count. Power (`Watts`) is written as Garmin's PowerExtension (`<gpxpx:PowerInWatts>`, namespace `http://www.garmin.com/xmlschemas/PowerExtension/v1`), so the GPX validates against the GPX 1.1 schema; the report says so because some apps ignore power. `convert.py --power-tag strava` writes a bare `<power>` element instead (read by Strava and some tools, but not valid GPX 1.1, and the report warns). The track name is the sport (`Running`), not the Id, because the Id is the start time. `CoursePoint`s become waypoints. |
| FIT | yes | no | Garmin binary format. See below. |

## FIT details

- Header (12 or 14 bytes) and file CRC-16 are checked; a mismatch is reported but the file is still read. Chained FIT files (several back to back) are read in order.
- `record` messages (global 20) give position (`position_lat/long` in semicircles: degrees = value x 180 / 2^31), `enhanced_altitude` or `altitude` (value / 5 - 500 m), timestamp (seconds since 1989-12-31 00:00 UTC), heart rate, cadence, temperature and power. Power is written as `<gpxpx:PowerInWatts>`, as for TCX.
- Compressed-timestamp record headers are expanded from the last full timestamp (5-bit offset with rollover).
- Big- and little-endian definitions are both supported. Developer (Connect IQ) fields are skipped by their declared size and counted in a note.
- Records with an invalid position (no fix) are skipped and counted. `course_point` messages (global 32) become waypoints with their type (summit, water, left...). `location` messages (global 29: name, `position_lat/long`, `altitude` as value / 5 - 500 m, timestamp), the saved locations in a watch's `Lctns.fit`, become waypoints, so a waypoint-only FIT file can be converted.
- Lap, session, event and device messages are not used.

## Extensions

GPX extensions the scripts cannot interpret (heart rate, power from other vendors, device data) are kept byte-for-byte in GPX output, with their namespaces. GeoJSON and KML outputs cannot hold them: the report says so. `privacy.py` and `simplify.py --strip-extensions` remove them on purpose. When merged files use one prefix for two different namespaces (`gpxtpx` for TrackPointExtension v1 in one file and v2 in another), the output gives the second one its own prefix (`gpxtpx2`), so the file stays valid XML. A file that uses a well-known prefix (`gpxtpx`, `ns3`, `gpxx`, `gpxpx`, `wptx1`, `xsi`) without declaring it is read with the standard namespace and the report says so.

## Damaged files

A GPX that is not well-formed XML (most often a recording cut off when a battery died) is salvaged: every complete `<trkpt>`, `<rtept>` and `<wpt>` is recovered with position, elevation, time and name, with its extensions (heart rate, cadence...), and the report says the file was damaged, how many points were recovered and that file metadata and track names were not. A damaged KML, GeoJSON or TCX file is an error. Errors are always plain messages, never a crash: unknown text encodings, JSON nested too deeply and XML that declares entities in a DOCTYPE (billion-laughs and external-entity tricks) are refused with a clear reason. GeometryCollections nested more than 16 deep are skipped with a note. A FIT file that is shorter than its header says is read up to the cut. When FIT data cannot be decoded past some byte, the note says whether the activity or session summary (written when recording stops) was read before that point: if it was, the activity looks complete and only data after it was lost; if not, the end of the activity may be missing.

## Time

All times are stored and written in UTC (`Z`). Timestamps with offsets (`+02:00`) are converted. Timestamps without a zone are taken as UTC. Fractional seconds are kept to the millisecond.

## Coordinates and the 180th meridian

Distances use the haversine formula on a sphere of radius 6,371,008.8 m (accurate to about 0.5% against the ellipsoid). Longitude differences are wrapped, so a track crossing the 180th meridian is measured correctly, simplified correctly and cropped with a box whose west edge is greater than its east edge. GPX bounds for such a file have `minlon` greater than `maxlon`.

Coordinates are written with 7 decimals by default (about 1 cm); `--precision 5` (about 1 m) or 6 (about 10 cm) makes files smaller.
