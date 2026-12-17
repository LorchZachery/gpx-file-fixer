# Device and app limits

Why a GPX file "won't load", gets cut short, or a route ends early. **Read the status column**: nothing here was checked against a current manufacturer page while writing this skill. Figures marked *unverified* are commonly cited numbers recalled from older spec sheets and manuals; firmware updates change them. Before telling a user "your device holds N points", have them check the device manual or the spec page, or say the number is unverified.

## What usually goes wrong

| Symptom | Likely cause | Fix |
|---|---|---|
| Track shows only the first part | Device keeps a limited number of points per saved track | `simplify.py --max-points N` under the limit (or `--tolerance-m 3` to 10) |
| Route ends early or is refused | Device caps points per route (often far lower than tracks) | Send it as a track (`convert.py --as-track`), or `convert.py --as-route --max-points N` |
| File rejected by an app or website upload | File size limit, or too many points | `simplify.py --tolerance-m 2 --precision 6 --strip-extensions` |
| Two lines, straight jump across the map | File holds several tracks (days, alternates) | `merge.py --join one-segment` or `split.py --per-track` |
| Device ignores the file | Wrong folder, GPX 1.0 file, or unusual extensions | Re-save as GPX 1.1 with `convert.py`; check the manual for the import folder |

On densely recorded tracks (one point every second or few seconds), `--tolerance-m 3` often removes a large share of the points while every removed point stays within 3 m of the new line; the report gives the exact count and the largest deviation. Consumer GPS position error is commonly several meters, so a few meters of tolerance rarely changes the route in a meaningful way.

## Handheld GPS units (unverified)

| Device family | Track points | Routes | Status |
|---|---|---|---|
| Garmin eTrex 10 / 20 / 30 (2011 generation) | Track log about 10,000 points; about 200 saved tracks | About 200 routes, about 250 points per route | unverified |
| Garmin eTrex 22x / 32x | Track log about 10,000 points | About 250 points per route | unverified |
| Garmin GPSMAP 62 / 64 series | Track log about 10,000 points; about 200 saved tracks | About 200 routes, about 250 points per route | unverified |
| Garmin GPSMAP 65 / 66 / 67 series | Track log about 10,000 points | About 250 points per route | unverified |
| Older Garmin units (GPSMAP 60, eTrex Legend / Vista series) | Active log about 10,000 points; saved tracks reported truncated to about 500 points each | About 50 routes; points per route around 125 to 250 depending on model | unverified |

A rule of thumb that appears in many forum answers, also **unverified**: keep tracks under 10,000 points and routes under 250 points for older Garmin handhelds, and under 500 track points if a very old unit still truncates saved tracks.

## Bike computers and watches (unverified)

No reliable per-model numbers are included here. Garmin Edge, Wahoo ELEMNT, Hammerhead, Coros, Suunto and Polar devices generally accept long courses, but some older models are reported to slow down or truncate very large course files. If a course fails to load: simplify to a few thousand points (`simplify.py --max-points 5000`) and re-try.

## Apps and websites (unverified)

| Service | What is commonly reported | Status |
|---|---|---|
| Strava upload | Upload files must be under about 25 MB | unverified |
| Garmin Connect, Komoot, AllTrails, Ride with GPS, Gaia GPS, CalTopo | Size and point limits exist but are not documented consistently | unverified |

If an upload fails with a size error, run `info.py` to see the point count and file size, then `simplify.py` and compare the new size in the report.

## How to find the real limit for a device

1. Search the manufacturer's spec page for "track log", "saved tracks", "routes" and "points per route".
2. Check the owner's manual section on tracks and routes.
3. Test: load a file with a known point count (`simplify.py --max-points 1000`, then 5000, then 10000) and see which one the device shows completely.

Tell the user which of these you did. Never state a device limit as fact unless it was checked.
