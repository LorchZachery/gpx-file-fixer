"""Edge cases: empty, single point, no elevation, no time, antimeridian, damaged XML, huge files."""
import os
import subprocess
import sys
import time
import unittest

from helpers import SCRIPTS, TempDirCase, fx, gk, gpx_text, iso, run, run_json
import clean
import convert
import elevation
import info
import merge
import privacy
import reverse
import simplify
import split
import trim

OPS = [(simplify, ["--tolerance-m", "5"]), (reverse, []), (clean, []), (convert, []), (privacy, []),
       (trim, ["--cut-start-km", "0.001"]), (merge, []), (elevation, ["--mode", "strip"])]


class EmptyAndBroken(TempDirCase):
    def test_every_script_rejects_an_empty_file(self):
        for mod, extra in OPS + [(split, ["--per-track"]), (info, [])]:
            code, out, err = run(mod, fx("empty.gpx"), *extra, "-o" if mod not in (info, split) else "--json",
                                 *([self.path("o.gpx")] if mod not in (info, split) else []))
            self.assertEqual(code, 1, mod.__name__)
            self.assertIn("empty", err + out, mod.__name__)

    def test_waypoints_only(self):
        p = self.write("w.gpx", '<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1">'
                                '<wpt lat="1" lon="2"><name>Only</name></wpt></gpx>')
        code, _, err = run(simplify, p, "--tolerance-m", "1", "-o", self.path("o.gpx"))
        self.assertEqual(code, 1)
        self.assertIn("waypoint(s) only", err)
        code, rep, _ = run_json(info, p)
        self.assertEqual(code, 0)
        self.assertEqual(rep["files"][0]["stats"]["waypoints"], 1)
        out = self.path("o.kml")
        code, rep, _ = run_json(convert, p, "-o", out)
        self.assertEqual(code, 0)
        self.assertEqual(gk.read_file(out).waypoints[0].name, "Only")

    def test_truncated_gpx_is_salvaged_and_reported(self):
        out = self.path("o.gpx")
        code, rep, _ = run_json(convert, fx("truncated.gpx"), "-o", out)
        self.assertEqual(code, 0)
        self.assertEqual(rep["after"]["points"], 3)
        self.assertTrue(any("not valid XML" in w for w in rep["warnings"]))
        self.assertEqual(gk.read_file(out).lines[0].segments[0][2].ele, 1002)
        code, rep, _ = run_json(info, fx("truncated.gpx"))
        self.assertIn("damaged", " ".join(rep["files"][0]["issues"]))

    def test_broken_xml_without_points(self):
        p = self.write("b.gpx", '<gpx version="1.1"><trk><trkseg><trkpt lat="1"')
        with self.assertRaises(gk.GpxError):
            gk.read_file(p)
        with self.assertRaises(gk.GpxError):
            gk.read_file(fx("notgpx.xml"))
        p = self.write("b.kml", "<kml><Document><Placemark>")
        with self.assertRaises(gk.GpxError):
            gk.read_file(p)

    def test_out_of_range_coordinates_skipped_and_reported(self):
        p = self.write("c.gpx", gpx_text([(46, -121.5), (95, -121.5), (46.001, -121.5), (46.002, "abc")]))
        d = gk.read_file(p)
        self.assertEqual(d.point_count(), 2)
        self.assertTrue(any("Skipped 2 point(s)" in n for n in d.notes))

    def test_prefixed_gpx_namespace(self):
        p = self.write("p.gpx", '<g:gpx version="1.1" creator="t" xmlns:g="http://www.topografix.com/GPX/1/1">'
                                '<g:trk><g:trkseg><g:trkpt lat="1" lon="2"><g:ele>5</g:ele></g:trkpt>'
                                '<g:trkpt lat="1.001" lon="2"/></g:trkseg></g:trk></g:gpx>')
        d = gk.read_file(p)
        self.assertEqual(d.point_count(), 2)
        self.assertNotIn("g:", gk.to_gpx(d))

    def test_empty_segments_dropped_with_note(self):
        p = self.write("e.gpx", gpx_text(None, segments=[[], [(1, 2), (1.001, 2)], []]))
        d = gk.read_file(p)
        self.assertEqual(len(d.lines[0].segments), 1)
        self.assertTrue(any("empty track segment" in n for n in d.notes))


class SinglePoint(TempDirCase):
    def test_operations_on_one_point(self):
        p = fx("single.gpx")
        code, rep, _ = run_json(info, p)
        self.assertIn("Only one point", " ".join(rep["files"][0]["issues"]))
        for mod, extra in [(simplify, ["--max-points", "2"]), (reverse, []), (clean, []), (convert, []),
                           (privacy, [])]:
            code, rep, _ = run_json(mod, p, *extra, "-o", self.path("o.gpx"))
            self.assertEqual(code, 0, mod.__name__)
            self.assertEqual(rep["after"]["points"], 1, mod.__name__)
        code, _, err = run(split, p, "--at-point", "1", "--output-dir", self.tmp)
        self.assertEqual(code, 1)
        self.assertIn("single part", err)
        code, _, _ = run(trim, p, "--cut-start-km", "0.1", "-o", self.path("o.gpx"))
        self.assertEqual(code, 1)


class NoElevationNoTime(TempDirCase):
    def test_stats_and_ops(self):
        p = self.write("n.gpx", gpx_text([(46 + i * 0.001, -121.5) for i in range(20)]))
        s = gk.stats(gk.read_file(p))
        self.assertEqual((s["ele_points"], s["time_points"], s["gain_m"], s["start"]), (0, 0, 0, None))
        code, _, err = run(split, p, "--at-highest", "--output-dir", self.tmp)
        self.assertEqual(code, 1)
        self.assertIn("elevation", err)
        code, _, err = run(split, p, "--gap-minutes", "5", "--output-dir", self.tmp)
        self.assertEqual(code, 1)
        code, rep, _ = run_json(reverse, p, "-o", self.path("r.gpx"))
        self.assertEqual(code, 0)
        code, rep, _ = run_json(split, p, "--every-km", "1", "--output-dir", self.tmp)
        self.assertEqual(len(rep["parts"]), 3)


class Antimeridian(TempDirCase):
    def test_distance_bounds_and_ops(self):
        d = gk.read_file(fx("dateline.gpx"))
        s = gk.stats(d)
        self.assertAlmostEqual(s["distance_m"], 2129, delta=2)
        self.assertTrue(s["crosses_antimeridian"])
        self.assertEqual((s["bounds"]["minlon"], s["bounds"]["maxlon"]), (179.99, -179.99))
        r = simplify.simplify(d, 1.0)
        self.assertEqual(r["after"], 2)  # straight line across 180: not a 40,000 km detour
        self.assertLess(r["max_deviation_m"], 1)
        out = self.path("o.gpx")
        run(reverse, fx("dateline.gpx"), "-o", out)
        self.assertAlmostEqual(gk.stats(gk.read_file(out))["distance_m"], 2129, delta=2)
        run(trim, fx("dateline.gpx"), "--cut-start-km", "0.9", "-o", out)
        first = list(gk.read_file(out).all_points())[0]
        self.assertTrue(first.lon > 179.99 or first.lon < -179.99, first.lon)
        self.assertIn('minlon="179.99" maxlat="-16.8" maxlon="-179.99"', gk.to_gpx(gk.read_file(fx("dateline.gpx"))))

    def test_interpolation_wraps(self):
        a, b = gk.Point(0, 179.9), gk.Point(0, -179.9)
        m = gk.interpolate(a, b, 0.5)
        self.assertAlmostEqual(abs(m.lon), 180.0, places=6)
        q = gk.interpolate(a, b, 0.75)
        self.assertAlmostEqual(q.lon, -179.95, places=6)


class WaypointsAlwaysKept(TempDirCase):
    def test_every_operation(self):
        for mod, extra in OPS:
            if mod is elevation:
                continue
            code, rep, _ = run_json(mod, fx("ride.gpx"), *extra, "-o", self.path("o.gpx"))
            self.assertEqual(code, 0, mod.__name__)
            self.assertEqual(rep["after"]["waypoints"], 2, mod.__name__)


class HugeFile(TempDirCase):
    N = 100_000

    def setUp(self):
        super().setUp()
        t0 = 1784354400
        rows = []
        for i in range(self.N):
            lat = 46 + i * 0.00005
            lon = -121.5 + 0.0003 * ((i // 50) % 2) + 0.000002 * (i % 7)
            rows.append(f'<trkpt lat="{lat:.7f}" lon="{lon:.7f}"><ele>{1000 + (i % 400) * 0.5:.1f}</ele>'
                        f"<time>{iso(t0 + i)}</time></trkpt>")
        self.big = self.write("big.gpx", '<?xml version="1.0"?><gpx version="1.1" creator="t" '
                              'xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
                              + "\n".join(rows) + "</trkseg></trk></gpx>")

    def test_read_stats_write_under_a_few_seconds(self):
        t = time.time()
        d = gk.read_file(self.big)
        s = gk.stats(d)
        gk.write_file(d, self.path("o.gpx"))
        elapsed = time.time() - t
        self.assertEqual(s["points"], self.N)
        self.assertLess(elapsed, 8.0, f"read+stats+write took {elapsed:.1f} s")

    def test_simplify_100k_points(self):
        d = gk.read_file(self.big)
        t = time.time()
        r = simplify.simplify(d, 2.0)
        elapsed = time.time() - t
        self.assertLess(r["after"], self.N // 10)
        self.assertLessEqual(r["max_deviation_m"], 2.0)
        self.assertLess(elapsed, 8.0, f"simplify took {elapsed:.1f} s")
        d = gk.read_file(self.big)
        t = time.time()
        r = simplify.simplify(d, None, 500)
        self.assertEqual(r["after"], 500)
        self.assertLess(time.time() - t, 8.0)


class StandaloneScripts(unittest.TestCase):
    """Each script runs as its own process with --help (imports resolve from any working directory)."""

    def test_help_and_version(self):
        names = sorted(f for f in os.listdir(SCRIPTS) if f.endswith(".py") and f != "gpxkit.py")
        self.assertEqual(names, ["clean.py", "convert.py", "elevation.py", "find_files.py", "info.py", "merge.py",
                                 "privacy.py", "reverse.py", "simplify.py", "split.py", "trim.py"])
        for name in names:
            r = subprocess.run([sys.executable, os.path.join(SCRIPTS, name), "--help"],
                               capture_output=True, text=True, cwd=os.path.expanduser("~"))
            self.assertEqual(r.returncode, 0, name + r.stderr)
            self.assertIn("--json", r.stdout, name)
            self.assertIn("Examples", r.stdout, name)
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "info.py"), "--version"],
                           capture_output=True, text=True)
        self.assertIn(gk.VERSION, r.stdout)

    def test_bad_arguments_exit_1(self):
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "simplify.py"), fx("ride.gpx"), "--bogus"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)


if __name__ == "__main__":
    unittest.main()
