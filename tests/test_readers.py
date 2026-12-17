"""Every input format: GPX 1.0/1.1, KML, KMZ, GeoJSON, TCX, FIT."""
import struct
import unittest
import zipfile

from helpers import TempDirCase, fx, gk, slurp
import fitbuilder


class Gpx11(unittest.TestCase):
    def setUp(self):
        self.doc = gk.read_file(fx("ride.gpx"))

    def test_structure(self):
        d = self.doc
        self.assertEqual(d.source_format, "GPX 1.1")
        self.assertEqual(d.creator, "Test Device 1000")
        self.assertEqual(len(d.lines), 1)
        self.assertEqual([len(s) for s in d.lines[0].segments], [6, 4])
        self.assertEqual([w.name for w in d.waypoints], ["Start", "Cafe"])
        self.assertEqual(d.waypoints[0].fields["sym"], "Flag")
        self.assertEqual(d.lines[0].fields["type"], "cycling")
        self.assertEqual(d.name, "Morning ride")

    def test_point_values(self):
        p = self.doc.lines[0].segments[0][0]
        self.assertEqual((p.lat, p.lon, p.ele), (46.0, -121.5, 1000.0))
        self.assertEqual(gk.format_time(p.time), "2026-07-18T06:00:00Z")

    def test_extensions_kept_verbatim(self):
        p = self.doc.lines[0].segments[0][0]
        self.assertEqual(len(p.ext), 1)
        self.assertTrue(p.ext[0].tag.endswith("TrackPointExtension"))
        self.assertEqual(self.doc.nsmap.get(gk.TPX), "gpxtpx")

    def test_metadata_kept_bounds_dropped(self):
        tags = [gk._local(e.tag) for e in self.doc.metadata]
        self.assertEqual(tags, ["name", "desc", "author", "link", "time"])


class Gpx10(unittest.TestCase):
    def setUp(self):
        self.doc = gk.read_file(fx("old10.gpx"))

    def test_routes_tracks_and_waypoints(self):
        d = self.doc
        self.assertEqual(d.source_format, "GPX 1.0")
        self.assertEqual([ln.kind for ln in d.lines], ["rte", "trk"])
        self.assertEqual(len(d.lines[0].segments[0]), 2)
        self.assertEqual(d.lines[0].segments[0][0].name, "A")
        self.assertEqual(d.lines[1].fields["number"], "1")
        self.assertEqual(d.waypoints[0].name, "Hut")
        self.assertEqual(d.waypoints[0].links[0].get("href"), "https://example.org/hut")

    def test_metadata_converted_to_11(self):
        tags = [gk._local(e.tag) for e in self.doc.metadata]
        self.assertEqual(tags, ["name", "author", "link", "time"])
        out = gk.to_gpx(self.doc)
        self.assertIn('<email id="someone" domain="example.org"/>', out)
        self.assertIn('<link href="https://example.org/"><text>Home</text></link>', out)

    def test_time_zones_and_fractions(self):
        pts = self.doc.lines[1].segments[0]
        self.assertEqual(gk.format_time(pts[1].time), "2004-05-01T08:01:00Z")
        self.assertEqual(gk.format_time(pts[2].time), "2004-05-01T10:02:30.500Z")

    def test_speed_and_course_reported_not_silently_dropped(self):
        notes = " ".join(self.doc.notes)
        self.assertIn("2 <speed>", notes)
        self.assertIn("1 <course>", notes)


class Kml(TempDirCase):
    def test_linestring_point_polygon_multigeometry(self):
        d = gk.read_file(fx("track.kml"))
        self.assertEqual(d.source_format, "KML")
        self.assertEqual(d.name, "KML test")
        self.assertEqual([ln.name for ln in d.lines], ["Ridge line", "Two parts"])
        first = d.lines[0].segments[0]
        self.assertEqual(len(first), 3)
        self.assertEqual((first[2].lat, first[2].lon, first[2].ele), (46.02, -121.49, 1200.0))  # "lon, lat" spacing
        self.assertEqual(len(d.lines[1].segments), 2)
        self.assertIsNone(d.lines[1].segments[0][0].ele)
        self.assertEqual(d.waypoints[0].name, "Summit")
        self.assertTrue(any("polygon" in n for n in d.notes))

    def test_clamped_zero_altitudes_mean_no_elevation(self):
        d = gk.read_file(fx("clamped.kml"))
        self.assertTrue(all(p.ele is None for p in d.all_points()))
        self.assertTrue(any("clamped" in n for n in d.notes))

    def test_gx_track_with_times(self):
        d = gk.read_file(fx("gxtrack.kml"))
        seg = d.lines[0].segments[0]
        self.assertEqual(len(seg), 3)
        self.assertEqual(seg[2].time - seg[0].time, 20)
        self.assertEqual(seg[1].ele, 1002)

    def test_kmz(self):
        p = self.path("t.kmz")
        with zipfile.ZipFile(p, "w") as z:
            z.write(fx("track.kml"), "doc.kml")
            z.writestr("files/icon.png", b"\x89PNG")
        d = gk.read_file(p)
        self.assertEqual(d.source_format, "KMZ")
        self.assertEqual(d.point_count(), 7)

    def test_kmz_without_kml(self):
        p = self.path("bad.kmz")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("readme.txt", "x")
        with self.assertRaises(gk.GpxError):
            gk.read_file(p)


class GeoJson(unittest.TestCase):
    def test_features(self):
        d = gk.read_file(fx("track.geojson"))
        self.assertEqual(d.source_format, "GeoJSON")
        self.assertEqual(d.name, "GeoJSON test")
        walk, split = d.lines
        self.assertEqual(len(walk.segments[0]), 3)
        self.assertEqual(walk.segments[0][1].ele, 1005)
        self.assertEqual(walk.segments[0][2].time - walk.segments[0][0].time, 120)
        self.assertEqual(len(split.segments), 2)
        self.assertEqual(d.waypoints[0].fields["desc"], "Nice")
        self.assertTrue(any("Polygon" in n for n in d.notes))

    def test_bare_geometry(self):
        doc = gk.Doc()
        gk.read_geojson(b'{"type":"LineString","coordinates":[[1,2],[3,4]]}', doc)
        self.assertEqual(doc.point_count(), 2)
        self.assertEqual((doc.lines[0].segments[0][0].lat, doc.lines[0].segments[0][0].lon), (2, 1))

    def test_invalid_json(self):
        with self.assertRaises(gk.GpxError):
            gk.read_geojson(b'{"type": ', gk.Doc())


class Tcx(unittest.TestCase):
    def test_activity(self):
        d = gk.read_file(fx("activity.tcx"))
        self.assertEqual(d.source_format, "TCX")
        line = d.lines[0]
        self.assertEqual(line.fields["type"], "Running")
        self.assertEqual([len(s) for s in line.segments], [2, 1])  # one segment per lap track
        p = line.segments[0][1]
        hr = {gk._local(c.tag): c.text for c in p.ext[0]}
        self.assertEqual(hr, {"hr": "133", "cad": "88"})
        notes = " ".join(d.notes)
        self.assertIn("1 TCX trackpoint(s) without a position", notes)
        self.assertIn("Power", notes)

    def test_course_points_become_waypoints(self):
        d = gk.read_file(fx("course.tcx"))
        self.assertEqual(d.lines[0].name, "Hill loop")
        self.assertEqual(d.waypoints[0].name, "Top")
        self.assertEqual(d.waypoints[0].fields["type"], "Summit")


class Fit(TempDirCase):
    def test_fixture_is_current_and_crc_valid(self):
        data = slurp(fx("sample.fit"), True)
        self.assertEqual(data, fitbuilder.build_sample())
        self.assertEqual(gk.fit_crc(data[:12]), struct.unpack_from("<H", data, 12)[0])  # header CRC
        self.assertEqual(gk.fit_crc(data[:-2]), struct.unpack_from("<H", data, len(data) - 2)[0])
        self.assertEqual(gk.fit_crc(data), 0)  # CRC over data + CRC is zero

    def test_crc_known_value(self):
        # header of a 14-byte FIT header with known CRC computed independently by the SDK algorithm
        self.assertEqual(gk.fit_crc(b""), 0)
        self.assertEqual(gk.fit_crc(b"123456789"), 0xBB3D)  # CRC-16/ARC check value

    def test_records(self):
        d = gk.read_file(fx("sample.fit"))
        self.assertEqual(d.source_format, "FIT")
        seg = d.lines[0].segments[0]
        self.assertEqual(len(seg), 6)  # the record without a position is skipped
        for p, (lat, lon, ele, t) in zip(seg, fitbuilder.SAMPLE_POINTS):
            self.assertAlmostEqual(p.lat, lat, places=6)
            self.assertAlmostEqual(p.lon, lon, places=6)
            self.assertAlmostEqual(p.ele, ele, places=1)
            self.assertEqual(p.time, t + gk.FIT_EPOCH)  # incl. compressed timestamps and rollover
        hr = {gk._local(c.tag): c.text for c in seg[0].ext[0]}
        self.assertEqual(hr["hr"], "120")
        self.assertEqual(d.waypoints[0].name, "Top")
        self.assertEqual(d.waypoints[0].fields["type"], "summit")
        notes = " ".join(d.notes)
        self.assertIn("without a position", notes)
        self.assertIn("developer", notes)
        self.assertNotIn("CRC", notes)

    def test_bad_crc_is_reported(self):
        data = bytearray(fitbuilder.build_sample())
        data[-3] ^= 0xFF  # flip a byte in the last data message (course point name)
        p = self.write("bad.fit", bytes(data))
        d = gk.read_file(p)
        self.assertTrue(any("CRC" in n for n in d.notes))
        self.assertEqual(d.point_count(), 6)

    def test_truncated_fit_reads_what_is_there(self):
        data = fitbuilder.build_sample()
        p = self.write("cut.fit", data[:len(data) // 2])
        d = gk.read_file(p)
        self.assertGreater(d.point_count(), 0)
        self.assertTrue(any("cut off" in n or "ended unexpectedly" in n for n in d.notes))

    def test_chained_fit_files(self):
        a = fitbuilder.build_track([(46.0, -121.5, 1000, fitbuilder.T0), (46.001, -121.5, 1001, fitbuilder.T0 + 1)])
        b = fitbuilder.build_track([(46.002, -121.5, 1002, fitbuilder.T0 + 2)])
        d = gk.read_file(self.write("chain.fit", a + b))
        self.assertEqual(d.point_count(), 3)

    def test_not_fit(self):
        with self.assertRaises(gk.GpxError):
            gk.read_fit(b"\x0e\x10" + b"\0" * 20, gk.Doc())


class Detection(TempDirCase):
    def test_content_wins_over_extension(self):
        p = self.write("actually-gpx.txt", slurp(fx("route.gpx")))
        self.assertEqual(gk.read_file(p).source_format, "GPX 1.1")
        p = self.write("activity.dat", fitbuilder.build_sample())
        self.assertEqual(gk.read_file(p).source_format, "FIT")

    def test_bom(self):
        p = self.write("bom.gpx", b"\xef\xbb\xbf" + slurp(fx("route.gpx"), True))
        self.assertEqual(gk.read_file(p).point_count(), 6)


class TimeParsing(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(gk.parse_time("1970-01-01T00:00:00Z"), 0)
        self.assertEqual(gk.parse_time("1970-01-01T01:00:00+01:00"), 0)
        self.assertEqual(gk.parse_time("1970-01-01T00:00:00-0130"), 5400)
        self.assertEqual(gk.parse_time("1970-01-01 00:00:01.25"), 1.25)
        self.assertIsNone(gk.parse_time("yesterday"))
        self.assertIsNone(gk.parse_time("2026-13-40T00:00:00Z"))
        self.assertEqual(gk.format_time(1.25), "1970-01-01T00:00:01.250Z")
        self.assertEqual(gk.format_time(1.9999), "1970-01-01T00:00:02Z")
        self.assertEqual(gk.format_time(0), "1970-01-01T00:00:00Z")
        self.assertEqual(gk.format_time(0.5), "1970-01-01T00:00:00.500Z")


class Geometry(unittest.TestCase):
    def test_one_degree_latitude(self):
        self.assertAlmostEqual(gk.haversine_m(0, 0, 1, 0), 111195.08, delta=1)

    def test_antimeridian_distance(self):
        self.assertAlmostEqual(gk.haversine_m(0, 179.999, 0, -179.999), 222.4, delta=0.5)

    def test_gain_loss_hysteresis(self):
        self.assertEqual(gk.gain_loss([100, 102, 99, 103, 110, 104, 100], 5), (10, 10))
        self.assertEqual(gk.gain_loss([None, 100, None, 120], 5), (20, 0))


if __name__ == "__main__":
    unittest.main()
