"""Regression tests for the independent review (one class per finding, numbered as in the review)."""
import csv
import json
import math
import os
import unittest
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone

from helpers import TempDirCase, fx, gk, gpx_text, iso, run, run_json, slurp
import clean
import convert
import merge
import privacy
import reverse
import simplify
import split
import trim  # noqa: F401  (imported by privacy)

T0 = 1784354400.0  # 2026-07-18T06:00:00Z
TPX2 = "http://www.garmin.com/xmlschemas/TrackPointExtension/v2"


def hr_gpx(uri, prefix, lat0, t0, n=3, hr=120, declare=True, name="HR"):
    decl = f' xmlns:{prefix}="{uri}"' if declare else ""
    pts = "".join(
        f'<trkpt lat="{lat0 + i * 0.001}" lon="7.0"><time>{iso(t0 + 10 * i)}</time><extensions>'
        f"<{prefix}:TrackPointExtension><{prefix}:hr>{hr + i}</{prefix}:hr></{prefix}:TrackPointExtension>"
        "</extensions></trkpt>" for i in range(n))
    return (f'<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"{decl}>'
            f"<trk><name>{name}</name><trkseg>{pts}</trkseg></trk></gpx>")


class F01PrivacyDefaultsStayOn(TempDirCase):
    def test_hide_ends_does_not_disable_scrubbing(self):
        p = self.write("r.gpx", slurp(fx("ride.gpx")))
        out = self.path("o.gpx")
        code, rep, _ = run_json(privacy, p, "--hide-ends-m", "100", "-o", out)
        self.assertEqual(code, 0, rep)
        text = slurp(out)
        for gone in ("<time>", "Example Rider", "gpxtpx", "Test Device"):
            self.assertNotIn(gone, text)
        self.assertLess(rep["after"]["distance_m"], rep["before"]["distance_m"] - 150)

    def test_keep_flags_narrow_the_defaults(self):
        out = self.path("o.gpx")
        run(privacy, fx("ride.gpx"), "--keep-times", "-o", out)
        text = slurp(out)
        self.assertIn("<time>2026-07-18T06:00:00Z</time>", text)
        self.assertNotIn("gpxtpx", text)
        self.assertNotIn("Example Rider", text)
        self.assertEqual(run(privacy, fx("ride.gpx"), "--keep-times", "--strip-times", "-o", out)[0], 1)


class F02PrivacyLeaks(TempDirCase):
    def test_tcx_activity_name_has_no_start_time(self):
        d = gk.read_file(fx("activity.tcx"))
        self.assertEqual(d.lines[0].name, "Running")
        out = self.path("o.gpx")
        run(privacy, fx("activity.tcx"), "-o", out)
        self.assertNotIn("2026", slurp(out))

    def test_strip_times_removes_metadata_time_and_dates_in_names(self):
        src = slurp(fx("ride.gpx")).replace("<name>Morning ride</name>\n    <type>",
                                            "<name>Ride 2026-07-18T06:00:00Z</name>\n    <type>")
        src = src.replace("<desc>Two segments", "<desc>2026-07-18 Two segments")
        p = self.write("d.gpx", src)
        out = self.path("o.gpx")
        code, rep, _ = run_json(privacy, p, "--strip-times", "-o", out)
        text = slurp(out)
        self.assertNotIn("2026", text)
        self.assertIn("<name>Ride</name>", text)
        self.assertIn("Example Rider", text)  # only times were asked for
        self.assertIn("dates/times from 2 name(s)", " ".join(rep["changes"]))


class F03UniqueNamespacePrefixes(TempDirCase):
    def test_merge_v1_v2_fit_tcx_reparses_and_keeps_extensions(self):
        a = self.write("a.gpx", hr_gpx(TPX2, "gpxtpx", 46.0, T0))
        b = self.write("b.gpx", hr_gpx(gk.TPX, "gpxtpx", 46.01, T0 + 100))
        c = self.write("c.gpx", hr_gpx(gk.TPX, "ns3", 46.02, T0 + 200))
        out = self.path("m.gpx")
        code, rep, _ = run_json(merge, a, b, c, fx("sample.fit"), fx("activity.tcx"), "-o", out)
        self.assertEqual(code, 0, rep)
        root = ET.parse(out).getroot()  # raised "duplicate attribute" before the fix
        v2 = root.findall(f".//{{{TPX2}}}hr")
        v1 = root.findall(f".//{{{gk.TPX}}}hr")
        self.assertEqual(len(v2), 3)
        self.assertEqual(len(v1), 3 + 3 + 3 + 2)  # b, c, FIT, TCX

    def test_generated_prefixes_are_unique(self):
        d = gk.Doc()
        p = gk.Point(1, 2)
        p.ext = [ET.Element("{urn:a}x"), ET.Element("{urn:b}y"), ET.Element("{urn:c}z")]
        d.lines.append(gk.Line("trk", [[p]]))
        d.nsmap = {"urn:a": "ns2", "urn:b": "ns2", "urn:c": "xsi"}  # colliding and reserved prefixes
        text = gk.to_gpx(d)
        root = ET.fromstring(text)
        ext = root.find(".//{http://www.topografix.com/GPX/1/1}extensions")
        self.assertEqual([c.tag for c in ext], ["{urn:a}x", "{urn:b}y", "{urn:c}z"])


class F04SpikesKeepPlannedRoutes(TempDirCase):
    def planned(self):
        pts = [(46.0, 7.0, None, None)]
        pts += [(46.0135 + i * 0.0003, 7.0 + 0.0001 * (i % 3), None, None) for i in range(60)]
        pts.append((pts[-1][0] + 0.02, 7.0, None, None))  # long last leg
        return pts

    def test_untimed_track_keeps_long_first_and_last_legs(self):
        p = self.write("planned.gpx", gpx_text(self.planned()))
        code, rep, _ = run_json(clean, p, "-o", self.path("o.gpx"))
        self.assertEqual(rep["after"]["points"], rep["before"]["points"])
        self.assertEqual(rep["after"]["distance_m"], rep["before"]["distance_m"])
        self.assertEqual(gk.stats(gk.read_file(p))["spikes"], 0)

    def test_route_points_and_named_points_never_removed(self):
        rte = "".join(f'<rtept lat="{46 + i * 0.0001}" lon="{7.05 if i == 10 else 7.0}"/>' for i in range(20))
        p = self.write("r.gpx", '<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1">'
                                f"<rte>{rte}</rte></gpx>")
        code, rep, _ = run_json(clean, p, "--spikes", "-o", self.path("o.gpx"))
        self.assertEqual(rep["after"]["points"], 20)
        text = gpx_text([(46 + i * 0.0001, 7.05 if i == 10 else 7.0, None, iso(T0 + i)) for i in range(20)])
        p = self.write("n.gpx", text.replace('lon="7.05"></trkpt>', 'lon="7.05"><name>Viewpoint</name></trkpt>')
                       .replace('lon="7.05"><time>', 'lon="7.05"><time>'))
        d = gk.read_file(p)
        d.lines[0].segments[0][10].fields = {"name": "Viewpoint"}
        gk.write_file(d, p)
        code, rep, _ = run_json(clean, p, "--spikes", "-o", self.path("o2.gpx"))
        self.assertEqual(rep["after"]["points"], 20)


class F05NoFakeZeroElevation(TempDirCase):
    def mixed(self):
        pts = [(46.0 + i * 0.001, 7.0, (1500 + i) if i != 2 else None, iso(T0 + 10 * i)) for i in range(5)]
        return gk.read_file(self.write("m.gpx", gpx_text(pts)))

    def test_kml_gx_track_omits_missing_elevation(self):
        d = self.mixed()
        out = self.path("m.kml")
        lost = gk.write_file(d, out)
        text = slurp(out)
        self.assertNotIn(" 0</gx:coord>", text)
        self.assertTrue(any("without altitude" in x for x in lost))
        back = gk.read_file(out)
        eles = [p.ele for p in back.all_points()]
        self.assertIsNone(eles[2])
        self.assertEqual(gk.stats(back)["gain_m"], gk.stats(d)["gain_m"])

    def test_geojson_omits_missing_elevation(self):
        d = self.mixed()
        out = self.path("m.geojson")
        gk.write_file(d, out)
        coords = json.loads(slurp(out))["features"][0]["geometry"]["coordinates"]
        self.assertEqual(len(coords[2]), 2)
        self.assertEqual(len(coords[1]), 3)
        self.assertIsNone(list(gk.read_file(out).all_points())[2].ele)


class F06AfterStatsFromWrittenFile(TempDirCase):
    def test_writer_losses_show_in_after(self):
        pts = [(46.0 + i * 0.001, 7.0, 1500, iso(T0 + 10 * i) if i else None) for i in range(5)]
        p = self.write("t.gpx", gpx_text(pts))
        code, rep, _ = run_json(convert, p, "-o", self.path("o.kml"))
        # one point has no time, so KML gets a LineString: times are lost, and the report must say so
        self.assertEqual(rep["before"]["time_points"], 4)
        self.assertEqual(rep["after"]["time_points"], 0)

    def test_every_script_reports_the_file_on_disk(self):
        for mod, extra in ((convert, []), (merge, []), (privacy, []), (clean, []),
                           (simplify, ["--tolerance-m", "5"])):
            out = self.path(mod.__name__ + ".geojson")
            code, rep, _ = run_json(mod, fx("ride.gpx"), *extra, "-o", out)
            self.assertEqual(code, 0, mod.__name__)
            self.assertEqual(rep["after"], gk.brief(gk.stats(gk.read_file(out)), out), mod.__name__)


class F07FitPower(TempDirCase):
    def test_real_fit_power_written_as_extension(self):
        d = gk.read_file(fx("real-elemnt-bolt.fit"))
        watts = [int(x.text) for p in d.all_points() for x in (p.ext or []) if x.tag == f"{{{gk.PWR}}}PowerInWatts"]
        self.assertEqual(len(watts), 114)
        self.assertTrue(all(0 <= w < 2500 for w in watts))
        self.assertTrue(any("Power on 114 point(s)" in n for n in d.notes))
        out = self.path("o.gpx")
        gk.write_file(d, out)
        self.assertEqual(slurp(out).count("<gpxpx:PowerInWatts>"), 114)
        self.assertIn(f'xmlns:gpxpx="{gk.PWR}"', slurp(out))
        again = gk.read_file(out)
        self.assertEqual(sum(1 for p in again.all_points() for x in (p.ext or []) if gk._local(x.tag) == "PowerInWatts"),
                         114)

    def test_tcx_power_kept(self):
        d = gk.read_file(fx("activity.tcx"))
        p = d.lines[0].segments[0][1]
        self.assertEqual([x.text for x in p.ext if x.tag == f"{{{gk.PWR}}}PowerInWatts"], ["250"])

    def test_real_fit_matches_reference_records(self):
        """garmin-edge-820-bike.fit against the records CSV shipped with python-fitparse."""
        d = gk.read_file(fx("real-edge-820-bike.fit"))
        pts = list(d.all_points())
        with open(fx("real-edge-820-bike-records.csv"), newline="") as f:
            rows = [r for r in csv.DictReader(f) if r["position_lat"]]
        self.assertEqual(len(pts), len(rows))
        for p, r in zip(pts, rows):
            self.assertAlmostEqual(p.lat, int(r["position_lat"]) * gk.SEMI, places=9)
            self.assertAlmostEqual(p.lon, int(r["position_long"]) * gk.SEMI, places=9)
            self.assertAlmostEqual(p.ele, float(r["altitude"]), places=6)
            hr = {gk._local(x.tag): x.text for x in p.ext[0]} if p.ext else {}
            if r["heart_rate"]:
                self.assertEqual(hr.get("hr"), r["heart_rate"])
        self.assertFalse(any("CRC" in n for n in d.notes))


class F08KmzBomb(TempDirCase):
    def test_compression_bomb_refused(self):
        p = self.path("bomb.kmz")
        body = b"<kml>" + b" " * (60 * 1024 * 1024) + b"</kml>"
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("doc.kml", body)
        del body
        self.assertLess(os.path.getsize(p), 200_000)
        with self.assertRaises(gk.GpxError) as cm:
            gk.read_file(p)
        self.assertIn("zip bomb", str(cm.exception))

    def test_high_ratio_refused_even_under_the_size_cap(self):
        p = self.path("ratio.kmz")
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("doc.kml", b"<kml>" + b"\0" * (20 * 1024 * 1024) + b"</kml>")
        with self.assertRaises(gk.GpxError):
            gk.read_file(p)

    def test_memory_error_becomes_clean_error(self):
        orig = gk.read_geojson

        def boom(data, doc):
            raise MemoryError
        gk.read_geojson = boom
        try:
            with self.assertRaises(gk.GpxError) as cm:
                gk.read_file(fx("track.geojson"))
            self.assertIn("memory", str(cm.exception))
        finally:
            gk.read_geojson = orig


class F09SalvageKeepsExtensions(TempDirCase):
    def test_truncated_file_keeps_heart_rate(self):
        text = hr_gpx(gk.TPX, "gpxtpx", 46.0, T0, n=5)
        p = self.write("cut.gpx", text[:text.rfind("<trkpt") + 40])
        d = gk.read_file(p)
        self.assertEqual(d.source_format, "GPX (damaged)")
        pts = list(d.all_points())
        self.assertEqual(len(pts), 4)
        hrs = [c.text for p_ in pts for x in p_.ext for c in x if gk._local(c.tag) == "hr"]
        self.assertEqual(hrs, ["120", "121", "122", "123"])
        self.assertTrue(any("extensions kept on 4" in n for n in d.notes))
        out = self.path("o.gpx")
        gk.write_file(d, out)
        self.assertEqual(len(ET.parse(out).getroot().findall(f".//{{{gk.TPX}}}hr")), 4)

    def test_undeclared_prefix_is_declared_not_damaged(self):
        p = self.write("u.gpx", hr_gpx(gk.TPX, "gpxtpx", 46.0, T0, declare=False))
        d = gk.read_file(p)
        self.assertEqual(d.source_format, "GPX 1.1")
        self.assertEqual(d.lines[0].name, "HR")
        self.assertTrue(any("never declares (gpxtpx)" in n for n in d.notes))
        self.assertEqual(len(ET.fromstring(gk.to_gpx(d)).findall(f".//{{{gk.TPX}}}hr")), 3)

    def test_undeclared_prefix_and_truncated(self):
        text = hr_gpx(gk.TPX, "gpxtpx", 46.0, T0, n=4, declare=False)
        d = gk.read_file(self.write("ut.gpx", text[:-60]))
        hrs = [c.text for p_ in d.all_points() for x in (p_.ext or []) for c in x]
        self.assertEqual(hrs, ["120", "121", "122"])


class F10FijiDays(TempDirCase):
    def test_default_offset_uses_circular_mean_longitude(self):
        # 22:00 and 08:00 the next morning, Fiji local time (UTC+12), straddling 180 degrees
        t1 = datetime(2026, 7, 18, 10, 0, tzinfo=timezone.utc).timestamp()  # 22:00 local on the 18th
        pts = [(-17.0, 179.9 + i * 0.03 - (360 if 179.9 + i * 0.03 > 180 else 0), None, iso(t1 + 600 * i))
               for i in range(7)]
        pts += [(-17.1, -179.9, None, iso(t1 + 36000 + 60 * i)) for i in range(3)]  # 08:00 on the 19th
        p = self.write("fiji.gpx", gpx_text(pts))
        code, rep, _ = run_json(split, p, "--by-day", "--output-dir", self.tmp)
        self.assertEqual(code, 0, rep)
        self.assertIn("UTC+12", " ".join(rep["changes"]))
        self.assertEqual([x["points"] for x in rep["parts"]], [7, 3])
        self.assertTrue(rep["parts"][0]["file"].endswith("fiji-2026-07-18.gpx"))


class F11CleanErrors(TempDirCase):
    def test_unknown_encoding(self):
        p = self.write("e.gpx", '<?xml version="1.0" encoding="x-mac-foo"?>\n'
                                '<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"/>')
        with self.assertRaises(gk.GpxError) as cm:
            gk.read_file(p)
        self.assertIn("encoding", str(cm.exception))
        p = self.write("e.kml", '<?xml version="1.0" encoding="UTF-S"?><kml/>')
        with self.assertRaises(gk.GpxError):
            gk.read_file(p)

    def test_deeply_nested_json(self):
        p = self.write("deep.geojson", '{"type":"LineString","coordinates":' + "[" * 1000000 + "]" * 1000000 + "}")
        with self.assertRaises(gk.GpxError) as cm:
            gk.read_file(p)
        self.assertIn("nested too deeply", str(cm.exception))

    def test_nested_geometry_collections_are_capped(self):
        g = {"type": "LineString", "coordinates": [[1, 1], [2, 2]]}
        for _ in range(40):
            g = {"type": "GeometryCollection", "geometries": [g]}
        d = gk.read_file(self.write("gc.geojson", json.dumps(g)))
        self.assertEqual(d.point_count(), 0)
        self.assertTrue(any("deeply nested" in n for n in d.notes))

    def test_wrong_types_become_clean_errors(self):
        p = self.write("t.geojson", '{"type":"GeometryCollection","geometries":5}')
        with self.assertRaises(gk.GpxError):
            gk.read_file(p)
        code, _, err = run(convert, p, "-o", self.path("o.gpx"))
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", err)


def true_deviation(orig, simp):
    """Largest distance from a removed point to the kept chord, in a plane tangent at that point."""
    R = gk.EARTH_RADIUS_M
    worst = 0.0
    for so, ss in zip((s for ln in orig.lines for s in ln.segments), (s for ln in simp.lines for s in ln.segments)):
        idx = {(round(p.lat, 7), round(p.lon, 7)): i for i, p in enumerate(so)}
        kept = [idx[(round(p.lat, 7), round(p.lon, 7))] for p in ss]
        for a, b in zip(kept, kept[1:]):
            for i in range(a + 1, b):
                p, A, B = so[i], so[a], so[b]
                k = math.cos(math.radians(p.lat))

                def xy(q, p=p, k=k):
                    dl = (q.lon - p.lon + 540) % 360 - 180
                    return math.radians(dl) * R * k, math.radians(q.lat - p.lat) * R
                (ax, ay), (bx, by) = xy(A), xy(B)
                dx, dy = bx - ax, by - ay
                l2 = dx * dx + dy * dy
                t = 0 if l2 == 0 else max(0.0, min(1.0, (-ax * dx - ay * dy) / l2))
                worst = max(worst, math.hypot(ax + t * dx, ay + t * dy))
    return worst


class F12ExactDeviation(TempDirCase):
    def test_long_north_south_leg_near_the_pole(self):
        pts = [(60 + i * 0.25, 10 + 2.0 * math.sin(i / 3.0), None, None) for i in range(100)]  # 60N to 85N
        src = gk.read_file(self.write("ns.gpx", gpx_text(pts)))
        for kw in ({"tolerance_m": 2000}, {"max_points": 12}):
            d = gk.read_file(self.write("ns.gpx", gpx_text(pts)))
            r = simplify.simplify(d, **kw)
            true = true_deviation(src, d)
            self.assertGreater(true, 100)
            self.assertAlmostEqual(r["max_deviation_m"], true, delta=true * 0.01, msg=str(kw))


class F13MergeOverlapsAndWaypoints(TempDirCase):
    def test_overlap_between_non_adjacent_pieces(self):
        a = self.write("a.gpx", gpx_text([(46 + i * 0.001, 7, None, iso(T0 + i * 1200)) for i in range(13)], "Long"))
        b = self.write("b.gpx", gpx_text([(46.1, 7, None, iso(T0 + 3600)), (46.101, 7, None, iso(T0 + 3700))], "B"))
        c = self.write("c.gpx", gpx_text([(46.2, 7, None, iso(T0 + 7200)), (46.201, 7, None, iso(T0 + 7300))], "C"))
        code, rep, _ = run_json(merge, a, b, c, "-o", self.path("m.gpx"))
        overlaps = [w for w in rep["warnings"] if "Time overlap" in w]
        self.assertEqual(len(overlaps), 2)  # Long/B and Long/C (C is not next to Long after sorting)
        self.assertTrue(any("c.gpx" in w and "a.gpx" in w for w in overlaps))

    def test_waypoint_only_file_adds_pois(self):
        w = self.write("poi.gpx", '<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1">'
                                  '<wpt lat="46.005" lon="-121.5"><name>Spring</name></wpt></gpx>')
        out = self.path("m.gpx")
        code, rep, _ = run_json(merge, fx("ride.gpx"), w, "-o", out)
        self.assertEqual(code, 0, rep)
        d = gk.read_file(out)
        self.assertEqual(sorted(x.name for x in d.waypoints), ["Cafe", "Spring", "Start"])
        self.assertEqual(d.point_count(), 10)
        self.assertEqual(run(merge, w, w, "-o", out)[0], 1)  # nothing to merge at all


class F14ReverseTurnWarnings(TempDirCase):
    def test_turn_instructions_flagged(self):
        code, rep, _ = run_json(reverse, fx("route.gpx"), "-o", self.path("r.gpx"))
        self.assertTrue(any("'Turn left'" in w for w in rep["warnings"]))
        code, rep, _ = run_json(reverse, fx("dateline.gpx"), "-o", self.path("r2.gpx"))
        self.assertFalse(any("directions" in w for w in rep["warnings"]))


class F15EntitiesRejected(TempDirCase):
    def test_entity_declarations_refused(self):
        lol = ('<?xml version="1.0"?><!DOCTYPE gpx [<!ENTITY a "x"><!ENTITY b "&a;&a;&a;">]>'
               '<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><name>&b;</name><trkseg>'
               '<trkpt lat="1" lon="1"/><trkpt lat="1.001" lon="1"/></trkseg></trk></gpx>')
        xxe = ('<?xml version="1.0"?><!DOCTYPE gpx [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
               '<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><name>&x;</name></trk></gpx>')
        for name, text in (("lol.gpx", lol), ("xxe.gpx", xxe), ("lol.kml", lol.replace("gpx", "kml")),
                           ("lol.tcx", lol.replace("<gpx", "<TrainingCenterDatabase").replace("</gpx>", "")),
                           ("u16.gpx", lol.replace('<?xml version="1.0"?>', "").encode("utf-16"))):
            with self.assertRaises(gk.GpxError, msg=name) as cm:
                gk.read_file(self.write(name, text))
            self.assertIn("entities", str(cm.exception), name)

    def test_plain_doctype_without_entities_is_fine(self):
        src = slurp(fx("route.gpx")).replace('?>', '?>\n<!DOCTYPE gpx>', 1)
        self.assertEqual(gk.read_file(self.write("d.gpx", src)).point_count(), 6)


class EmptyNamedTrackNote(TempDirCase):
    def test_note_names_the_dropped_track(self):
        p = self.write("e.gpx", '<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1">'
                                "<trk><name>Day 2</name><trkseg></trkseg></trk>"
                                '<trk><name>Day 1</name><trkseg><trkpt lat="1" lon="1"/></trkseg></trk></gpx>')
        d = gk.read_file(p)
        self.assertTrue(any("'Day 2'" in n and "whole track" in n for n in d.notes), d.notes)


class RealGpxSample(TempDirCase):
    def test_apple_watch_run_round_trip(self):
        """togeojson's Friday-Evening-Run.gpx: cadence + power extensions, two <extensions> blocks per point."""
        d = gk.read_file(fx("real-friday-evening-run.gpx"))
        self.assertEqual(d.point_count(), 17)
        out = self.path("o.gpx")
        gk.write_file(d, out)
        root = ET.parse(out).getroot()
        self.assertEqual(len(root.findall(f".//{{{gk.TPX}}}cad")), 17)
        self.assertEqual(len(root.findall(f".//{{{gk.TPX}}}PowerInWatts")), 17)
        self.assertEqual(gk.stats(gk.read_file(out))["distance_m"], gk.stats(d)["distance_m"])


if __name__ == "__main__":
    unittest.main()


class Round2Privacy(TempDirCase):
    def test_weekday_names_are_flagged(self):
        p = self.write("r.gpx", gpx_text([(46.0, -121.5, None, None), (46.01, -121.5, None, None)])
                       .replace("<name>T</name>", "<name>Friday Evening Run</name>", 1))
        code, rep, _ = run_json(privacy, p, "-o", self.path("o.gpx"))
        self.assertEqual(code, 0, rep)
        self.assertIn("Friday Evening Run", " ".join(rep["warnings"]))
