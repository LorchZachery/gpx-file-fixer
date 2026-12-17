"""Writers: GPX 1.1 (valid, ordered, extensions kept), GeoJSON, KML, KMZ, and round trips."""
import json
import unittest
import xml.etree.ElementTree as ET
import zipfile

from helpers import TempDirCase, fx, gk, slurp

NS = {"g": gk.GPX11, "tpx": gk.TPX}


def same_points(test, a, b, places=6, ele=True, time=True):
    pa, pb = list(a.all_points()), list(b.all_points())
    test.assertEqual(len(pa), len(pb))
    for x, y in zip(pa, pb):
        test.assertAlmostEqual(x.lat, y.lat, places=places)
        test.assertAlmostEqual(x.lon, y.lon, places=places)
        if ele:
            if x.ele is None:
                test.assertIsNone(y.ele)
            else:
                test.assertAlmostEqual(x.ele, y.ele, places=2)
        if time:
            test.assertEqual(x.time, y.time)


class GpxWriter(TempDirCase):
    def roundtrip(self, fixture):
        a = gk.read_file(fx(fixture))
        out = self.path("out.gpx")
        gk.write_file(a, out)
        return a, gk.read_file(out), out

    def test_gpx11_roundtrip_keeps_everything(self):
        a, b, out = self.roundtrip("ride.gpx")
        same_points(self, a, b)
        self.assertEqual([len(s) for s in b.lines[0].segments], [6, 4])
        self.assertEqual([w.name for w in b.waypoints], ["Start", "Cafe"])
        self.assertEqual(b.creator, "Test Device 1000")
        root = ET.parse(out).getroot()
        hr = root.findall(".//g:trkpt/g:extensions/tpx:TrackPointExtension/tpx:hr", NS)
        self.assertEqual([h.text for h in hr], ["120", "125"])
        self.assertIsNotNone(root.find("g:metadata/g:author/g:email", NS))
        bounds = root.find("g:metadata/g:bounds", NS)
        self.assertEqual(bounds.get("minlat"), "46")  # recomputed, not the bogus 0/1 from the input
        self.assertEqual(bounds.get("maxlon"), "-121.491")

    def test_metadata_child_order_follows_schema(self):
        _, _, out = self.roundtrip("ride.gpx")
        meta = ET.parse(out).getroot().find("g:metadata", NS)
        tags = [gk._local(c.tag) for c in meta]
        self.assertEqual(tags, ["name", "desc", "author", "link", "time", "bounds"])

    def test_wpt_child_order(self):
        p = gk.Point(1, 2, 3, 0, {"sym": "Flag", "name": "N", "desc": "D", "type": "T"},
                     [gk.make_link("https://x.example")])
        d = gk.Doc()
        d.waypoints.append(p)
        root = ET.fromstring(gk.to_gpx(d))
        tags = [gk._local(c.tag) for c in root.find("g:wpt", NS)]
        self.assertEqual(tags, ["ele", "time", "name", "desc", "link", "sym", "type"])

    def test_gpx10_upgraded_to_11(self):
        a, b, out = self.roundtrip("old10.gpx")
        text = slurp(out)
        self.assertIn('version="1.1"', text)
        self.assertNotIn("<speed>", text)
        self.assertEqual(b.source_format, "GPX 1.1")
        self.assertEqual([ln.kind for ln in b.lines], ["rte", "trk"])
        same_points(self, a, b)

    def test_unknown_extension_namespace_preserved(self):
        src = ('<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1" '
               'xmlns:abc="urn:example:abc"><trk><trkseg><trkpt lat="1" lon="2"><extensions>'
               '<abc:power units="W">250</abc:power></extensions></trkpt></trkseg></trk>'
               '<extensions><abc:device>X</abc:device></extensions></gpx>')
        d = gk.read_file(self.write("x.gpx", src))
        out = gk.to_gpx(d)
        self.assertIn('xmlns:abc="urn:example:abc"', out)
        self.assertIn('<abc:power units="W">250</abc:power>', out)
        self.assertIn("<abc:device>X</abc:device>", out)
        ET.fromstring(out)

    def test_escaping(self):
        d = gk.Doc()
        d.lines.append(gk.Line("trk", [[gk.Point(1, 2)]], {"name": 'A & B <"c">'}))
        root = ET.fromstring(gk.to_gpx(d))
        self.assertEqual(root.find("g:trk/g:name", NS).text, 'A & B <"c">')

    def test_precision(self):
        d = gk.Doc()
        d.lines.append(gk.Line("trk", [[gk.Point(46.123456789, -121.000001234), gk.Point(0.00001, 1e-9)]]))
        out = gk.to_gpx(d, precision=5)
        self.assertIn('lat="46.12346" lon="-121"', out)
        self.assertIn('lat="0.00001" lon="0"', out)  # never exponent notation
        self.assertNotRegex(out, r"\d[eE][-+]")


class OtherWriters(TempDirCase):
    def test_geojson_roundtrip(self):
        a = gk.read_file(fx("ride.gpx"))
        out = self.path("r.geojson")
        lost = gk.write_file(a, out)
        self.assertTrue(any("Extensions" in x for x in lost))
        obj = json.loads(slurp(out))
        self.assertEqual(obj["features"][0]["geometry"]["type"], "MultiLineString")
        b = gk.read_file(out)
        same_points(self, a, b)
        self.assertEqual([w.name for w in b.waypoints], ["Start", "Cafe"])

    def test_geojson_route_stays_route(self):
        a = gk.read_file(fx("route.gpx"))
        out = self.path("r.geojson")
        gk.write_file(a, out)
        b = gk.read_file(out)
        self.assertEqual(b.lines[0].kind, "rte")
        self.assertEqual(b.lines[0].name, "Planned loop")

    def test_kml_roundtrip_untimed(self):
        a = gk.read_file(fx("route.gpx"))
        out = self.path("r.kml")
        gk.write_file(a, out)
        b = gk.read_file(out)
        same_points(self, a, b, time=False)

    def test_kml_roundtrip_timed_uses_gx_track(self):
        a = gk.read_file(fx("ride.gpx"))
        out = self.path("r.kml")
        gk.write_file(a, out)
        text = slurp(out)
        self.assertIn("<gx:MultiTrack>", text)
        b = gk.read_file(out)
        same_points(self, a, b)
        self.assertEqual(len(b.lines[0].segments), 2)

    def test_kmz(self):
        a = gk.read_file(fx("ride.gpx"))
        out = self.path("r.kmz")
        gk.write_file(a, out)
        self.assertEqual(zipfile.ZipFile(out).namelist(), ["doc.kml"])
        same_points(self, a, gk.read_file(out))

    def test_cannot_write_fit(self):
        with self.assertRaises(gk.GpxError):
            gk.write_file(gk.read_file(fx("route.gpx")), self.path("x.fit"))

    def test_fit_tcx_to_gpx_keeps_heart_rate(self):
        for name in ("sample.fit", "activity.tcx"):
            a = gk.read_file(fx(name))
            out = self.path(name + ".gpx")
            gk.write_file(a, out)
            root = ET.parse(out).getroot()
            self.assertTrue(root.findall(".//tpx:hr", NS), name)
            same_points(self, a, gk.read_file(out))


if __name__ == "__main__":
    unittest.main()
