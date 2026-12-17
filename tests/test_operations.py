"""Every operation script, through its CLI and its functions."""
import os
import unittest
import urllib.error

from helpers import TempDirCase, fx, gk, gpx_text, iso, run, run_json, slurp
import clean
import convert
import elevation
import info
import merge
import privacy
import reverse
import simplify
import split
import tiles
import trim

T0 = 1784354400.0  # 2026-07-18T06:00:00Z


def line_points(n, lat0=46.0, lon0=-121.5, step=0.0002, t0=T0, dt=10, ele0=1000.0, dele=1.0, wiggle=0.0):
    pts = []
    for i in range(n):
        lon = lon0 + (wiggle if i % 2 else 0.0)
        pts.append((round(lat0 + i * step, 7), round(lon, 7), ele0 + i * dele, iso(t0 + i * dt) if t0 else None))
    return pts


class Info(TempDirCase):
    def test_clean_file(self):
        code, rep, _ = run_json(info, fx("route.gpx"))
        self.assertEqual(code, 0)
        s = rep["files"][0]["stats"]
        self.assertEqual((s["routes"], s["points"]), (1, 6))
        self.assertTrue(any("No elevation" in i for i in rep["files"][0]["issues"]))

    def test_detects_problems(self):
        pts = line_points(50)
        pts[20] = (pts[20][0] + 0.05, pts[20][1], pts[20][2], pts[20][3])  # 5.5 km spike, 10 s apart
        seg2 = line_points(10, lat0=46.2, t0=T0 + 7200)
        p = self.write("bad.gpx", gpx_text(None, segments=[pts, seg2]))
        code, rep, _ = run_json(info, p)
        f = rep["files"][0]
        self.assertEqual(f["stats"]["spikes"], 1)
        text = " ".join(f["issues"])
        self.assertIn("Multiple lines detected", text)
        self.assertIn("spike", text)
        self.assertTrue(any("clean.py" in x for x in f["fixes"]))
        self.assertTrue(any("merge.py" in x or "split.py" in x for x in f["fixes"]))

    def test_markdown_and_unreadable_file(self):
        code, out, _ = run(info, fx("ride.gpx"), fx("empty.gpx"))
        self.assertEqual(code, 0)
        self.assertIn("| Distance |", out)
        self.assertIn("Could not read", out)
        code, _, _ = run(info, fx("empty.gpx"))
        self.assertEqual(code, 1)


class Merge(TempDirCase):
    def setUp(self):
        super().setUp()
        self.a = self.write("a.gpx", gpx_text(line_points(10), "Day 1"))
        self.b = self.write("b.gpx", gpx_text(line_points(10, lat0=46.002, t0=T0 + 3600), "Day 2"))

    def test_time_order_and_segments(self):
        out = self.path("m.gpx")
        code, rep, _ = run_json(merge, self.b, self.a, "-o", out)  # given out of order
        self.assertEqual(code, 0)
        d = gk.read_file(out)
        self.assertEqual(len(d.lines), 1)
        self.assertEqual([len(s) for s in d.lines[0].segments], [10, 10])
        self.assertLess(d.lines[0].segments[0][0].time, d.lines[0].segments[1][0].time)
        self.assertEqual(rep["before"]["points"], 20)
        self.assertEqual(rep["after"]["points"], 20)
        self.assertIn("by start time", " ".join(rep["changes"]))

    def test_one_segment_drops_duplicate_junction(self):
        c = self.write("c.gpx", gpx_text(line_points(5, lat0=46.0018, t0=T0 + 90), "Next"))
        out = self.path("m.gpx")
        code, rep, _ = run_json(merge, self.a, c, "--join", "one-segment", "-o", out)
        d = gk.read_file(out)
        self.assertEqual(len(d.lines[0].segments), 1)
        self.assertEqual(d.point_count(), 14)  # shared end/start point counted once
        self.assertIn("duplicate point", " ".join(rep["changes"]))

    def test_overlap_warning_and_tracks_layout(self):
        c = self.write("c.gpx", gpx_text(line_points(10, t0=T0 + 30), "Second device"))
        out = self.path("m.gpx")
        code, rep, _ = run_json(merge, self.a, c, "--join", "tracks", "-o", out)
        self.assertTrue(any("overlap" in w for w in rep["warnings"]))
        self.assertEqual(len(gk.read_file(out).lines), 2)

    def test_given_order_without_times_and_mixed_formats(self):
        out = self.path("m.gpx")
        code, rep, _ = run_json(merge, fx("route.gpx"), fx("track.kml"), fx("sample.fit"), "-o", out)
        self.assertEqual(code, 0)
        self.assertIn("order given", " ".join(rep["changes"]))
        d = gk.read_file(out)
        self.assertEqual(d.point_count(), 6 + 7 + 6)
        self.assertEqual(len(d.waypoints), 2)
        self.assertEqual(d.lines[0].kind, "trk")
        code, _, err = run(merge, fx("route.gpx"), fx("track.kml"), "--order", "time", "-o", out)
        self.assertEqual(code, 1)
        self.assertIn("timestamps", err)

    def test_routes_merge_into_route(self):
        out = self.path("m.gpx")
        run(merge, fx("route.gpx"), fx("route.gpx"), "-o", out)
        d = gk.read_file(out)
        self.assertEqual([ln.kind for ln in d.lines], ["rte"])
        self.assertEqual(len(d.waypoints), 0)

    def test_single_file_combines_its_tracks(self):
        out = self.path("m.gpx")
        run(merge, fx("ride.gpx"), "--join", "one-segment", "-o", out)
        d = gk.read_file(out)
        self.assertEqual(len(d.lines[0].segments), 1)
        self.assertEqual(d.point_count(), 10)  # same place but 30 min apart: not a duplicate
        self.assertEqual(len(d.waypoints), 2)


class Split(TempDirCase):
    def test_by_day_with_tz(self):
        day1 = line_points(10, t0=gk.parse_time("2026-07-18T22:00:00-06:00"))
        day2 = line_points(10, lat0=46.01, t0=gk.parse_time("2026-07-19T08:00:00-06:00"))
        p = self.write("trip.gpx", gpx_text(day1 + day2))
        code, rep, _ = run_json(split, p, "--by-day", "--tz", "America/Denver", "--output-dir", self.tmp)
        self.assertEqual(code, 0, rep)
        self.assertEqual([x["points"] for x in rep["parts"]], [10, 10])
        self.assertTrue(rep["parts"][0]["file"].endswith("trip-2026-07-18.gpx"))
        # in UTC both halves fall on 2026-07-19 -> nothing to split
        code, _, err = run(split, p, "--by-day", "--utc-offset", "0", "--output-dir", self.tmp)
        self.assertEqual(code, 1)

    def test_by_day_default_offset_from_longitude(self):
        day1 = line_points(5, t0=gk.parse_time("2026-07-18T20:00:00-08:00"))
        day2 = line_points(5, lat0=46.01, t0=gk.parse_time("2026-07-19T07:00:00-08:00"))
        p = self.write("trip.gpx", gpx_text(day1 + day2))
        code, rep, _ = run_json(split, p, "--by-day", "--output-dir", self.tmp)
        self.assertEqual(len(rep["parts"]), 2)
        self.assertIn("estimated from longitude", " ".join(rep["changes"]))

    def test_gap(self):
        p = self.write("g.gpx", gpx_text(line_points(10) + line_points(10, lat0=46.01, t0=T0 + 3600)))
        code, rep, _ = run_json(split, p, "--gap-minutes", "30", "--output-dir", self.tmp)
        self.assertEqual([x["points"] for x in rep["parts"]], [10, 10])

    def test_every_km_shares_split_points(self):
        p = self.write("k.gpx", gpx_text(line_points(101, t0=None)))  # 100 steps of ~22 m = 2.2 km
        code, rep, _ = run_json(split, p, "--every-km", "1", "--output-dir", self.tmp)
        self.assertEqual(len(rep["parts"]), 3)
        total = sum(x["distance_m"] for x in rep["parts"])
        self.assertAlmostEqual(total, gk.stats(gk.read_file(p))["distance_m"], delta=0.5)

    def test_at_waypoint_and_waypoint_assignment(self):
        out_and_back = line_points(21, t0=None)
        out_and_back = out_and_back + out_and_back[-2::-1]
        text = gpx_text(out_and_back).replace(
            "<trk>", '<wpt lat="46.004" lon="-121.5"><name>Summit</name></wpt>'
                     '<wpt lat="46.0" lon="-121.5"><name>Trailhead</name></wpt><trk>')
        p = self.write("ob.gpx", text)
        code, rep, _ = run_json(split, p, "--at-waypoint", "summit", "--output-dir", self.tmp)
        self.assertEqual(code, 0, rep)
        self.assertEqual([x["points"] for x in rep["parts"]], [21, 21])
        a = gk.read_file(rep["parts"][0]["file"])
        self.assertEqual(a.lines[0].segments[0][-1].lat, 46.004)
        self.assertEqual(sorted(w.name for w in a.waypoints), ["Summit", "Trailhead"])
        code, _, err = run(split, p, "--at-waypoint", "nowhere", "--output-dir", self.tmp)
        self.assertEqual(code, 1)
        self.assertIn("Summit", err)

    def test_at_highest_point_and_index(self):
        pts = line_points(11, t0=None) + [(46.002 - i * 0.0002, -121.5, 1010 - i, None) for i in range(1, 11)]
        p = self.write("h.gpx", gpx_text(pts))
        code, rep, _ = run_json(split, p, "--at-highest", "--output-dir", self.tmp)
        self.assertEqual([x["points"] for x in rep["parts"]], [11, 11])
        code, rep, _ = run_json(split, p, "--at-point", "5,15", "--single-file", "-o", self.path("one.gpx"))
        d = gk.read_file(self.path("one.gpx"))
        self.assertEqual([ln.point_count() if hasattr(ln, "point_count") else sum(map(len, ln.segments))
                          for ln in d.lines], [5, 11, 7])

    def test_per_track_and_no_time(self):
        p = self.copy("track.kml")
        code, rep, _ = run_json(split, p, "--per-track", "--output-dir", self.tmp)
        self.assertEqual([x["points"] for x in rep["parts"]], [3, 4])
        code, _, err = run(split, p, "--by-day")
        self.assertEqual(code, 1)
        self.assertIn("no timestamps", err)

    def test_requires_one_kind(self):
        code, _, _ = run(split, fx("ride.gpx"), "--by-day", "--per-track")
        self.assertEqual(code, 1)


class Trim(TempDirCase):
    def test_cut_start_and_end_interpolates(self):
        p = self.write("t.gpx", gpx_text(line_points(101)))
        before = gk.stats(gk.read_file(p))["distance_m"]
        out = self.path("o.gpx")
        code, rep, _ = run_json(trim, p, "--cut-start-km", "0.5", "--cut-end-km", "0.3", "-o", out)
        self.assertEqual(code, 0)
        after = gk.stats(gk.read_file(out))["distance_m"]
        self.assertAlmostEqual(before - after, 800, delta=0.5)
        d = gk.read_file(out)
        first = d.lines[0].segments[0][0]
        self.assertIsNotNone(first.time)
        self.assertIsNotNone(first.ele)

    def test_cut_too_much(self):
        code, _, err = run(trim, fx("route.gpx"), "--cut-start-km", "5", "-o", self.path("o.gpx"))
        self.assertEqual(code, 1)
        self.assertIn("whole", err)

    def test_time_window(self):
        p = self.write("t.gpx", gpx_text(line_points(60)))
        out = self.path("o.gpx")
        run(trim, p, "--after", iso(T0 + 100), "--before", "2026-07-18T00:05:00-06:00", "-o", out)
        d = gk.read_file(out)
        ts = [q.time for q in d.all_points()]
        self.assertEqual((min(ts), max(ts)), (T0 + 100, T0 + 300))
        code, _, _ = run(trim, fx("route.gpx"), "--after", iso(T0), "-o", out)
        self.assertEqual(code, 1)

    def test_bbox_breaks_segments(self):
        pts = [(46.0, -121.5 + i * 0.001, None, None) for i in range(10)]
        pts[4] = (46.5, pts[4][1], None, None)  # leaves the box once
        p = self.write("b.gpx", gpx_text(pts))
        out = self.path("o.gpx")
        run(trim, p, "--bbox", "45.9,-121.6,46.1,-121.4", "-o", out)
        d = gk.read_file(out)
        self.assertEqual([len(s) for s in d.lines[0].segments], [4, 5])

    def test_bbox_across_antimeridian(self):
        out = self.path("o.gpx")
        run(trim, fx("dateline.gpx"), "--bbox=-17,179.994,-16,-179.996", "-o", out)
        d = gk.read_file(out)
        self.assertEqual([q.lon for q in d.all_points()], [179.995, 179.999, -179.999])

    def test_keep_points(self):
        out = self.path("o.gpx")
        run(trim, fx("ride.gpx"), "--keep-points", "3:8", "-o", out)
        d = gk.read_file(out)
        self.assertEqual([len(s) for s in d.lines[0].segments], [4, 2])
        self.assertEqual(len(d.waypoints), 2)


class Reverse(TempDirCase):
    def test_mirror_times(self):
        out = self.path("r.gpx")
        code, rep, _ = run_json(reverse, fx("ride.gpx"), "-o", out)
        a, b = gk.read_file(fx("ride.gpx")), gk.read_file(out)
        pa, pb = list(a.all_points()), list(b.all_points())
        self.assertEqual([(q.lat, q.lon) for q in pa][::-1], [(q.lat, q.lon) for q in pb])
        ts = [q.time for q in pb]
        self.assertEqual(ts, sorted(ts))
        self.assertEqual((ts[0], ts[-1]), (pa[0].time, pa[-1].time))
        self.assertEqual([len(s) for s in b.lines[0].segments], [4, 6])
        self.assertEqual(gk.stats(b)["times_out_of_order"], 0)
        self.assertAlmostEqual(rep["before"]["distance_m"], rep["after"]["distance_m"], delta=0.1)
        self.assertAlmostEqual(rep["before"]["gain_m"], rep["after"]["loss_m"], delta=0.1)

    def test_strip_and_keep(self):
        out = self.path("r.gpx")
        run(reverse, fx("ride.gpx"), "--times", "strip", "-o", out)
        self.assertEqual(gk.stats(gk.read_file(out))["time_points"], 0)
        run(reverse, fx("ride.gpx"), "--times", "keep", "-o", out)
        self.assertGreater(gk.stats(gk.read_file(out))["times_out_of_order"], 0)

    def test_route_and_multiple_lines(self):
        out = self.path("r.gpx")
        run(reverse, fx("track.kml"), "-o", out)
        d = gk.read_file(out)
        self.assertEqual([ln.name for ln in d.lines], ["Two parts", "Ridge line"])
        self.assertEqual(d.lines[1].segments[0][0].ele, 1200)


class Simplify(TempDirCase):
    def test_tolerance_bounds_deviation(self):
        pts = line_points(500, wiggle=0.00002, t0=None)  # ~1.5 m zigzag on a straight line
        p = self.write("z.gpx", gpx_text(pts))
        out = self.path("o.gpx")
        code, rep, _ = run_json(simplify, p, "--tolerance-m", "3", "-o", out)
        self.assertEqual(code, 0)
        self.assertEqual(rep["after"]["points"], 2)
        self.assertLessEqual(rep["max_deviation_m"], 3)
        self.assertEqual(rep["removed_points"], 498)
        code, rep, _ = run_json(simplify, p, "--tolerance-m", "1", "-o", out)
        self.assertEqual(rep["after"]["points"], 500)  # nothing can go within 1 m

    def test_max_points(self):
        d = gk.read_file(fx("sample.fit"))  # six points on one meridian: two are enough
        r = simplify.simplify(d, None, 4)
        self.assertEqual((r["before"], r["after"], r["max_deviation_m"]), (6, 2, 0))
        p = self.write("w.gpx", gpx_text(line_points(50, wiggle=0.0001)))
        code, rep, _ = run_json(simplify, p, "--max-points", "5", "-o", self.path("o.gpx"))
        self.assertEqual(rep["after"]["points"], 5)
        self.assertGreater(rep["max_deviation_m"], 0)

    def test_named_route_points_and_segment_ends_kept(self):
        d = gk.read_file(fx("route.gpx"))
        simplify.simplify(d, 1000)
        self.assertEqual([q.name for q in d.all_points()], ["Start", "Turn left", "Finish"])
        d = gk.read_file(fx("ride.gpx"))
        r = simplify.simplify(d, None, 2)
        self.assertEqual(r["after"], 4)  # two segments, two ends each

    def test_deviation_is_exact_for_known_shape(self):
        # a triangle bump: the apex is 111 m off the base line
        pts = [(46.0, -121.5, None, None), (46.001, -121.49, None, None), (46.0, -121.48, None, None)]
        d = gk.read_file(self.write("t.gpx", gpx_text(pts)))
        r = simplify.simplify(d, None, 2)
        self.assertAlmostEqual(r["max_deviation_m"], 111.2, delta=0.5)

    def test_strip_extensions_and_precision_shrink_file(self):
        out = self.path("o.gpx")
        code, rep, _ = run_json(simplify, fx("ride.gpx"), "--tolerance-m", "0", "--strip-extensions",
                                "--precision", "5", "-o", out)
        self.assertLess(rep["after"]["file_bytes"], rep["before"]["file_bytes"])
        self.assertEqual(gk.stats(gk.read_file(out))["points_with_extensions"], 0)

    def test_needs_an_option(self):
        self.assertEqual(run(simplify, fx("ride.gpx"))[0], 1)


class Clean(TempDirCase):
    def test_spikes_with_time(self):
        pts = line_points(30)
        pts[10] = (pts[10][0], pts[10][1] + 0.01, pts[10][2], pts[10][3])  # 770 m out and back in 10 s
        pts[20] = (pts[20][0], pts[20][1], pts[20][2] + 400, pts[20][3])  # elevation spike
        p = self.write("s.gpx", gpx_text(pts))
        out = self.path("o.gpx")
        code, rep, _ = run_json(clean, p, "--spikes", "-o", out)
        self.assertEqual(rep["after"]["points"], 29)
        d = gk.read_file(out)
        self.assertEqual(gk.stats(d)["spikes"], 0)
        eles = [q.ele for q in d.all_points()]
        self.assertLess(max(eles), 1100)
        self.assertIn("Removed 1 GPS spike", " ".join(rep["changes"]))
        self.assertIn("Smoothed 1 elevation", " ".join(rep["changes"]))

    def test_spike_without_time_keeps_the_ends(self):
        pts = line_points(30, t0=None)
        pts[0] = (pts[0][0] - 0.02, pts[0][1], None, None)  # long first leg: normal in a planned route
        pts[15] = (pts[15][0], pts[15][1] - 0.02, None, None)  # a real out-and-back needle
        p = self.write("s.gpx", gpx_text(pts))
        out = self.path("o.gpx")
        code, rep, _ = run_json(clean, p, "-o", out)
        self.assertEqual(rep["after"]["points"], 29)
        self.assertAlmostEqual(list(gk.read_file(out).all_points())[0].lat, pts[0][0])

    def test_bad_first_fix_with_time_is_removed(self):
        pts = line_points(30)
        pts[0] = (pts[0][0] - 0.02, pts[0][1], pts[0][2], pts[0][3])  # 2.2 km in 10 s
        p = self.write("s.gpx", gpx_text(pts))
        code, rep, _ = run_json(clean, p, "-o", self.path("o.gpx"))
        self.assertEqual(rep["after"]["points"], 29)

    def test_fast_straight_travel_is_not_a_spike(self):
        pts = line_points(20, step=0.01, dt=10)  # 1.1 km every 10 s, straight: a plane, not a spike
        p = self.write("f.gpx", gpx_text(pts))
        code, rep, _ = run_json(clean, p, "-o", self.path("o.gpx"))
        self.assertEqual(rep["after"]["points"], 20)

    def test_duplicates(self):
        pts = line_points(10)
        pts.insert(5, pts[4])
        pts.insert(5, pts[4])
        p = self.write("d.gpx", gpx_text(pts))
        code, rep, _ = run_json(clean, p, "--duplicates", "-o", self.path("o.gpx"))
        self.assertEqual((rep["before"]["points"], rep["after"]["points"]), (12, 10))

    def test_pauses(self):
        moving = line_points(10)
        stop = [(moving[-1][0] + 0.00001 * (i % 3), moving[-1][1], 1009, iso(T0 + 100 + i * 10)) for i in range(30)]
        after = line_points(10, lat0=moving[-1][0] + 0.0002, t0=T0 + 400)
        p = self.write("p.gpx", gpx_text(moving + stop + after))
        code, rep, _ = run_json(clean, p, "--pauses", "-o", self.path("o.gpx"))
        removed = rep["before"]["points"] - rep["after"]["points"]
        self.assertGreaterEqual(removed, 25)
        self.assertEqual(rep["before"]["start"], rep["after"]["start"])
        self.assertEqual(rep["before"]["end"], rep["after"]["end"])
        code, rep, _ = run_json(clean, fx("route.gpx"), "--pauses", "-o", self.path("o2.gpx"))
        self.assertTrue(any("No timestamps" in w for w in rep["warnings"]))


class Convert(TempDirCase):
    def test_formats(self):
        for src, ext in (("ride.gpx", ".geojson"), ("ride.gpx", ".kml"), ("ride.gpx", ".kmz"),
                         ("sample.fit", ".gpx"), ("activity.tcx", ".gpx"), ("track.kml", ".gpx"),
                         ("track.geojson", ".gpx"), ("old10.gpx", ".gpx")):
            out = self.path("o" + ext)
            code, rep, _ = run_json(convert, fx(src), "-o", out)
            self.assertEqual(code, 0, (src, ext))
            self.assertEqual(gk.read_file(out).point_count(), gk.read_file(fx(src)).point_count(), (src, ext))

    def test_default_output_name(self):
        p = self.copy("track.kml")
        code, rep, _ = run_json(convert, p)
        self.assertEqual(rep["outputs"], [p[:-4] + ".gpx"])
        code, rep, _ = run_json(convert, p, "--to", "geojson")
        self.assertTrue(rep["outputs"][0].endswith(".geojson"))

    def test_route_track(self):
        out = self.path("o.gpx")
        run(convert, fx("ride.gpx"), "--as-route", "-o", out)
        d = gk.read_file(out)
        self.assertEqual([ln.kind for ln in d.lines], ["rte", "rte"])
        self.assertEqual(d.lines[0].name, "Morning ride (part 1)")
        run(convert, fx("route.gpx"), "--as-track", "-o", out)
        d = gk.read_file(out)
        self.assertEqual([ln.kind for ln in d.lines], ["trk"])
        self.assertEqual(d.lines[0].segments[0][3].name, "Turn left")

    def test_long_route_warning_and_max_points(self):
        p = self.write("long.gpx", gpx_text(line_points(400, wiggle=0.0003, t0=None)))
        code, rep, _ = run_json(convert, p, "--as-route", "-o", self.path("o.gpx"))
        self.assertTrue(any("250" in w for w in rep["warnings"]))
        code, rep, _ = run_json(convert, p, "--as-route", "--max-points", "250", "-o", self.path("o.gpx"))
        self.assertEqual(rep["after"]["points"], 250)
        self.assertFalse(any("more than 250" in w for w in rep["warnings"]))

    def test_cannot_write_fit_and_refuses_to_overwrite_input(self):
        self.assertEqual(run(convert, fx("ride.gpx"), "-o", self.path("x.fit"))[0], 1)
        p = self.copy("ride.gpx")
        code, _, err = run(convert, p, "-o", p)
        self.assertEqual(code, 1)
        self.assertIn("overwrite", err)
        self.assertEqual(run(convert, p, "-o", p, "--overwrite-input")[0], 0)


class Elevation(TempDirCase):
    def setUp(self):
        super().setUp()
        self.fake = tiles.FakeTiles()
        self.orig = elevation.fetch_url
        elevation.fetch_url = self.fake

    def tearDown(self):
        elevation.fetch_url = self.orig
        super().tearDown()

    def test_add_to_file_without_elevation(self):
        out = self.path("o.gpx")
        code, rep, _ = run_json(elevation, fx("clamped.kml"), "--mode", "add", "--cache-dir", self.path("c"), "-o", out)
        self.assertEqual(code, 0, rep)
        d = gk.read_file(out)
        for q in d.all_points():
            self.assertAlmostEqual(q.ele, tiles.expected(q.lat, q.lon), delta=0.06)
        self.assertEqual(rep["after"]["ele_points"], 3)
        self.assertGreater(self.fake.calls, 0)

    def test_add_keeps_existing_replace_overwrites_and_reports_difference(self):
        pts = [(46.0, -121.5, 5.0, None), (46.001, -121.5, None, None)]
        p = self.write("m.gpx", gpx_text(pts))
        out = self.path("o.gpx")
        run(elevation, p, "--mode", "add", "--cache-dir", self.path("c"), "-o", out)
        d = list(gk.read_file(out).all_points())
        self.assertEqual(d[0].ele, 5.0)
        self.assertAlmostEqual(d[1].ele, tiles.expected(46.001, -121.5), delta=0.06)
        code, rep, _ = run_json(elevation, p, "--cache-dir", self.path("c"), "-o", out)
        self.assertAlmostEqual(rep["difference_m"]["max_abs"], tiles.expected(46.0, -121.5) - 5, delta=0.1)

    def test_add_aligns_filled_points_with_barometric_offset(self):
        # recorded (barometric) values sit 37 m above the terrain model; filling the gap with raw
        # terrain values used to add a 37 m false step and false climbing at each join
        coords = [(46.0 + i * 0.0005, -121.5) for i in range(8)]
        pts = [(la, lo, (round(tiles.expected(la, lo) + 37.0, 1) if i < 4 else None), None)
               for i, (la, lo) in enumerate(coords)]
        p = self.write("baro.gpx", gpx_text(pts))
        out = self.path("o.gpx")
        code, rep, _ = run_json(elevation, p, "--mode", "add", "--cache-dir", self.path("c"), "-o", out)
        self.assertEqual(code, 0, rep)
        self.assertAlmostEqual(rep["fill_offset_m"], 37.0, delta=0.2)
        for q, (la, lo) in zip(list(gk.read_file(out).all_points())[4:], coords[4:]):
            self.assertAlmostEqual(q.ele, tiles.expected(la, lo) + 37.0, delta=0.2)
        self.assertIn("shifted", " ".join(rep["changes"]))

    def test_tile_cache_and_waypoints(self):
        cache = self.path("c")
        run(elevation, fx("ride.gpx"), "--cache-dir", cache, "-o", self.path("a.gpx"))
        first = self.fake.calls
        code, rep, _ = run_json(elevation, fx("ride.gpx"), "--cache-dir", cache, "-o", self.path("b.gpx"))
        self.assertEqual(self.fake.calls, first)  # second run served from the disk cache
        self.assertIn("0 downloaded", " ".join(rep["changes"]))
        d = gk.read_file(self.path("b.gpx"))
        self.assertAlmostEqual(d.waypoints[1].ele, tiles.expected(46.01, -121.5), delta=0.06)
        code, rep, _ = run_json(elevation, fx("ride.gpx"), "--cache-dir", cache, "--tracks-only",
                                "-o", self.path("c.gpx"))
        self.assertEqual(gk.read_file(self.path("c.gpx")).waypoints[0].ele, 1000)

    def test_strip(self):
        out = self.path("o.gpx")
        code, rep, _ = run_json(elevation, fx("ride.gpx"), "--mode", "strip", "-o", out)
        self.assertEqual(rep["after"]["ele_points"], 0)
        self.assertEqual(self.fake.calls, 0)
        self.assertTrue(all(w.ele is None for w in gk.read_file(out).waypoints))

    def test_offline_exits_2_and_writes_nothing(self):
        def offline(url, timeout=30):
            raise urllib.error.URLError("no network")
        elevation.fetch_url = offline
        out = self.path("o.gpx")
        code, _, err = run(elevation, fx("route.gpx"), "--cache-dir", self.path("empty-cache"), "-o", out)
        self.assertEqual(code, 2)
        self.assertIn("network", err)
        self.assertFalse(os.path.exists(out))

    def test_png_decoder_all_filters(self):
        rows = [bytearray((x * 7 + y * 13) % 256 for x in range(30)) for y in range(10)]
        decoded, bpp = elevation.png_rows(tiles.encode_png(rows))
        self.assertEqual(bpp, 3)
        self.assertEqual([bytes(r) for r in decoded], [bytes(r) for r in rows])

    def test_polar_points_skipped(self):
        t = elevation.Terrain(14, self.path("c"), fetch=self.fake)
        self.assertIsNone(t.elevation(89.0, 0.0))


class Privacy(TempDirCase):
    def test_default_strips_times_metadata_extensions(self):
        out = self.path("o.gpx")
        code, rep, _ = run_json(privacy, fx("ride.gpx"), "-o", out)
        text = slurp(out)
        for gone in ("<time>", "Example Rider", "example.com", "gpxtpx", "Test Device"):
            self.assertNotIn(gone, text)
        self.assertIn("<name>Morning ride</name>", text)
        self.assertEqual(rep["after"]["points"], 10)
        self.assertTrue(any("hide-ends" in w for w in rep["warnings"]))

    def test_names_and_hide_ends(self):
        p = self.write("h.gpx", gpx_text(line_points(101)))
        out = self.path("o.gpx")
        code, rep, _ = run_json(privacy, p, "--strip-names", "--hide-ends-m", "300", "-o", out)
        # straight-line radius: the first kept point is the first one at least 300 m out (points are 22 m apart)
        cut = rep["before"]["distance_m"] - rep["after"]["distance_m"]
        self.assertGreaterEqual(cut, 600)
        self.assertLess(cut, 600 + 2 * 23)
        self.assertNotIn("<name>", slurp(out))
        self.assertEqual(rep["after"]["time_points"], rep["after"]["points"])  # only names were asked for


if __name__ == "__main__":
    unittest.main()
