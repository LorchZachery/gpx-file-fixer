"""Regression tests for the acceptance-test findings (one class per bug, numbered as in the findings)."""
import math
import os
import struct
import xml.etree.ElementTree as ET

from helpers import TempDirCase, fx, gk, gpx_text, iso, run, run_json, slurp
import clean
import convert
import elevation
import fitbuilder as fb
import info
import merge
import privacy
import reverse
import split

T0 = 1784354400.0  # 2026-07-18T06:00:00Z
GPX_NS = "{http://www.topografix.com/GPX/1/1}"


def offset(lat, lon, north_m, east_m):
    """(lat, lon) moved north_m / east_m meters (small distances)."""
    return (lat + north_m / 111195.0, lon + east_m / (111195.0 * math.cos(math.radians(lat))))


def gpx_doc(trk_pts, wpts=(), trk_name=None, trk_desc=None, meta_name=None):
    """GPX text with one track and waypoints given as (lat, lon, name[, desc])."""
    w = ""
    for x in wpts:
        w += f'<wpt lat="{x[0]}" lon="{x[1]}"><name>{x[2]}</name>' \
             + (f"<desc>{x[3]}</desc>" if len(x) > 3 else "") + "</wpt>"
    head = (f"<name>{trk_name}</name>" if trk_name else "") + (f"<desc>{trk_desc}</desc>" if trk_desc else "")
    pts = "".join(f'<trkpt lat="{p[0]:.7f}" lon="{p[1]:.7f}">'
                  + (f"<time>{iso(p[2])}</time>" if len(p) > 2 and p[2] is not None else "") + "</trkpt>"
                  for p in trk_pts)
    meta = f"<metadata><name>{meta_name}</name></metadata>" if meta_name else ""
    return ('<?xml version="1.0" encoding="UTF-8"?><gpx version="1.1" creator="t" '
            f'xmlns="http://www.topografix.com/GPX/1/1">{meta}{w}<trk>{head}<trkseg>{pts}</trkseg></trk></gpx>')


def straight(n, lat0=46.0, lon0=7.0, step_m=50.0, t0=T0, dt=10.0):
    return [offset(lat0, lon0, i * step_m, 0) + (t0 + i * dt,) for i in range(n)]


# ---------------------------------------------------------------- 1. dates in names


class B01PrivacyDatesInNames(TempDirCase):
    def test_undate_formats(self):
        cases = {
            "03-OCT-10 #2": None, "03-OCT-10": None, "02-OCT-10 16:01:13": None,
            "Lunch Ride 18/08/2019": "Lunch Ride", "Ride 08/18/2019": "Ride", "2019/08/18 Walk": "Walk",
            "Oct 3, 2010 hike": "hike", "Hike October 3rd 2010": "Hike", "3 Oct 2010 loop": "loop",
            "Run 6:05 pm": "Run", "Evening 18:30:12 spin": "Evening spin", "Run_20190818": "Run",
            "Track 2010-10-03T16:01:13Z": "Track", "18.08.19 Velo": "Velo",
        }
        for text, want in cases.items():
            self.assertEqual(privacy._undate(text), want, text)

    def test_non_dates_are_left_alone(self):
        for text in ("Route 66", "ACTIVE LOG #2", "Hut 3", "Mayfield summit", "A1 to Marchway", "Loop 12",
                     "5K tempo", "001"):
            self.assertIsNone(privacy.DATE_RE.search(text), text)

    def test_garmin_default_names_removed_and_reported(self):
        p = self.write("g.gpx", gpx_doc(straight(5), wpts=[(46.0, 7.0, "Lunch Ride 18/08/2019", "02-OCT-10 16:01:13"),
                                                          (46.001, 7.0, "Hut 3")],
                                        trk_name="03-OCT-10 #2", trk_desc="Oct 3, 2010", meta_name="Morning 6:05 AM"))
        out = self.path("o.gpx")
        code, rep, _ = run_json(privacy, p, "-o", out)
        self.assertEqual(code, 0)
        text = slurp(out)
        for leak in ("OCT", "2019", "16:01", "Oct 3", "6:05", "#2"):
            self.assertNotIn(leak, text)
        self.assertIn("<name>Lunch Ride</name>", text)
        self.assertIn("<name>Hut 3</name>", text)
        msg = next(c for c in rep["changes"] if "dates/times" in c)
        self.assertIn("'03-OCT-10 #2' -> removed", msg)
        self.assertIn("'Lunch Ride 18/08/2019' -> 'Lunch Ride'", msg)


# ---------------------------------------------------------------- 2. waypoints at the hidden ends


class B02PrivacyWaypointsNearEnds(TempDirCase):
    def setUp(self):
        super().setUp()
        pts = straight(60)  # 2.95 km north
        home, far = pts[0], pts[-1]
        mid = pts[30]
        self.src = self.write("w.gpx", gpx_doc(pts, wpts=[
            (home[0], home[1], "001"), (*offset(home[0], home[1], 20, 30), "Trailhead"),
            (*offset(far[0], far[1], -50, 0), "Car"), (mid[0], mid[1], "Viewpoint")]))

    def test_waypoints_within_radius_removed_and_counted(self):
        out = self.path("o.gpx")
        code, rep, _ = run_json(privacy, self.src, "--hide-ends-m", "300", "-o", out)
        self.assertEqual(code, 0)
        names = [w.name for w in gk.read_file(out).waypoints]
        self.assertEqual(names, ["Viewpoint"])
        self.assertTrue(any("Removed 3 waypoint(s)" in c and "Trailhead" in c for c in rep["changes"]))

    def test_keep_waypoints_keeps_them_with_a_warning(self):
        out = self.path("o.gpx")
        code, rep, _ = run_json(privacy, self.src, "--hide-ends-m", "300", "--keep-waypoints", "-o", out)
        self.assertEqual(len(gk.read_file(out).waypoints), 4)
        self.assertTrue(any("--keep-waypoints" in w and "Trailhead" in w for w in rep["warnings"]))


# ---------------------------------------------------------------- 3. power namespace


class B03PowerValidGpx11(TempDirCase):
    def assert_extensions_not_in_gpx_namespace(self, path):
        root = ET.parse(path).getroot()
        for ext in root.iter(GPX_NS + "extensions"):
            for child in ext:
                self.assertFalse(child.tag.startswith(GPX_NS) or not child.tag.startswith("{"),
                                 f"{child.tag} in <extensions> must be in a foreign namespace (GPX 1.1 XSD)")

    def test_tcx_and_fit_power_in_garmin_namespace(self):
        for src in ("activity.tcx", "real-elemnt-bolt.fit"):
            out = self.path(src + ".gpx")
            code, rep, _ = run_json(convert, fx(src), "-o", out)
            self.assertEqual(code, 0)
            text = slurp(out)
            self.assertIn("<gpxpx:PowerInWatts>", text)
            self.assertIn(f'xmlns:gpxpx="{gk.PWR}"', text)
            self.assertNotIn("<power>", text)
            self.assert_extensions_not_in_gpx_namespace(out)

    def test_strava_power_is_opt_in_and_flagged(self):
        out = self.path("s.gpx")
        code, rep, _ = run_json(convert, fx("activity.tcx"), "--power-tag", "strava", "-o", out)
        self.assertEqual(code, 0)
        self.assertIn("<power>250</power>", slurp(out))
        self.assertTrue(any("not strictly valid GPX 1.1" in w for w in rep["warnings"]))


# ---------------------------------------------------------------- 4. straight-line radius


class B04HideEndsStraightLine(TempDirCase):
    def test_folded_start_and_loop_end_stay_outside_the_radius(self):
        home = (46.0, 7.0)
        pts, t = [], T0
        # out: a folded path (north 300, east 300, south 300) is 900 m along the track but only 300 m from home
        legs = [(0, 0)] + [(n, 0) for n in range(25, 301, 25)] + [(300, e) for e in range(25, 301, 25)] \
            + [(n, 300) for n in range(275, -1, -25)] + [(0, e) for e in range(325, 1501, 25)]
        # back home on a loop: north of the outward leg, then straight down to the start
        legs += [(n, 1500) for n in range(25, 801, 25)] + [(800, e) for e in range(1475, -1, -25)] \
            + [(n, 0) for n in range(775, 299, -25)]
        legs += [(n, 0) for n in range(275, -1, -25)]
        for n, e in legs:
            pts.append(offset(*home, n, e) + (t,))
            t += 10
        p = self.write("loop.gpx", gpx_doc(pts))
        out = self.path("o.gpx")
        code, rep, _ = run_json(privacy, p, "--hide-ends-m", "500", "-o", out)
        self.assertEqual(code, 0, rep)
        kept = list(gk.read_file(out).all_points())
        hp = gk.Point(*home)
        for q in kept:  # no kept point anywhere within 500 m of home (start and end are both home)
            self.assertGreaterEqual(gk.dist(q, hp), 500)
        self.assertLess(gk.dist(kept[0], hp), 530)
        msg = next(c for c in rep["changes"] if "straight line" in c)
        self.assertIn("a loop", msg)
        self.assertRegex(msg, r"new first point is 5\d\d m")


# ---------------------------------------------------------------- 5. honest warning about untrimmed ends


class B05PrivacyEndsWarningIsConditional(TempDirCase):
    def test_warning_does_not_claim_to_know(self):
        code, rep, _ = run_json(privacy, fx("ride.gpx"), "-o", self.path("o.gpx"))
        w = next(x for x in rep["warnings"] if "hide-ends" in x)
        self.assertTrue(w.startswith("Unless the ends were already cut off"))
        self.assertNotIn("The track still starts", w)


# ---------------------------------------------------------------- 6. split -o


class B06SplitOutputOption(TempDirCase):
    def setUp(self):
        super().setUp()
        self.src = self.write("t.gpx", gpx_text(None, segments=[
            [(46.0, 7.0), (46.001, 7.0)], [(46.01, 7.0), (46.011, 7.0)]]))

    def test_o_sets_folder_stem_and_format(self):
        o = os.path.join(self.tmp, "parts", "ride.kml")
        code, rep, _ = run_json(split, self.src, "--per-segment", "-o", o)
        self.assertEqual(code, 0, rep)
        self.assertEqual(sorted(os.listdir(os.path.join(self.tmp, "parts"))), ["ride-part01.kml", "ride-part02.kml"])

    def test_o_as_folder(self):
        o = os.path.join(self.tmp, "out") + os.sep
        self.assertEqual(run(split, self.src, "--per-segment", "-o", o)[0], 0)
        self.assertEqual(sorted(os.listdir(o)), ["t-part01.gpx", "t-part02.gpx"])

    def test_conflicts_are_errors_and_help_is_honest(self):
        code, _, err = run(split, self.src, "--per-segment", "-o", self.path("a.kml"), "--format", "gpx")
        self.assertEqual(code, 1)
        self.assertIn("choose one", err)
        code, _, err = run(split, self.src, "--per-segment", "-o", self.path("d/a.gpx"), "--output-dir", self.tmp)
        self.assertEqual(code, 1)
        code, out, _ = run(split, "--help")
        self.assertIn("file-name stem", out)
        self.assertNotIn("output file (.gpx", out)


# ---------------------------------------------------------------- 7. multi-point spikes


class B07MultiPointSpikes(TempDirCase):
    def track(self, bad):
        pts = straight(40, step_m=40, dt=5)
        for i, (dn, de) in bad.items():
            lat, lon, t = pts[i]
            pts[i] = offset(lat, lon, dn, de) + (t,)
        return pts

    def test_two_and_three_point_excursions_removed(self):
        for bad in ({10: (2200, 0), 11: (-1700, 0)},           # tester's case: two fixes on opposite sides
                    {20: (0, 3000), 21: (0, 3050), 22: (0, 2900)}):  # three fixes together far away
            p = self.write("s.gpx", gpx_doc(self.track(bad)))
            out = self.path("o.gpx")
            code, rep, _ = run_json(clean, p, "--spikes", "-o", out)
            self.assertEqual(rep["after"]["points"], 40 - len(bad), bad)
            kept = list(gk.read_file(out).all_points())
            self.assertLess(max(gk.dist(a, b) for a, b in zip(kept, kept[1:])), 200)

    def test_switchbacks_are_not_spikes(self):
        # hairpins at walking speed: 30 m legs, 10 s apart, folding back on themselves
        pts, t = [], T0
        for k in range(12):
            for j in range(6):
                e = j * 30 if k % 2 == 0 else (5 - j) * 30
                pts.append(offset(46.0, 7.0, k * 8, e) + (t,))
                t += 10
        p = self.write("z.gpx", gpx_doc(pts))
        for extra in ([], ["--max-speed-kmh", "30"]):
            code, rep, _ = run_json(clean, p, "--spikes", *extra, "-o", self.path("o.gpx"))
            self.assertEqual(rep["after"]["points"], len(pts), extra)
        # a planned route without times: long legs out and back along a ridge are kept
        untimed = [offset(46.0, 7.0, n, 0) for n in (0, 800, 1600, 2400, 1700, 900, 100, 100.5)]
        self.assertEqual(gk.find_spikes([gk.Point(a, b) for a, b in untimed]), [])

    def test_info_suggests_clean_for_a_fast_jump_not_split(self):
        p = self.write("j.gpx", gpx_doc(self.track({10: (2200, 0), 11: (-1700, 0)})))
        code, rep, _ = run_json(info, p)
        fixes = " ".join(rep["files"][0]["fixes"])
        self.assertIn("clean.py", fixes)
        self.assertNotIn("--gap-minutes", fixes)
        self.assertTrue(any("faster than 200 km/h" in i for i in rep["files"][0]["issues"]))


# ---------------------------------------------------------------- 8. merge one-segment overlap


class B08MergeOverlapOneSegment(TempDirCase):
    def test_backwards_time_is_warned(self):
        a = self.write("a.gpx", gpx_doc(straight(10, t0=T0)))
        b = self.write("b.gpx", gpx_doc(straight(10, lon0=7.01, t0=T0 + 30)))
        code, rep, _ = run_json(merge, a, b, "--join", "one-segment", "-o", self.path("o.gpx"))
        self.assertEqual(code, 0)
        self.assertTrue(any("NOT in time order" in w for w in rep["warnings"]))

    def test_no_warning_without_overlap(self):
        a = self.write("a.gpx", gpx_doc(straight(10, t0=T0)))
        b = self.write("b.gpx", gpx_doc(straight(10, lon0=7.01, t0=T0 + 1000)))
        code, rep, _ = run_json(merge, a, b, "--join", "one-segment", "-o", self.path("o.gpx"))
        self.assertFalse(any("NOT in time order" in w for w in rep["warnings"]))


# ---------------------------------------------------------------- 9. FIT locations (waypoint-only)


def fit_locations():
    """A Lctns.fit-like file: file_id, then location messages (global 29) as a Garmin Instinct writes them."""
    body = fb.definition(0, 0, [(0, 1, 0x00)]) + bytes([0, 8])
    body += fb.definition(2, 29, [(253, 4, 0x86), (0, 16, 0x07), (1, 4, 0x85), (2, 4, 0x85), (254, 2, 0x84),
                                  (3, 2, 0x84), (4, 2, 0x84), (5, 2, 0x84)])
    for k, (name, lat, lon, ele) in enumerate((("Greenwich", 51.477256, 0.0000009, 46.0),
                                               ("Händelstraße", 52.386674, 13.287546, None))):
        body += bytes([2]) + struct.pack("<I", 0xFFFFFFFF) + name.encode("utf-8").ljust(16, b"\0")[:16]
        body += struct.pack("<iiHHHH", fb.semi(lat), fb.semi(lon), k, 0x3D4B,
                            fb.alt(ele) if ele is not None else 0xFFFF, 0xFFFF)
    return fb.wrap(body)


class B09FitLocations(TempDirCase):
    def test_locations_become_waypoints(self):
        p = self.write("Lctns.fit", fit_locations())
        d = gk.read_file(p)
        self.assertEqual([w.name for w in d.waypoints], ["Greenwich", "Händelstraße"])
        self.assertAlmostEqual(d.waypoints[0].lat, 51.477256, places=6)
        self.assertEqual(d.waypoints[0].ele, 46.0)
        self.assertIsNone(d.waypoints[1].ele)
        self.assertIsNone(d.waypoints[0].time)  # invalid timestamp 0xFFFFFFFF
        out = self.path("o.gpx")
        code, rep, _ = run_json(convert, p, "-o", out)
        self.assertEqual(code, 0, rep)
        self.assertEqual(len(gk.read_file(out).waypoints), 2)

    def test_elevation_accepts_waypoint_only_files(self):
        p = self.write("Lctns.fit", fit_locations())
        out = self.path("o.gpx")
        code, rep, _ = run_json(elevation, p, "--mode", "strip", "-o", out)
        self.assertEqual(code, 0, rep)
        self.assertTrue(all(w.ele is None for w in gk.read_file(out).waypoints))
        self.assertEqual(run(elevation, p, "--mode", "strip", "--tracks-only", "-o", out)[0], 1)


# ---------------------------------------------------------------- 10. cosmetic


class B10Cosmetic(TempDirCase):
    def test_merge_before_shows_each_input_times(self):
        a = self.write("a.gpx", gpx_doc(straight(3, t0=T0)))
        b = self.write("b.gpx", gpx_doc(straight(3, lon0=7.01, t0=T0 + 3600)))
        code, out, _ = run(merge, a, b, "-o", self.path("o.gpx"))
        row = next(ln for ln in out.splitlines() if ln.startswith("| Start time"))
        self.assertIn(f"{iso(T0)} (a.gpx); {iso(T0 + 3600)} (b.gpx)", row)

    def test_no_negative_zero_delta(self):
        self.assertEqual(gk._delta(100.0, 99.8, "dist"), "")
        self.assertEqual(gk._delta(100.0, 98.0, "dist"), " (-2 m)")
        self.assertEqual(gk._delta(100000, 99990, "bytes"), " (-<1%)")

    def test_whitespace_only_file_message(self):
        p = self.write("w.gpx", "   \n\n  ")
        with self.assertRaises(gk.GpxError) as cm:
            gk.read_file(p)
        self.assertIn("only whitespace", str(cm.exception))
        self.assertNotIn("0 bytes", str(cm.exception))
        with self.assertRaises(gk.GpxError) as cm:
            gk.read_file(self.write("e.gpx", ""))
        self.assertIn("empty (0 bytes)", str(cm.exception))

    def test_reverse_flags_start_and_finish_names(self):
        text = ('<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"><rte>'
                '<rtept lat="46" lon="7"><name>Start</name></rtept><rtept lat="46.01" lon="7"><name>Bridge</name>'
                '</rtept><rtept lat="46.02" lon="7"><name>Arrive at hut</name></rtept></rte></gpx>')
        code, rep, _ = run_json(reverse, self.write("r.gpx", text), "-o", self.path("o.gpx"))
        w = next(x for x in rep["warnings"] if "start or finish" in x)
        self.assertIn("'Start'", w)
        self.assertIn("'Arrive at hut'", w)
        self.assertNotIn("Bridge", w)

    def _fit_with_tail(self, summary):
        pts = [(46.0 + i * 0.0005, 7.0, 500.0, fb.T0 + i) for i in range(5)]
        body = fb.definition(0, 20, [(253, 4, 0x86), (0, 4, 0x85), (1, 4, 0x85), (78, 4, 0x86)])
        for lat, lon, a, t in pts:
            body += bytes([0]) + struct.pack("<IiiI", t, fb.semi(lat), fb.semi(lon), fb.alt(a))
        if summary:  # session message, written when recording stops
            body += fb.definition(1, 18, [(253, 4, 0x86)]) + bytes([1]) + struct.pack("<I", fb.T0 + 5)
        # an undecodable tail: a definition announcing a 200-byte field, then only a few bytes
        body += fb.definition(2, 9999, [(0, 200, 0x0D)]) + bytes([2]) + b"\0" * 10
        return fb.wrap(body)

    def test_fit_tail_after_summary_is_downgraded(self):
        d = gk.read_file(self.write("a.fit", self._fit_with_tail(True)))
        self.assertEqual(d.point_count(), 5)
        self.assertTrue(any("after the activity summary" in n and "looks complete" in n for n in d.notes))
        d = gk.read_file(self.write("b.fit", self._fit_with_tail(False)))
        self.assertTrue(any("ended unexpectedly" in n and "may be missing" in n for n in d.notes))
