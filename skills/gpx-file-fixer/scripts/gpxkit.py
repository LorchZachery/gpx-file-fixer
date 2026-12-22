#!/usr/bin/env python3
"""Shared library for the gpx-file-fixer scripts (not meant to be run directly).

Reads GPX 1.0/1.1, KML/KMZ, GeoJSON, TCX and Garmin FIT into one data model,
writes GPX 1.1, GeoJSON, KML and KMZ, and holds the geometry, statistics and
report helpers every script uses. Python 3.9+ standard library only.
"""
import argparse
import calendar
import collections
import io
import json
import math
import os
import re
import struct
import sys
import time as _time
import xml.etree.ElementTree as ET
import zipfile
from xml.sax.saxutils import escape, quoteattr

VERSION = "1.1.0"
EARTH_RADIUS_M = 6371008.8  # IUGG mean radius
FT_PER_M = 3.28084
M_PER_MI = 1609.344

GPX11 = "http://www.topografix.com/GPX/1/1"
GPX10 = "http://www.topografix.com/GPX/1/0"
GPX_NS = (GPX11, GPX10, "")
TPX = "http://www.garmin.com/xmlschemas/TrackPointExtension/v1"
XSI = "http://www.w3.org/2001/XMLSchema-instance"
XML_NS = "http://www.w3.org/XML/1998/namespace"
KML_NS = "http://www.opengis.net/kml/2.2"
GX_NS = "http://www.google.com/kml/ext/2.2"
WRITABLE = (".gpx", ".geojson", ".json", ".kml", ".kmz")
READABLE = (".gpx", ".kml", ".kmz", ".geojson", ".json", ".tcx", ".fit")

# GPX 1.1 child order (wptType, rteType/trkType, metadataType)
WPT_BEFORE_LINK = ("magvar", "geoidheight", "name", "cmt", "desc", "src")
WPT_AFTER_LINK = ("sym", "type", "fix", "sat", "hdop", "vdop", "pdop", "ageofdgpsdata", "dgpsid")
WPT_SIMPLE = set(WPT_BEFORE_LINK + WPT_AFTER_LINK)
LINE_BEFORE_LINK = ("name", "cmt", "desc", "src")
LINE_AFTER_LINK = ("number", "type")
LINE_SIMPLE = set(LINE_BEFORE_LINK + LINE_AFTER_LINK)
META_ORDER = ("name", "desc", "author", "copyright", "link", "time", "keywords", "bounds", "extensions")

EXIT_INPUT = 1    # unreadable input, bad arguments, nothing to do
EXIT_NETWORK = 2  # elevation tiles could not be downloaded


class GpxError(Exception):
    """A problem with an input file or a request; the message is shown to the user."""


# ---------------------------------------------------------------- data model

class Point:
    """A track point, route point or waypoint. time is UTC epoch seconds."""
    __slots__ = ("lat", "lon", "ele", "time", "fields", "links", "ext")

    def __init__(self, lat, lon, ele=None, time=None, fields=None, links=None, ext=None):
        self.lat = lat
        self.lon = lon
        self.ele = ele
        self.time = time
        self.fields = fields  # dict of simple GPX children (name, desc, sym, ...) or None
        self.links = links    # list of GPX <link> Elements or None
        self.ext = ext        # list of extension Elements (kept verbatim) or None

    def copy(self):
        return Point(self.lat, self.lon, self.ele, self.time,
                     dict(self.fields) if self.fields else None,
                     list(self.links) if self.links else None,
                     list(self.ext) if self.ext else None)

    @property
    def name(self):
        return (self.fields or {}).get("name")

    def __repr__(self):
        return f"Point({self.lat:.6f}, {self.lon:.6f}, ele={self.ele}, time={self.time})"


class Line:
    """A GPX track (kind 'trk', any number of segments) or route (kind 'rte', one segment)."""
    __slots__ = ("kind", "segments", "fields", "links", "ext")

    def __init__(self, kind="trk", segments=None, fields=None, links=None, ext=None):
        self.kind = kind
        self.segments = segments if segments is not None else []
        self.fields = fields or {}
        self.links = links or []
        self.ext = ext or []

    @property
    def name(self):
        return self.fields.get("name")

    def points(self):
        for seg in self.segments:
            for p in seg:
                yield p

    def shell(self):
        """A copy of this line's metadata with no points."""
        return Line(self.kind, [], dict(self.fields), list(self.links), list(self.ext))


class Doc:
    def __init__(self):
        self.lines = []
        self.waypoints = []
        self.metadata = []   # GPX 1.1 <metadata> children as Elements (bounds excluded: recomputed)
        self.ext = []        # document-level <extensions> children
        self.nsmap = {}      # namespace uri -> prefix seen in the source
        self.creator = None
        self.source_format = ""
        self.source_path = None
        self.notes = []      # warnings found while reading or changing the file

    def note(self, msg):
        if msg not in self.notes:
            self.notes.append(msg)

    @property
    def name(self):
        for el in self.metadata:
            if _local(el.tag) == "name" and (el.text or "").strip():
                return el.text.strip()
        for line in self.lines:
            if line.name:
                return line.name
        return None

    def set_name(self, name):
        self.metadata = [e for e in self.metadata if _local(e.tag) != "name"]
        if name:
            el = ET.Element(f"{{{GPX11}}}name")
            el.text = name
            self.metadata.insert(0, el)

    def shell(self):
        """A copy of the document header (metadata, waypoints) with no lines."""
        d = Doc()
        d.metadata = list(self.metadata)
        d.ext = list(self.ext)
        d.nsmap = dict(self.nsmap)
        d.creator = self.creator
        d.source_format = self.source_format
        d.source_path = self.source_path
        d.waypoints = [w.copy() for w in self.waypoints]
        return d

    def all_points(self):
        for line in self.lines:
            for seg in line.segments:
                for p in seg:
                    yield p

    def point_count(self):
        return sum(len(s) for line in self.lines for s in line.segments)

    def prune(self):
        """Drop empty segments and lines; return how many segments were dropped."""
        dropped = 0
        for line in self.lines:
            before = len(line.segments)
            line.segments = [s for s in line.segments if s]
            dropped += before - len(line.segments)
        self.lines = [ln for ln in self.lines if ln.segments]
        return dropped


# ---------------------------------------------------------------- small helpers

def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _nsuri(tag):
    if isinstance(tag, str) and tag.startswith("{"):
        return tag[1:].split("}", 1)[0]
    return ""


def _num(text):
    try:
        v = float(text)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


_TIME_RE = re.compile(
    r"^\s*(\d{4})-(\d\d)-(\d\d)(?:[T ](\d\d):(\d\d)(?::(\d\d)(\.\d+)?)?)?\s*(Z|z|[+-]\d\d:?\d\d)?\s*$")


def parse_time(text):
    """ISO 8601 timestamp -> UTC epoch seconds (float), or None. No zone means UTC."""
    if not text:
        return None
    m = _TIME_RE.match(text)
    if not m:
        return None
    y, mo, d, h, mi, s, frac, tz = m.groups()
    try:
        t = calendar.timegm((int(y), int(mo), int(d), int(h or 0), int(mi or 0), int(s or 0), 0, 0, 0))
    except (ValueError, OverflowError):
        return None
    if not (1 <= int(mo) <= 12 and 1 <= int(d) <= 31):
        return None
    if frac:
        t += float(frac)
    if tz and tz not in "Zz":
        sign = -1 if tz[0] == "-" else 1
        digits = tz[1:].replace(":", "")
        t -= sign * (int(digits[:2]) * 3600 + int(digits[2:]) * 60)
    return float(t)


def format_time(t):
    """UTC epoch seconds -> 'YYYY-MM-DDTHH:MM:SSZ' (milliseconds kept when present)."""
    whole = math.floor(t)
    ms = int(round((t - whole) * 1000))
    if ms == 1000:
        whole, ms = whole + 1, 0
    s = _time.strftime("%Y-%m-%dT%H:%M:%S", _time.gmtime(whole))
    return f"{s}.{ms:03d}Z" if ms else s + "Z"


def num_fmt(precision):
    """Formatter for decimal numbers without exponent notation or trailing zeros."""
    def fmt(v):
        s = f"{v:.{precision}f}"
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return "0" if s in ("-0", "") else s
    return fmt


def haversine_m(lat1, lon1, lat2, lon2):
    """Great-circle distance in meters. Handles the antimeridian naturally."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(h)))


def dist(a, b):
    return haversine_m(a.lat, a.lon, b.lat, b.lon)


def seg_length(seg):
    return sum(dist(a, b) for a, b in zip(seg, seg[1:]))


def cumulative(seg):
    out, total = [0.0], 0.0
    for a, b in zip(seg, seg[1:]):
        total += dist(a, b)
        out.append(total)
    return out


def interpolate(a, b, f):
    """Point a fraction f of the way from a to b (lat/lon/ele/time linear; lon wrap-aware)."""
    dl = b.lon - a.lon
    if dl > 180:
        dl -= 360
    elif dl < -180:
        dl += 360
    lon = a.lon + dl * f
    if lon > 180:
        lon -= 360
    elif lon < -180:
        lon += 360
    ele = a.ele + (b.ele - a.ele) * f if a.ele is not None and b.ele is not None else None
    t = a.time + (b.time - a.time) * f if a.time is not None and b.time is not None else None
    return Point(a.lat + (b.lat - a.lat) * f, lon, ele, t)


def gain_loss(eles, threshold=5.0):
    """Elevation gain and loss with a hysteresis threshold (ignores wiggles smaller than it)."""
    gain = loss = 0.0
    ref = last = None
    for e in eles:
        if e is None:
            continue
        last = e
        if ref is None:
            ref = e
            continue
        if e - ref >= threshold:
            gain += e - ref
            ref = e
        elif ref - e >= threshold:
            loss += ref - e
            ref = e
    if ref is not None and last != ref:  # count the final stretch so out-and-backs balance
        if last > ref:
            gain += last - ref
        else:
            loss += ref - last
    return gain, loss


def make_link(href, text=None):
    el = ET.Element(f"{{{GPX11}}}link", {"href": href})
    if text:
        t = ET.SubElement(el, f"{{{GPX11}}}text")
        t.text = text
    return el


PWR = "http://www.garmin.com/xmlschemas/PowerExtension/v1"
POWER_NOTE = ("Power on {n:,} point(s) written as a Garmin PowerExtension <gpxpx:PowerInWatts> (watts), a "
              "declared namespace, so the GPX stays valid GPX 1.1. Garmin and most analysis tools read it; "
              "some apps ignore power. convert.py --power-tag strava writes a bare <power> instead.")


def power_extension(watts):
    """Garmin PowerExtension v1 <PowerInWatts> element, or None."""
    if watts is None:
        return None
    el = ET.Element(f"{{{PWR}}}PowerInWatts")
    el.text = str(int(round(watts)))
    return el


def tpx_extension(hr=None, cad=None, atemp=None):
    """Garmin TrackPointExtension element for heart rate / cadence / temperature."""
    root = ET.Element(f"{{{TPX}}}TrackPointExtension")
    for tag, v in (("atemp", atemp), ("hr", hr), ("cad", cad)):
        if v is not None:
            ET.SubElement(root, f"{{{TPX}}}{tag}").text = str(int(round(v))) if tag != "atemp" else f"{v:g}"
    return root if len(root) else None


# ---------------------------------------------------------------- reading

def detect_format(path, data):
    ext = os.path.splitext(path)[1].lower()
    if data[:4] == b"PK\x03\x04":
        return "kmz"
    if len(data) >= 12 and data[8:12] == b".FIT":
        return "fit"
    head = data[:2048].lstrip(b"\xef\xbb\xbf \t\r\n")
    if head[:1] in (b"{", b"["):
        return "geojson"
    if head[:1] == b"<":
        low = data[:4096].lower()
        if b"<gpx" in low or b":gpx" in low:
            return "gpx"
        if b"<kml" in low or b":kml" in low:
            return "kml"
        if b"trainingcenterdatabase" in low:
            return "tcx"
    return {".gpx": "gpx", ".kml": "kml", ".kmz": "kmz", ".geojson": "geojson", ".json": "geojson",
            ".tcx": "tcx", ".fit": "fit"}.get(ext)


def read_file(path):
    """Read any supported file into a Doc. Raises GpxError with a readable message."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        raise GpxError(f"cannot open {path}: {e.strerror or e}") from None
    if not data:
        raise GpxError(f"{path} is empty (0 bytes)")
    if not data.strip():
        raise GpxError(f"{path} contains only whitespace ({len(data):,} bytes, no content)")
    fmt = detect_format(path, data)
    doc = Doc()
    doc.source_path = path
    readers = {"gpx": read_gpx, "kml": read_kml, "kmz": read_kmz, "geojson": read_geojson,
               "tcx": read_tcx, "fit": read_fit}
    if fmt not in readers:
        raise GpxError(f"{path}: unrecognized format. Supported: GPX, KML, KMZ, GeoJSON, TCX, FIT.")
    try:
        readers[fmt](data, doc)
    except GpxError:
        raise
    except MemoryError:
        raise GpxError("the file is too large to read into memory") from None
    except RecursionError:
        raise GpxError("the file is nested too deeply to read (damaged or hostile input)") from None
    except LookupError as e:
        raise GpxError(f"unsupported text encoding ({e})") from None
    except (ValueError, TypeError, struct.error, zipfile.BadZipFile) as e:
        raise GpxError(f"could not read the file as {fmt.upper()}: {e}") from None
    empty_lines = [ln for ln in doc.lines if not any(ln.segments)]
    dropped = doc.prune()
    if dropped:
        named = [ln.name or ("unnamed " + ("route" if ln.kind == "rte" else "track")) for ln in empty_lines]
        doc.note(f"Ignored {dropped} empty track segment(s)"
                 + (f"; this dropped {len(named)} whole track(s)/route(s) with no points: "
                    + ", ".join(repr(n) for n in named) if named else "") + ".")
    return doc


def _reject_entities(data):
    """Refuse XML that declares entities (entity-expansion bombs, external entities)."""
    probe = data[:1 << 20].replace(b"\x00", b"")
    if b"<!ENTITY" in probe:
        raise GpxError("the file declares XML entities in a DOCTYPE, which GPS files never need; "
                       "refusing to parse it (possible entity-expansion or external-entity attack)")


# prefixes commonly used without a declaration, auto-declared when parsing fails with "unbound prefix"
KNOWN_PREFIXES = {
    "gpxtpx": TPX,
    "ns3": TPX,
    "gpxx": "http://www.garmin.com/xmlschemas/GpxExtensions/v3",
    "gpxpx": PWR,
    "wptx1": "http://www.garmin.com/xmlschemas/WaypointExtension/v1",
    "xsi": "http://www.w3.org/2001/XMLSchema-instance",
}


def _declare_prefixes(data):
    """Add xmlns declarations to the root element for prefixes used but never declared.

    Returns (new data, declared prefixes) or (None, []) when nothing could be added.
    """
    text = data.decode("utf-8", "replace")
    m = re.search(r"<((?:\w+:)?(?:gpx|kml|TrainingCenterDatabase))\b([^>]*)>", text)
    if not m:
        return None, []
    declared = set(re.findall(r"xmlns:(\w[\w.-]*)\s*=", text))
    used = set(re.findall(r"</?([A-Za-z_][\w.-]*):[A-Za-z_]", text)) | \
        set(re.findall(r"\s([A-Za-z_][\w.-]*):[A-Za-z_][\w.-]*\s*=", text))
    missing = sorted(p for p in used - declared - {"xmlns", "xml"})
    if not missing:
        return None, []
    decl = "".join(f' xmlns:{p}="{KNOWN_PREFIXES.get(p, "urn:x-undeclared:" + p)}"' for p in missing)
    fixed = text[:m.end(2)] + decl + text[m.end(2):]
    fixed = re.sub(r'^(<\?xml[^>]*?)encoding\s*=\s*["\'][^"\']*["\']', r"\1", fixed)
    return fixed.encode("utf-8"), missing


def _xml_root(data, nsmap=None):
    _reject_entities(data)
    root = None
    for ev, obj in ET.iterparse(io.BytesIO(data), events=("start-ns", "end")):
        if ev == "start-ns":
            if nsmap is not None and obj[0] and obj[1] not in nsmap:
                nsmap[obj[1]] = obj[0]
        else:
            root = obj
    return root


def read_gpx(data, doc):
    nsmap = {}
    try:
        root = _xml_root(data, nsmap)
    except ET.ParseError as e:
        fixed, added = _declare_prefixes(data) if "unbound prefix" in str(e) else (None, [])
        root = None
        if fixed is not None:
            try:
                nsmap = {}
                root = _xml_root(fixed, nsmap)
                doc.note("The file uses namespace prefix(es) it never declares ("
                         + ", ".join(added) + "); declared them with their usual meaning to read it.")
            except ET.ParseError:
                root = None
        if root is None:
            _salvage_gpx(data, doc, e)
            return
    if _local(root.tag) != "gpx":
        raise GpxError(f"root element is <{_local(root.tag)}>, not <gpx>")
    ver = root.get("version") or ("1.0" if _nsuri(root.tag) == GPX10 else "1.1")
    doc.source_format = f"GPX {ver}"
    doc.creator = root.get("creator")
    nsmap.pop(GPX11, None)
    nsmap.pop(GPX10, None)
    doc.nsmap.update(nsmap)
    dropped = collections.Counter()
    bad = [0, 0]  # invalid coordinates, unreadable times
    meta10 = {}
    for child in root:
        if not isinstance(child.tag, str):
            continue
        t, uri = _local(child.tag), _nsuri(child.tag)
        if uri not in GPX_NS:
            doc.ext.append(child)
        elif t == "metadata":
            for m in child:
                if isinstance(m.tag, str) and _local(m.tag) != "bounds":
                    doc.metadata.append(m)
        elif t == "wpt":
            p = _gpx_point(child, dropped, bad)
            if p:
                doc.waypoints.append(p)
        elif t in ("trk", "rte"):
            doc.lines.append(_gpx_line(child, t, dropped, bad))
        elif t == "extensions":
            doc.ext.extend(x for x in child if isinstance(x.tag, str))
        elif t in ("name", "desc", "author", "email", "url", "urlname", "time", "keywords"):
            meta10[t] = (child.text or "").strip()
        elif t == "bounds":
            pass  # recomputed on write
        else:
            dropped[t] += 1
    if meta10:
        doc.metadata = _meta_from_gpx10(meta10)
    doc.metadata.sort(key=lambda e: META_ORDER.index(_local(e.tag)) if _local(e.tag) in META_ORDER else 99)
    if bad[0]:
        doc.note(f"Skipped {bad[0]} point(s) with missing or out-of-range lat/lon.")
    if bad[1]:
        doc.note(f"{bad[1]} timestamp(s) could not be read and were left empty.")
    for tag, n in sorted(dropped.items()):
        if tag in ("speed", "course"):
            doc.note(f"Dropped {n} <{tag}> value(s): a GPX 1.0 field that GPX 1.1 does not have.")
        else:
            doc.note(f"Dropped {n} unrecognized <{tag}> element(s).")


def _meta_from_gpx10(m):
    out = []

    def el(tag, text):
        e = ET.Element(f"{{{GPX11}}}{tag}")
        e.text = text
        return e
    if m.get("name"):
        out.append(el("name", m["name"]))
    if m.get("desc"):
        out.append(el("desc", m["desc"]))
    if m.get("author") or m.get("email"):
        a = ET.Element(f"{{{GPX11}}}author")
        if m.get("author"):
            a.append(el("name", m["author"]))
        if m.get("email") and "@" in m["email"]:
            i, d = m["email"].split("@", 1)
            ET.SubElement(a, f"{{{GPX11}}}email", {"id": i, "domain": d})
        out.append(a)
    if m.get("url"):
        out.append(make_link(m["url"], m.get("urlname")))
    if m.get("time") and parse_time(m["time"]) is not None:
        out.append(el("time", format_time(parse_time(m["time"]))))
    if m.get("keywords"):
        out.append(el("keywords", m["keywords"]))
    return out


def _gpx_point(el, dropped, bad):
    lat, lon = _num(el.get("lat")), _num(el.get("lon"))
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        bad[0] += 1
        return None
    p = Point(lat, lon)
    url = urlname = None
    for c in el:
        tag = c.tag
        if not isinstance(tag, str):
            continue
        t = _local(tag)
        if _nsuri(tag) not in GPX_NS:  # GPX 1.0 allowed foreign elements inline
            if p.ext is None:
                p.ext = []
            p.ext.append(c)
        elif t == "ele":
            p.ele = _num(c.text)
        elif t == "time":
            p.time = parse_time(c.text)
            if p.time is None and (c.text or "").strip():
                bad[1] += 1
        elif t == "extensions":
            kids = [x for x in c if isinstance(x.tag, str)]
            if kids:
                p.ext = (p.ext or []) + kids
        elif t in WPT_SIMPLE:
            if p.fields is None:
                p.fields = {}
            p.fields[t] = (c.text or "").strip()
        elif t == "link":
            if p.links is None:
                p.links = []
            p.links.append(c)
        elif t == "url":
            url = (c.text or "").strip()
        elif t == "urlname":
            urlname = (c.text or "").strip()
        else:
            dropped[t] += 1
    if url:
        p.links = (p.links or []) + [make_link(url, urlname)]
    return p


def _gpx_line(el, kind, dropped, bad):
    line = Line(kind)
    route_pts = []
    url = urlname = None
    for c in el:
        if not isinstance(c.tag, str):
            continue
        t, uri = _local(c.tag), _nsuri(c.tag)
        if uri not in GPX_NS:
            line.ext.append(c)
        elif kind == "trk" and t == "trkseg":
            seg = []
            for pe in c:
                lt = _local(pe.tag)
                if lt == "trkpt":
                    p = _gpx_point(pe, dropped, bad)
                    if p:
                        seg.append(p)
                elif lt == "extensions":
                    dropped["trkseg extensions"] += 1
            line.segments.append(seg)
        elif kind == "rte" and t == "rtept":
            p = _gpx_point(c, dropped, bad)
            if p:
                route_pts.append(p)
        elif t == "extensions":
            line.ext.extend(x for x in c if isinstance(x.tag, str))
        elif t == "link":
            line.links.append(c)
        elif t == "url":
            url = (c.text or "").strip()
        elif t == "urlname":
            urlname = (c.text or "").strip()
        elif t in LINE_SIMPLE:
            line.fields[t] = (c.text or "").strip()
        else:
            dropped[t] += 1
    if url:
        line.links.append(make_link(url, urlname))
    if kind == "rte":
        line.segments = [route_pts]
    return line


_SALVAGE_TAG = re.compile(r"<(?:\w+:)?(trk|trkseg|rte|trkpt|rtept|wpt)\b([^>]*?)(/?)>", re.S)
_ATTR = re.compile(r"""\b(lat|lon)\s*=\s*["']([^"']*)["']""")
_CHILD = re.compile(r"<(?:\w+:)?(ele|time|name)\b[^>]*>([^<]*)<")


def _salvage_gpx(data, doc, err):
    """Recover points from a GPX that is not well-formed XML (usually cut off mid-write)."""
    text = data.decode("utf-8", "replace")
    if "<gpx" not in text and ":gpx" not in text:
        raise GpxError(f"not valid XML ({err}) and not recognizable as GPX")
    head = text[:text.find("<", text.find("<gpx") + 1) if "<gpx" in text else 4096]
    decls = dict((p or "", u) for p, u in re.findall(r"""xmlns(?::([\w.-]+))?\s*=\s*["']([^"']*)["']""", head))
    used = set(re.findall(r"</?([A-Za-z_][\w.-]*):[A-Za-z_]", text))
    for prefix in used - set(decls) - {"xml"}:
        decls[prefix] = KNOWN_PREFIXES.get(prefix, "urn:x-undeclared:" + prefix)
    wrap_open = "<_salvage" + "".join(
        (f' xmlns:{k}={quoteattr(v)}' if k else f' xmlns={quoteattr(v)}') for k, v in decls.items()) + ">"
    for uri_prefix in decls.items():
        if uri_prefix[0] and uri_prefix[1] not in (GPX11, GPX10):
            doc.nsmap.setdefault(uri_prefix[1], uri_prefix[0])
    dropped = collections.Counter()
    bad = [0, 0]
    with_ext = 0
    line = seg = None
    truncated = 0
    for m in _SALVAGE_TAG.finditer(text):
        kind = m.group(1)
        if kind == "trk":
            line, seg = Line("trk"), None
            doc.lines.append(line)
        elif kind == "rte":
            line = Line("rte")
            seg = []
            line.segments.append(seg)
            doc.lines.append(line)
        elif kind == "trkseg":
            if line is None or line.kind != "trk":
                line = Line("trk")
                doc.lines.append(line)
            seg = []
            line.segments.append(seg)
        else:
            attrs = dict(_ATTR.findall(m.group(2)))
            lat, lon = _num(attrs.get("lat")), _num(attrs.get("lon"))
            body = ""
            if not m.group(3):
                close = re.compile(r"</(?:\w+:)?%s\s*>" % kind).search(text, m.end())
                if close is None:
                    truncated += 1
                    continue
                body = text[m.end():close.start()]
            if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
                truncated += 1
                continue
            p = None
            if body:
                fragment = text[m.start():close.end()]
                try:
                    el = ET.fromstring(wrap_open + fragment + "</_salvage>")[0]
                    p = _gpx_point(el, dropped, bad)
                except (ET.ParseError, IndexError):
                    p = None
            if p is None:
                p = Point(lat, lon)
                for tag, val in _CHILD.findall(body):
                    if tag == "ele":
                        p.ele = _num(val)
                    elif tag == "time":
                        p.time = parse_time(val)
                    else:
                        p.fields = {"name": val.strip()}
            if p.ext:
                with_ext += 1
            if kind == "wpt":
                doc.waypoints.append(p)
            else:
                if seg is None:
                    if line is None:
                        line = Line("trk" if kind == "trkpt" else "rte")
                        doc.lines.append(line)
                    seg = []
                    line.segments.append(seg)
                seg.append(p)
    n = sum(len(s) for ln in doc.lines for s in ln.segments) + len(doc.waypoints)
    if not n:
        raise GpxError(f"not valid XML ({err}); no points could be recovered")
    doc.source_format = "GPX (damaged)"
    doc.note(f"The file is not valid XML ({err}). Recovered {n} point(s) from the readable part"
             + (f"; {truncated} incomplete point(s) skipped" if truncated else "")
             + (f"; extensions kept on {with_ext} point(s)" if with_ext else "")
             + ". File metadata and track names were not recovered. If the recording was cut off, "
               "the end of the activity is missing.")


# ---- KML / KMZ

def _kml_coords(text):
    pts = []
    text = re.sub(r"\s*,\s*", ",", (text or "").strip())
    for tok in text.split():
        parts = tok.split(",")
        if len(parts) < 2:
            continue
        lon, lat = _num(parts[0]), _num(parts[1])
        if lon is None or lat is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        ele = _num(parts[2]) if len(parts) > 2 else None
        pts.append(Point(lat, lon, ele))
    return pts


def _kml_text(el, name):
    for c in el:
        if _local(c.tag) == name:
            return (c.text or "").strip()
    return None


def read_kml(data, doc, label="KML"):
    try:
        root = _xml_root(data)
    except ET.ParseError as e:
        raise GpxError(f"not valid XML: {e}") from None
    if _local(root.tag) != "kml":
        raise GpxError(f"root element is <{_local(root.tag)}>, not <kml>")
    doc.source_format = label
    for d in root.iter():
        if _local(d.tag) == "Document":
            nm = _kml_text(d, "name")
            if nm:
                doc.set_name(nm)
            break
    polygons = 0
    for pm in root.iter():
        if _local(pm.tag) != "Placemark":
            continue
        name = _kml_text(pm, "name")
        desc = _kml_text(pm, "description")
        segs, points = [], []
        for g in pm.iter():
            t = _local(g.tag)
            if t == "LineString":
                coords = next((c for c in g if _local(c.tag) == "coordinates"), None)
                seg = _kml_coords(coords.text if coords is not None else "")
                if seg:
                    segs.append(seg)
            elif t == "Track":
                whens = [parse_time(c.text) for c in g if _local(c.tag) == "when"]
                coords = [c.text for c in g if _local(c.tag) == "coord"]
                seg = []
                for i, ctext in enumerate(coords):
                    parts = (ctext or "").split()
                    if len(parts) < 2:
                        continue
                    lon, lat = _num(parts[0]), _num(parts[1])
                    if lon is None or lat is None:
                        continue
                    ele = _num(parts[2]) if len(parts) > 2 else None
                    seg.append(Point(lat, lon, ele, whens[i] if i < len(whens) else None))
                if seg:
                    segs.append(seg)
                if any(_local(c.tag) == "ExtendedData" for c in g):
                    doc.note("KML gx:Track extended data (heart rate, cadence and similar) was not carried over.")
            elif t == "Point":
                coords = next((c for c in g if _local(c.tag) == "coordinates"), None)
                pts = _kml_coords(coords.text if coords is not None else "")
                if pts:
                    points.append(pts[0])
            elif t == "Polygon":
                polygons += 1
        if segs:
            line = Line("trk", segs)
            if name:
                line.fields["name"] = name
            if desc:
                line.fields["desc"] = desc
            doc.lines.append(line)
        for p in points:
            p.fields = {k: v for k, v in (("name", name), ("desc", desc)) if v} or None
            doc.waypoints.append(p)
    if polygons:
        doc.note(f"Skipped {polygons} KML polygon(s): areas are not tracks.")
    _zero_ele_check(doc, "KML")


def _zero_ele_check(doc, label):
    pts = list(doc.all_points())
    eles = [p.ele for p in pts if p.ele is not None]
    if eles and all(e == 0 for e in eles):
        for p in pts:
            p.ele = None
        for w in doc.waypoints:
            if w.ele == 0:
                w.ele = None
        doc.note(f"All {label} altitudes are 0 (clamped to ground), so the file was treated as having "
                 "no elevation. Use elevation.py to add real elevation.")


KMZ_MAX_BYTES = 50 * 1024 * 1024
KMZ_MAX_RATIO = 100


def read_kmz(data, doc):
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise GpxError(f"KMZ is not a valid zip file: {e}") from None
    names = [n for n in z.namelist() if n.lower().endswith(".kml")]
    if not names:
        raise GpxError("KMZ contains no .kml file")
    pick = "doc.kml" if "doc.kml" in names else names[0]
    info = z.getinfo(pick)
    if info.file_size > KMZ_MAX_BYTES:
        raise GpxError(f"the KML inside this KMZ is {info.file_size / 1048576:,.0f} MB uncompressed, over the "
                       f"{KMZ_MAX_BYTES // 1048576} MB limit; refusing to unpack it (possible zip bomb)")
    if info.compress_size and info.file_size / info.compress_size > KMZ_MAX_RATIO and info.file_size > 1048576:
        raise GpxError(f"the KML inside this KMZ is compressed {info.file_size / info.compress_size:,.0f}:1, "
                       "far beyond real KML; refusing to unpack it (possible zip bomb)")
    with z.open(pick) as f:  # the header sizes can lie: never read past the limit
        kml = f.read(KMZ_MAX_BYTES + 1)
    if len(kml) > KMZ_MAX_BYTES:
        raise GpxError(f"the KML inside this KMZ is over {KMZ_MAX_BYTES // 1048576} MB; refusing to unpack it")
    read_kml(kml, doc, "KMZ")
    if len(names) > 1:
        doc.note(f"KMZ holds {len(names)} KML files; read only {pick}.")


# ---- GeoJSON

def read_geojson(data, doc):
    try:
        obj = json.loads(data.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as e:
        raise GpxError(f"not valid JSON: {e}") from None
    if not isinstance(obj, dict):
        raise GpxError("GeoJSON must be an object (FeatureCollection, Feature or geometry)")
    doc.source_format = "GeoJSON"
    skipped = collections.Counter()
    bad = [0]

    def pos(c, t=None):
        if not isinstance(c, (list, tuple)) or len(c) < 2:
            bad[0] += 1
            return None
        lon, lat = _num(c[0]), _num(c[1])
        if lon is None or lat is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            bad[0] += 1
            return None
        return Point(lat, lon, _num(c[2]) if len(c) > 2 else None, parse_time(t) if isinstance(t, str) else None)

    def line_from(coord_lists, times_lists, props):
        segs = []
        for k, coords in enumerate(coord_lists):
            times = times_lists[k] if times_lists and k < len(times_lists) else None
            seg = [p for p in (pos(c, times[i] if isinstance(times, list) and i < len(times) else None)
                               for i, c in enumerate(coords or [])) if p]
            if seg:
                segs.append(seg)
        if not segs:
            return
        kind = "rte" if str(props.get("gpx_type", "")).lower() in ("rte", "route") else "trk"
        line = Line(kind, segs if kind == "trk" else [segs[0]])
        for key, field in (("name", "name"), ("desc", "desc"), ("description", "desc"), ("type", "type")):
            if isinstance(props.get(key), str) and field not in line.fields:
                line.fields[field] = props[key]
        doc.lines.append(line)
        if kind == "rte":
            for s in segs[1:]:
                doc.lines.append(Line("rte", [s], dict(line.fields)))

    def wpt_from(c, props):
        p = pos(c, props.get("time"))
        if p:
            f = {k: props[k] for k in ("name", "desc", "sym", "type", "cmt") if isinstance(props.get(k), str)}
            if isinstance(props.get("description"), str) and "desc" not in f:
                f["desc"] = props["description"]
            p.fields = f or None
            doc.waypoints.append(p)

    def geom(g, props, depth=0):
        if not isinstance(g, dict):
            return
        t, c = g.get("type"), g.get("coordinates")
        times = props.get("coordTimes", props.get("times"))
        if t == "LineString":
            line_from([c], [times] if times else None, props)
        elif t == "MultiLineString":
            line_from(c or [], times if times and isinstance(times[0], list) else None, props)
        elif t == "Point":
            wpt_from(c, props)
        elif t == "MultiPoint":
            for x in c or []:
                wpt_from(x, props)
        elif t == "GeometryCollection":
            for x in g.get("geometries", []):
                if depth >= 16:
                    skipped["deeply nested GeometryCollection"] += 1
                    break
                geom(x, props, depth + 1)
        else:
            skipped[t] += 1

    def feature(f):
        props = f.get("properties") or {}
        geom(f.get("geometry"), props if isinstance(props, dict) else {})

    t = obj.get("type")
    if t == "FeatureCollection":
        if isinstance(obj.get("name"), str):
            doc.set_name(obj["name"])
        for f in obj.get("features") or []:
            if isinstance(f, dict):
                feature(f)
    elif t == "Feature":
        feature(obj)
    else:
        geom(obj, {})
    for k, n in skipped.items():
        doc.note(f"Skipped {n} GeoJSON {k} geometr{'y' if n == 1 else 'ies'} (areas or unknown types are not tracks).")
    if bad[0]:
        doc.note(f"Skipped {bad[0]} position(s) with missing or out-of-range coordinates.")


# ---- TCX

def read_tcx(data, doc):
    try:
        root = _xml_root(data)
    except ET.ParseError as e:
        raise GpxError(f"not valid XML: {e}") from None
    doc.source_format = "TCX"
    doc.nsmap[TPX] = "gpxtpx"
    doc.nsmap[PWR] = "gpxpx"
    nopos = power = 0

    def kid(el, name):
        for c in el:
            if _local(c.tag) == name:
                return c
        return None

    def trackpoints(track):
        nonlocal nopos, power
        seg = []
        for tp in track:
            if _local(tp.tag) != "Trackpoint":
                continue
            pos = kid(tp, "Position")
            if pos is None:
                nopos += 1
                continue
            lat, lon = _num(_kml_text(pos, "LatitudeDegrees")), _num(_kml_text(pos, "LongitudeDegrees"))
            if lat is None or lon is None:
                nopos += 1
                continue
            p = Point(lat, lon, _num(_kml_text(tp, "AltitudeMeters")), parse_time(_kml_text(tp, "Time")))
            hr_el = kid(tp, "HeartRateBpm")
            hr = _num(_kml_text(hr_el, "Value")) if hr_el is not None else None
            cad = _num(_kml_text(tp, "Cadence"))
            watts = None
            for e in tp.iter():
                if _local(e.tag) == "Watts":
                    watts = _num(e.text)
                elif _local(e.tag) == "RunCadence" and cad is None:
                    cad = _num(e.text)
            ext = [x for x in (tpx_extension(hr=hr, cad=cad), power_extension(watts)) if x is not None]
            if watts is not None:
                power += 1
            if ext:
                p.ext = ext
            seg.append(p)
        return seg

    for el in root.iter():
        t = _local(el.tag)
        if t in ("Activity", "Course"):
            line = Line("trk")
            if t == "Activity":
                sport = el.get("Sport") or "Activity"
                line.fields["name"] = sport  # the TCX Id is the start time: keep it out of the name
                line.fields["type"] = sport
            else:
                nm = _kml_text(el, "Name")
                if nm:
                    line.fields["name"] = nm
            for tr in el.iter():
                if _local(tr.tag) == "Track":
                    seg = trackpoints(tr)
                    if seg:
                        line.segments.append(seg)
                elif _local(tr.tag) == "CoursePoint":
                    pos = kid(tr, "Position")
                    if pos is None:
                        continue
                    lat, lon = _num(_kml_text(pos, "LatitudeDegrees")), _num(_kml_text(pos, "LongitudeDegrees"))
                    if lat is None or lon is None:
                        continue
                    f = {"name": _kml_text(tr, "Name") or "Course point"}
                    if _kml_text(tr, "PointType"):
                        f["type"] = _kml_text(tr, "PointType")
                    if _kml_text(tr, "Notes"):
                        f["desc"] = _kml_text(tr, "Notes")
                    doc.waypoints.append(Point(lat, lon, _num(_kml_text(tr, "AltitudeMeters")),
                                               parse_time(_kml_text(tr, "Time")), f))
            if line.segments:
                doc.lines.append(line)
    if nopos:
        doc.note(f"Skipped {nopos} TCX trackpoint(s) without a position (indoor, paused or no GPS fix).")
    if power:
        doc.note(POWER_NOTE.format(n=power))
    if not doc.lines and not doc.waypoints:
        raise GpxError("TCX file has no trackpoints with a position")


# ---- FIT

FIT_EPOCH = 631065600  # 1989-12-31T00:00:00Z
_FIT_CRC_TABLE = (0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
                  0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400)
# base type number -> (struct code, size, invalid value)
_FIT_BASE = {0: ("B", 1, 0xFF), 1: ("b", 1, 0x7F), 2: ("B", 1, 0xFF), 3: ("h", 2, 0x7FFF),
             4: ("H", 2, 0xFFFF), 5: ("i", 4, 0x7FFFFFFF), 6: ("I", 4, 0xFFFFFFFF),
             8: ("f", 4, None), 9: ("d", 8, None), 10: ("B", 1, 0), 11: ("H", 2, 0), 12: ("I", 4, 0),
             13: ("B", 1, 0xFF), 14: ("q", 8, 0x7FFFFFFFFFFFFFFF), 15: ("Q", 8, 0xFFFFFFFFFFFFFFFF),
             16: ("Q", 8, 0)}
# global message number -> fields we read (253 = timestamp is always read)
# 29 = location (saved waypoints, e.g. Lctns.fit): 0 name, 1/2 position, 4 altitude (/5 - 500)
_FIT_WANT = {0: {0}, 20: {0, 1, 2, 3, 4, 7, 13, 78}, 29: {0, 1, 2, 4}, 31: {5}, 32: {1, 2, 3, 5, 6}}
_COURSE_POINT = {0: "generic", 1: "summit", 2: "valley", 3: "water", 4: "food", 5: "danger", 6: "left",
                 7: "right", 8: "straight", 9: "first_aid", 10: "fourth_category", 11: "third_category",
                 12: "second_category", 13: "first_category", 14: "hors_category", 15: "sprint",
                 16: "left_fork", 17: "right_fork", 18: "middle_fork", 19: "slight_left", 20: "sharp_left",
                 21: "slight_right", 22: "sharp_right", 23: "u_turn", 24: "segment_start", 25: "segment_end"}
SEMI = 180.0 / 2 ** 31


def fit_crc(data, crc=0):
    """FIT CRC-16 as defined in the FIT SDK."""
    t = _FIT_CRC_TABLE
    for b in data:
        tmp = t[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ t[b & 0xF]
        tmp = t[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ t[(b >> 4) & 0xF]
    return crc


def read_fit(data, doc):
    doc.source_format = "FIT"
    doc.nsmap[TPX] = "gpxtpx"
    doc.nsmap[PWR] = "gpxpx"
    pts, wpts = [], []
    info = {"nopos": 0, "file_type": None, "course_name": None, "dev": 0, "power": 0, "summary": False}
    pos, nfile = 0, 0
    while pos < len(data):
        if len(data) - pos < 12 or data[pos] not in (12, 14) or data[pos + 8:pos + 12] != b".FIT":
            if nfile == 0:
                raise GpxError("not a FIT file (missing .FIT header)")
            doc.note(f"Ignored {len(data) - pos} trailing byte(s) after the FIT data.")
            break
        hsize = data[pos]
        data_size = struct.unpack_from("<I", data, pos + 4)[0]
        if hsize == 14:
            hcrc = struct.unpack_from("<H", data, pos + 12)[0]
            if hcrc and fit_crc(data[pos:pos + 12]) != hcrc:
                doc.note("FIT header CRC does not match; the header may be damaged.")
        end = pos + hsize + data_size
        if end + 2 > len(data):
            doc.note("FIT file is shorter than its header says (cut off); read what was there. "
                     "The end of the activity may be missing.")
            end = len(data)
        else:
            crc = struct.unpack_from("<H", data, end)[0]
            if fit_crc(data[pos:end]) != crc:
                doc.note("FIT file CRC does not match: the file may be damaged. Check the result.")
        _fit_records(data, pos + hsize, end, pts, wpts, info, doc)
        pos, nfile = end + 2, nfile + 1
    if info["nopos"]:
        doc.note(f"Skipped {info['nopos']} FIT record(s) without a position (indoor, paused or no GPS fix).")
    if info["power"]:
        doc.note(POWER_NOTE.format(n=info["power"]))
    if info["dev"]:
        doc.note(f"Skipped developer (Connect IQ) data fields in {info['dev']} message(s).")
    if not pts and not wpts:
        raise GpxError("FIT file has no records with a GPS position")
    if pts:
        name = info["course_name"] or ("FIT course" if info["file_type"] == 6 else "FIT activity")
        doc.lines.append(Line("trk", [pts], {"name": name}))
    doc.waypoints.extend(wpts)


def _fit_records(data, i, end, pts, wpts, info, doc):
    defs = {}
    last_ts = None
    try:
        while i < end:
            h = data[i]
            i += 1
            ts = None
            if h & 0x80:  # compressed timestamp header
                local, off = (h >> 5) & 0x3, h & 0x1F
                if last_ts is not None:
                    ts = (last_ts & ~0x1F) + off
                    if off < (last_ts & 0x1F):
                        ts += 0x20
                    last_ts = ts
            elif h & 0x40:  # definition message
                local = h & 0x0F
                arch = data[i + 1]
                endian = ">" if arch == 1 else "<"
                gnum = struct.unpack_from(endian + "H", data, i + 2)[0]
                nf = data[i + 4]
                i += 5
                fields = []
                for _ in range(nf):
                    fields.append((data[i], data[i + 1], data[i + 2]))
                    i += 3
                devsize = 0
                if h & 0x20:
                    nd = data[i]
                    i += 1
                    for _ in range(nd):
                        devsize += data[i + 1]
                        i += 3
                defs[local] = (gnum, endian, fields, devsize)
                continue
            else:
                local = h & 0x0F
            d = defs.get(local)
            if d is None:
                doc.note(f"FIT data message with no definition at byte {i - 1}; stopped reading there.")
                return
            gnum, endian, fields, devsize = d
            want = _FIT_WANT.get(gnum)
            vals = {}
            for fnum, size, btype in fields:
                if i + size > end:
                    raise IndexError
                if fnum == 253 or (want and fnum in want):
                    base = btype & 0x1F
                    if base == 7:
                        vals[fnum] = data[i:i + size].split(b"\0", 1)[0].decode("utf-8", "replace")
                    elif base in _FIT_BASE:
                        code, bs, invalid = _FIT_BASE[base]
                        if size >= bs and size % bs == 0:
                            v = struct.unpack_from(endian + code, data, i)[0]
                            if v != invalid and not (isinstance(v, float) and not math.isfinite(v)):
                                vals[fnum] = v
                i += size
            if devsize:
                if i + devsize > end:
                    raise IndexError
                i += devsize
                info["dev"] += 1
            if 253 in vals:
                last_ts = vals[253]
            elif ts is not None:
                vals[253] = ts
            _fit_message(gnum, vals, pts, wpts, info)
    except (IndexError, struct.error):
        if info["summary"]:
            # the activity/session summary (written when recording stops) was already read
            doc.note(f"FIT data after the activity summary could not be decoded (from about byte {i} of "
                     f"{end}); every record before the summary was read, so the activity looks complete.")
        else:
            doc.note(f"FIT data ended unexpectedly near byte {i}; read the records before that point. "
                     "The end of the activity may be missing.")


def _fit_message(gnum, v, pts, wpts, info):
    if gnum == 20:
        if 0 not in v or 1 not in v:
            info["nopos"] += 1
            return
        lat, lon = v[0] * SEMI, v[1] * SEMI
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            info["nopos"] += 1
            return
        ele = v[78] / 5.0 - 500 if 78 in v else (v[2] / 5.0 - 500 if 2 in v else None)
        t = float(v[253] + FIT_EPOCH) if 253 in v else None
        p = Point(lat, lon, ele, t)
        ext = [x for x in (tpx_extension(hr=v.get(3), cad=v.get(4), atemp=v.get(13)),
                           power_extension(v.get(7))) if x is not None]
        if 7 in v:
            info["power"] += 1
        if ext:
            p.ext = ext
        pts.append(p)
    elif gnum == 32:
        if 2 in v and 3 in v:
            f = {"name": v.get(6) or "Course point"}
            if 5 in v:
                f["type"] = _COURSE_POINT.get(v[5], str(v[5]))
            t = float(v[1] + FIT_EPOCH) if 1 in v else None
            wpts.append(Point(v[2] * SEMI, v[3] * SEMI, None, t, f))
    elif gnum == 29:
        if 1 in v and 2 in v:
            lat, lon = v[1] * SEMI, v[2] * SEMI
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                ele = v[4] / 5.0 - 500 if 4 in v else None
                t = float(v[253] + FIT_EPOCH) if 253 in v else None
                wpts.append(Point(lat, lon, ele, t, {"name": (v.get(0) or "").strip() or "Location"}))
    elif gnum in (18, 34):  # session / activity summary
        info["summary"] = True
    elif gnum == 0:
        info["file_type"] = v.get(0)
    elif gnum == 31:
        info["course_name"] = v.get(5) or info["course_name"]


# ---------------------------------------------------------------- writing

def bounds(doc):
    """(minlat, minlon, maxlat, maxlon, crosses_antimeridian) or None."""
    pts = list(doc.all_points()) + doc.waypoints
    if not pts:
        return None
    lats = [p.lat for p in pts]
    lons = sorted(p.lon for p in pts)
    # smallest longitude window: look for the largest gap between sorted longitudes
    gap, gi = 360 - (lons[-1] - lons[0]), -1
    for k in range(len(lons) - 1):
        g = lons[k + 1] - lons[k]
        if g > gap:
            gap, gi = g, k
    if gi >= 0:  # the window wraps across +-180
        return min(lats), lons[gi + 1], max(lats), lons[gi], True
    return min(lats), lons[0], max(lats), lons[-1], False


class _XmlOut:
    """Serializes extension elements; gives every namespace URI its own prefix."""
    RESERVED = {"xsi", "xml", "xmlns"}

    def __init__(self, nsmap):
        self.preferred = dict(nsmap)  # uri -> prefix seen in the source (may collide across files)
        self.assigned = {}            # uri -> prefix actually written
        self.owner = {}               # prefix -> uri

    @property
    def used(self):
        return self.assigned

    def _prefix_for(self, uri):
        if uri in self.assigned:
            return self.assigned[uri]
        want = self.preferred.get(uri) or ("gpxtpx" if uri == TPX else "ns")
        if not re.match(r"^[A-Za-z_][\w.-]*$", want) or want.lower().startswith("xml"):
            want = "ns"
        prefix, k = want, 1
        while prefix in self.owner or prefix in self.RESERVED or (prefix == "ns"):
            k += 1
            prefix = f"{want}{k}"
        self.assigned[uri] = prefix
        self.owner[prefix] = uri
        return prefix

    def qname(self, tag):
        if not tag.startswith("{"):
            return tag
        uri, local = tag[1:].split("}", 1)
        if uri in (GPX11, GPX10):
            return local
        if uri == XML_NS:
            return "xml:" + local
        return f"{self._prefix_for(uri)}:{local}"

    def element(self, el, out):
        if not isinstance(el.tag, str):
            return
        tag = self.qname(el.tag)
        attrs = "".join(f" {self.qname(k)}={quoteattr(v)}" for k, v in el.attrib.items())
        text = el.text if el.text and el.text.strip() else ""
        kids = [c for c in el if isinstance(c.tag, str)]
        if not kids and not text:
            out.append(f"<{tag}{attrs}/>")
            return
        out.append(f"<{tag}{attrs}>{escape(text)}")
        for c in kids:
            self.element(c, out)
            if c.tail and c.tail.strip():
                out.append(escape(c.tail))
        out.append(f"</{tag}>")


def _w_simple(out, tag, text):
    out.append(f"<{tag}>{escape(str(text))}</{tag}>")


def _w_point(out, tag, p, fc, fe, xo):
    head = f'<{tag} lat="{fc(p.lat)}" lon="{fc(p.lon)}"'
    if p.fields is None and p.links is None and p.ext is None:
        if p.ele is None and p.time is None:
            out.append(head + "/>")
            return
        s = head + ">"
        if p.ele is not None:
            s += f"<ele>{fe(p.ele)}</ele>"
        if p.time is not None:
            s += f"<time>{format_time(p.time)}</time>"
        out.append(s + f"</{tag}>")
        return
    parts = [head + ">"]
    if p.ele is not None:
        parts.append(f"<ele>{fe(p.ele)}</ele>")
    if p.time is not None:
        parts.append(f"<time>{format_time(p.time)}</time>")
    f = p.fields or {}
    for k in WPT_BEFORE_LINK:
        if f.get(k) not in (None, ""):
            _w_simple(parts, k, f[k])
    for ln in p.links or ():
        xo.element(ln, parts)
    for k in WPT_AFTER_LINK:
        if f.get(k) not in (None, ""):
            _w_simple(parts, k, f[k])
    if p.ext:
        parts.append("<extensions>")
        for x in p.ext:
            xo.element(x, parts)
        parts.append("</extensions>")
    parts.append(f"</{tag}>")
    out.append("".join(parts))


def _w_line_head(out, line, xo):
    for k in LINE_BEFORE_LINK:
        if line.fields.get(k):
            _w_simple(out, k, line.fields[k])
    for ln in line.links:
        xo.element(ln, out)
    for k in LINE_AFTER_LINK:
        if line.fields.get(k):
            _w_simple(out, k, line.fields[k])
    if line.ext:
        out.append("<extensions>")
        for x in line.ext:
            xo.element(x, out)
        out.append("</extensions>")


def to_gpx(doc, precision=7, creator=None):
    fc, fe = num_fmt(precision), num_fmt(2)
    xo = _XmlOut(doc.nsmap)
    body = []
    meta_out = []
    for el in doc.metadata:
        if _local(el.tag) == "extensions":
            continue
        xo.element(el, meta_out)
    b = bounds(doc)
    if b:
        meta_out.append(f'<bounds minlat="{fc(b[0])}" minlon="{fc(b[1])}" maxlat="{fc(b[2])}" maxlon="{fc(b[3])}"/>')
    for el in doc.metadata:
        if _local(el.tag) == "extensions":
            xo.element(el, meta_out)
    if meta_out:
        body.append("<metadata>" + "".join(meta_out) + "</metadata>")
    for w in doc.waypoints:
        _w_point(body, "wpt", w, fc, fe, xo)
    for line in doc.lines:
        if line.kind != "rte":
            continue
        for seg in line.segments:
            head = []
            _w_line_head(head, line, xo)
            body.append("<rte>" + "".join(head))
            for p in seg:
                _w_point(body, "rtept", p, fc, fe, xo)
            body.append("</rte>")
    for line in doc.lines:
        if line.kind == "rte":
            continue
        head = []
        _w_line_head(head, line, xo)
        body.append("<trk>" + "".join(head))
        for seg in line.segments:
            if not seg:
                continue
            body.append("<trkseg>")
            for p in seg:
                _w_point(body, "trkpt", p, fc, fe, xo)
            body.append("</trkseg>")
        body.append("</trk>")
    if doc.ext:
        parts = ["<extensions>"]
        for x in doc.ext:
            xo.element(x, parts)
        body.append("".join(parts + ["</extensions>"]))
    ns_decl = "".join(f" xmlns:{p}={quoteattr(u)}" for u, p in sorted(xo.used.items(), key=lambda kv: kv[1]))
    creator = creator or doc.creator or "gpx-file-fixer"
    head = ['<?xml version="1.0" encoding="UTF-8"?>',
            f'<gpx version="1.1" creator={quoteattr(creator)} xmlns="{GPX11}"'
            f' xmlns:xsi="{XSI}"{ns_decl}'
            f' xsi:schemaLocation="{GPX11} http://www.topografix.com/GPX/1/1/gpx.xsd">']
    return "\n".join(head + body + ["</gpx>", ""])


def to_geojson(doc, precision=7):
    r = lambda v: round(v, precision)  # noqa: E731

    def coord(p):
        return [r(p.lon), r(p.lat)] + ([round(p.ele, 2)] if p.ele is not None else [])
    feats = []
    for line in doc.lines:
        segs = [s for s in line.segments if s]
        props = {k: v for k, v in line.fields.items() if v}
        props["gpx_type"] = line.kind
        has_t = any(p.time is not None for s in segs for p in s)
        if len(segs) == 1:
            g = {"type": "LineString", "coordinates": [coord(p) for p in segs[0]]}
            if has_t:
                props["coordTimes"] = [format_time(p.time) if p.time is not None else None for p in segs[0]]
        else:
            g = {"type": "MultiLineString", "coordinates": [[coord(p) for p in s] for s in segs]}
            if has_t:
                props["coordTimes"] = [[format_time(p.time) if p.time is not None else None for p in s]
                                       for s in segs]
        feats.append({"type": "Feature", "properties": props, "geometry": g})
    for w in doc.waypoints:
        props = {k: v for k, v in (w.fields or {}).items() if v}
        if w.time is not None:
            props["time"] = format_time(w.time)
        feats.append({"type": "Feature", "properties": props, "geometry": {"type": "Point", "coordinates": coord(w)}})
    out = {"type": "FeatureCollection"}
    if doc.name:
        out["name"] = doc.name
    out["features"] = feats
    return json.dumps(out, separators=(",", ":"), ensure_ascii=False) + "\n"


def to_kml(doc, precision=7):
    fc, fe = num_fmt(precision), num_fmt(2)

    def c(p):
        return f"{fc(p.lon)},{fc(p.lat)}" + (f",{fe(p.ele)}" if p.ele is not None else "")
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           f'<kml xmlns="{KML_NS}" xmlns:gx="{GX_NS}">', "<Document>"]
    if doc.name:
        out.append(f"<name>{escape(doc.name)}</name>")
    for line in doc.lines:
        segs = [s for s in line.segments if s]
        out.append("<Placemark>")
        if line.name:
            out.append(f"<name>{escape(line.name)}</name>")
        if line.fields.get("desc"):
            out.append(f"<description>{escape(line.fields['desc'])}</description>")
        timed = all(p.time is not None for s in segs for p in s)
        geoms = []
        for s in segs:
            if timed:
                g = ["<gx:Track>"] + [f"<when>{format_time(p.time)}</when>" for p in s]
                g += [f"<gx:coord>{fc(p.lon)} {fc(p.lat)}" + (f" {fe(p.ele)}" if p.ele is not None else "")
                      + "</gx:coord>" for p in s]  # no elevation: omit it, never write a fake 0
                geoms.append("\n".join(g + ["</gx:Track>"]))
            else:
                geoms.append("<LineString><tessellate>1</tessellate><coordinates>\n"
                             + "\n".join(c(p) for p in s) + "\n</coordinates></LineString>")
        if len(geoms) == 1:
            out.append(geoms[0])
        else:
            out.append("<gx:MultiTrack>" if timed else "<MultiGeometry>")
            out.extend(geoms)
            out.append("</gx:MultiTrack>" if timed else "</MultiGeometry>")
        out.append("</Placemark>")
    for w in doc.waypoints:
        out.append("<Placemark>")
        if w.name:
            out.append(f"<name>{escape(w.name)}</name>")
        if (w.fields or {}).get("desc"):
            out.append(f"<description>{escape(w.fields['desc'])}</description>")
        out.append(f"<Point><coordinates>{c(w)}</coordinates></Point></Placemark>")
    out += ["</Document>", "</kml>", ""]
    return "\n".join(out)


def write_file(doc, path, precision=7, creator=None):
    """Write doc to path (format from the extension). Returns the list of notes about lost data."""
    ext = os.path.splitext(path)[1].lower()
    lost = []
    n_ext = sum(1 for p in doc.all_points() if p.ext) + sum(1 for w in doc.waypoints if w.ext)
    if ext == ".gpx":
        text = to_gpx(doc, precision, creator)
        if any(ln.kind == "rte" and len(ln.segments) > 1 for ln in doc.lines):
            lost.append("A route with several parts was written as several <rte> elements "
                        "(GPX routes have no segments).")
    elif ext in (".geojson", ".json"):
        text = to_geojson(doc, precision)
    elif ext in (".kml", ".kmz"):
        text = to_kml(doc, precision)
    else:
        raise GpxError(f"cannot write {ext or 'files without an extension'}; use one of {', '.join(WRITABLE)}")
    if ext in (".kml", ".kmz"):
        pts = list(doc.all_points())
        missing = sum(1 for p in pts if p.ele is None)
        timed = any(all(p.time is not None for s in ln.segments for p in s) for ln in doc.lines)
        if missing and missing < len(pts) and timed:
            lost.append(f"{missing:,} point(s) have no elevation; their KML gx:coord is written without "
                        "altitude (no value is invented). Some viewers may draw them at ground level.")
    if ext != ".gpx":
        if n_ext:
            lost.append(f"Extensions on {n_ext} point(s) (heart rate, cadence, device data) are not "
                        f"written to {ext[1:].upper()}; keep a GPX copy if you need them.")
        if doc.metadata and any(_local(e.tag) not in ("name",) for e in doc.metadata):
            lost.append(f"GPX metadata other than the name is not written to {ext[1:].upper()}.")
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    if ext == ".kmz":
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("doc.kml", text)
    else:
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    return lost


# ---------------------------------------------------------------- analysis

def median(vals):
    s = sorted(vals)
    if not s:
        return 0.0
    m = len(s) // 2
    return s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2


def find_spikes(seg, max_speed_kmh=200.0, max_jump_m=500.0):
    """Indices of points that jump out and straight back (GPS spikes)."""
    n = len(seg)
    if n < 3:
        return []
    steps = [dist(a, b) for a, b in zip(seg, seg[1:])]
    med = median(steps)
    vmax = max_speed_kmh / 3.6
    out = []

    def implausible(i, j, d):
        a, b = seg[i], seg[j]
        if a.time is not None and b.time is not None and b.time != a.time:
            return d / abs(b.time - a.time) > vmax
        return d > max_jump_m and d > 10 * med

    for i in range(1, n - 1):
        d1, d2 = steps[i - 1], steps[i]
        if not (implausible(i - 1, i, d1) and implausible(i, i + 1, d2)):
            continue
        if dist(seg[i - 1], seg[i + 1]) < 0.5 * min(d1, d2):
            out.append(i)
    # Short excursions: 2 or 3 consecutive bad fixes far away, then back. Every excursion point must be
    # implausibly far from BOTH anchors (the good points before and after it), and the anchors must be
    # close together, so a fast straight run or a sharp switchback at plausible speed is never matched.
    taken = set(out)
    for k in (2, 3):
        for i in range(1, n - k):
            j = i + k  # anchors i - 1 and j, excursion i .. j - 1
            idx = range(i, j)
            if taken.intersection(idx):
                continue
            d_in, d_out = steps[i - 1], steps[j - 1]
            if dist(seg[i - 1], seg[j]) >= 0.5 * min(d_in, d_out):
                continue
            if all(implausible(i - 1, m, dist(seg[i - 1], seg[m])) and implausible(m, j, dist(seg[m], seg[j]))
                   for m in idx):
                out.extend(idx)
                taken.update(idx)
    out.sort()
    # A first or last fix far away from an otherwise plausible track. Only judged with timestamps:
    # without them a long first or last leg is normal in planned routes, so the ends are kept.
    def timed(i, j):
        return seg[i].time is not None and seg[j].time is not None and seg[i].time != seg[j].time
    if timed(0, 1) and timed(1, 2) and implausible(0, 1, steps[0]) and not implausible(1, 2, steps[1]):
        out.insert(0, 0)
    if timed(n - 2, n - 1) and timed(n - 3, n - 2) and implausible(n - 2, n - 1, steps[-1]) \
            and not implausible(n - 3, n - 2, steps[-2]):
        out.append(n - 1)
    return out


def find_ele_spikes(seg, max_jump_m=75.0):
    """Indices whose elevation jumps away from both neighbors and back (bad altimeter or GPS fix)."""
    out = []
    for i in range(1, len(seg) - 1):
        a, b, c = seg[i - 1], seg[i], seg[i + 1]
        if a.ele is None or b.ele is None or c.ele is None:
            continue
        d1, d2 = b.ele - a.ele, b.ele - c.ele
        if (d1 > 0) != (d2 > 0):
            continue
        if abs(d1) > max(max_jump_m, dist(a, b)) and abs(d2) > max(max_jump_m, dist(b, c)) \
                and abs(a.ele - c.ele) < max_jump_m / 2:
            out.append(i)
    return out


def stats(doc, gap_minutes=5.0, jump_m=1000.0, ele_threshold=5.0):
    """Statistics used by every report."""
    s = {"format": doc.source_format, "creator": doc.creator,
         "tracks": sum(1 for ln in doc.lines if ln.kind == "trk"),
         "routes": sum(1 for ln in doc.lines if ln.kind == "rte"),
         "segments": sum(len(ln.segments) for ln in doc.lines),
         "points": doc.point_count(), "waypoints": len(doc.waypoints)}
    distance = gain = loss = gain_raw = loss_raw = 0.0
    eles, times = [], []
    gaps, out_of_order, spikes, ele_spikes, dups, with_ext = [], 0, 0, 0, 0, 0
    lines = []
    for li, line in enumerate(doc.lines):
        ld = 0.0
        lt = []
        for si, seg in enumerate(line.segments):
            sd = 0.0
            for k in range(1, len(seg)):
                a, b = seg[k - 1], seg[k]
                d = dist(a, b)
                sd += d
                dt = (b.time - a.time) if a.time is not None and b.time is not None else None
                if dt is not None and dt < 0:
                    out_of_order += 1
                if d < 0.05 and (dt is None or dt == 0) and a.ele == b.ele:
                    dups += 1
                if (dt is not None and dt > gap_minutes * 60) or d > jump_m:
                    gaps.append({"track": li + 1, "segment": si + 1, "point": k + 1,
                                 "gap_s": dt, "jump_m": round(d, 1)})
            distance += sd
            ld += sd
            se = [p.ele for p in seg if p.ele is not None]
            g, lo = gain_loss(se, ele_threshold)
            gain += g
            loss += lo
            for x, y in zip(se, se[1:]):
                if y > x:
                    gain_raw += y - x
                else:
                    loss_raw += x - y
            eles.extend(se)
            st = [p.time for p in seg if p.time is not None]
            times.extend(st)
            lt.extend(st)
            spikes += len(find_spikes(seg))
            ele_spikes += len(find_ele_spikes(seg))
            with_ext += sum(1 for p in seg if p.ext)
        lines.append({"kind": "track" if line.kind == "trk" else "route", "name": line.name,
                      "segments": len(line.segments), "points": sum(len(x) for x in line.segments),
                      "distance_m": round(ld, 1),
                      "start": format_time(min(lt)) if lt else None, "end": format_time(max(lt)) if lt else None})
    # jumps between consecutive segments / lines
    joins = []
    prev = None
    for li, line in enumerate(doc.lines):
        for si, seg in enumerate(line.segments):
            if prev is not None and seg:
                a, b = prev[2][-1], seg[0]
                joins.append({"from": f"track {prev[0] + 1} segment {prev[1] + 1}",
                              "to": f"track {li + 1} segment {si + 1}",
                              "jump_m": round(dist(a, b), 1),
                              "gap_s": (b.time - a.time) if a.time is not None and b.time is not None else None})
            if seg:
                prev = (li, si, seg)
    b = bounds(doc)
    s.update({
        "distance_m": round(distance, 1), "gain_m": round(gain, 1), "loss_m": round(loss, 1),
        "gain_raw_m": round(gain_raw, 1), "loss_raw_m": round(loss_raw, 1),
        "ele_points": len(eles), "min_ele_m": round(min(eles), 1) if eles else None,
        "max_ele_m": round(max(eles), 1) if eles else None,
        "time_points": len(times),
        "start": format_time(min(times)) if times else None,
        "end": format_time(max(times)) if times else None,
        "duration_s": round(max(times) - min(times), 1) if times else None,
        "times_out_of_order": out_of_order, "gaps": gaps[:20], "gap_count": len(gaps),
        "joins": joins, "spikes": spikes, "elevation_spikes": ele_spikes, "duplicates": dups,
        "points_with_extensions": with_ext,
        "bounds": {"minlat": b[0], "minlon": b[1], "maxlat": b[2], "maxlon": b[3]} if b else None,
        "crosses_antimeridian": bool(b and b[4]),
        "lines": lines, "notes": list(doc.notes),
    })
    return s


BRIEF = ("points", "tracks", "routes", "segments", "waypoints", "distance_m", "gain_m", "loss_m",
         "ele_points", "time_points", "start", "end")


def brief(s, path=None):
    out = {k: s.get(k) for k in BRIEF}
    if path and os.path.exists(path):
        out["file_bytes"] = os.path.getsize(path)
    return out


# ---------------------------------------------------------------- formatting

def fmt_int(n):
    return f"{n:,}" if n is not None else "-"


def fmt_dist(m):
    if m is None:
        return "-"
    if abs(m) < 1000:
        return f"{m:,.0f} m ({m * FT_PER_M:,.0f} ft)"
    return f"{m / 1000:,.2f} km ({m / M_PER_MI:,.2f} mi)"


def fmt_ele(m):
    return "-" if m is None else f"{m:,.0f} m ({m * FT_PER_M:,.0f} ft)"


def fmt_dur(s):
    if s is None:
        return "-"
    s = int(round(s))
    d, rem = divmod(s, 86400)
    h, rem = divmod(rem, 3600)
    m, sec = divmod(rem, 60)
    core = f"{h}:{m:02d}:{sec:02d}"
    return f"{d} d {core}" if d else core


def fmt_bytes(n):
    if n is None:
        return "-"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:,.0f} {unit}" if unit == "B" else f"{n:,.1f} {unit}"
        n /= 1024.0


def _delta(a, b, kind):
    if kind is None or a is None or b is None or a == b:
        return ""
    d = b - a
    sign = "+" if d > 0 else "-"
    if kind == "int":
        return f" ({sign}{abs(d):,})"
    if kind == "dist":
        txt = f"{abs(d):,.0f}"
        return "" if txt == "0" else f" ({sign}{txt} m)"
    if kind == "bytes":
        pct = abs(d) / max(a, 1) * 100
        return f" ({sign}{pct:.0f}%)" if f"{pct:.0f}" != "0" else f" ({sign}<1%)"
    return ""


def compare_table(before, after):
    rows = [("Track points", "points", fmt_int, "int"),
            ("Tracks / routes", None, None, None),
            ("Segments", "segments", fmt_int, "int"),
            ("Waypoints", "waypoints", fmt_int, "int"),
            ("Distance", "distance_m", fmt_dist, "dist"),
            ("Elevation gain (smoothed)", "gain_m", fmt_ele, "dist"),
            ("Elevation loss (smoothed)", "loss_m", fmt_ele, "dist"),
            ("Points with elevation", "ele_points", fmt_int, "int"),
            ("Points with time", "time_points", fmt_int, "int"),
            ("Start time", "start", str, None),
            ("End time", "end", str, None),
            ("File size", "file_bytes", fmt_bytes, "bytes")]
    out = ["| | Before | After |", "|---|---|---|"]
    for label, key, f, kind in rows:
        if key is None:
            out.append(f"| {label} | {before.get('tracks')} / {before.get('routes')} | "
                       f"{after.get('tracks')} / {after.get('routes')} |")
            continue
        a, b = before.get(key), after.get(key)
        if a is None and b is None:
            continue
        out.append(f"| {label} | {f(a) if a is not None else '-'} | "
                   f"{f(b) if b is not None else '-'}{_delta(a, b, kind)} |")
    return out


def render_report(rep):
    """Markdown for a standard operation report."""
    out = [f"## {rep['title']}", ""]
    if rep.get("inputs"):
        out.append("Input: " + ", ".join(f"`{p}`" for p in rep["inputs"]))
    if rep.get("outputs"):
        out.append("Output: " + ", ".join(f"`{p}`" for p in rep["outputs"]))
    out.append("")
    if rep.get("before") and rep.get("after"):
        out += compare_table(rep["before"], rep["after"]) + [""]
    if rep.get("parts"):
        out += ["| Part | File | Points | Distance | Start | End |", "|---|---|---|---|---|---|"]
        for k, p in enumerate(rep["parts"], 1):
            out.append(f"| {k} | `{os.path.basename(p['file'])}` | {fmt_int(p['points'])} | "
                       f"{fmt_dist(p['distance_m'])} | {p.get('start') or '-'} | {p.get('end') or '-'} |")
        out.append("")
    if rep.get("changes"):
        out.append("### What changed")
        out += [f"- {c}" for c in rep["changes"]] + [""]
    if rep.get("warnings"):
        out.append("### Warnings")
        out += [f"- {w}" for w in rep["warnings"]] + [""]
    return "\n".join(out).rstrip() + "\n"


# ---------------------------------------------------------------- CLI helpers

class Parser(argparse.ArgumentParser):
    """argparse with exit code 1 for usage errors (2 is reserved for network failures)."""

    def error(self, message):
        self.print_usage(sys.stderr)
        sys.stderr.write(f"{self.prog}: error: {message}\n")
        sys.exit(EXIT_INPUT)


def parser(description, epilog=None):
    p = Parser(description=description, epilog=epilog, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--json", action="store_true", help="print a JSON report instead of markdown")
    p.add_argument("--version", action="version", version=f"gpx-file-fixer {VERSION}")
    return p


def add_output_args(p, single=True):
    if single:
        p.add_argument("-o", "--output", help="output file (.gpx, .geojson, .kml or .kmz); "
                                              "default: next to the input with a suffix")
    p.add_argument("--precision", type=int, default=7, metavar="N",
                   help="decimal places for lat/lon (default 7, about 1 cm; 5 is about 1 m)")
    p.add_argument("--overwrite-input", action="store_true",
                   help="allow the output to replace an input file (off by default)")


def die(msg, as_json=False, code=EXIT_INPUT):
    if as_json:
        print(json.dumps({"error": msg, "exit_code": code}))
    sys.stderr.write(f"Error: {msg}\n")
    sys.exit(code)


def load(path, as_json=False, need_points=True):
    try:
        doc = read_file(path)
    except GpxError as e:
        die(f"{path}: {e}", as_json)
    if need_points and doc.point_count() == 0:
        what = f" (it has {len(doc.waypoints)} waypoint(s) only)" if doc.waypoints else ""
        die(f"{path} has no track or route points{what}", as_json)
    return doc


def default_output(inp, suffix, ext=".gpx"):
    stem = os.path.splitext(inp)[0]
    return f"{stem}-{suffix}{ext}"


def check_output(out, inputs, args):
    ext = os.path.splitext(out)[1].lower()
    if ext not in WRITABLE:
        die(f"cannot write {ext or 'a file without extension'}: use .gpx, .geojson, .kml or .kmz", args.json)
    for i in inputs:
        if os.path.abspath(out) == os.path.abspath(i) and not getattr(args, "overwrite_input", False):
            die(f"output {out} would overwrite the input; choose another -o or pass --overwrite-input", args.json)


def save(doc, out, args, rep):
    try:
        lost = write_file(doc, out, getattr(args, "precision", 7))
    except (GpxError, OSError) as e:
        die(f"could not write {out}: {e}", args.json)
    rep.setdefault("warnings", []).extend(lost)
    rep.setdefault("outputs", []).append(out)


def after_brief(out, rep=None):
    """'After' figures measured by reading the written file back, so writer losses show up."""
    try:
        d = read_file(out)
    except GpxError as e:
        if rep is not None:
            rep.setdefault("warnings", []).append(f"The output could not be read back for checking: {e}")
        return {"file_bytes": file_size(out)}
    return brief(stats(d), out)


def emit(rep, as_json, renderer=render_report):
    if as_json:
        print(json.dumps(rep, indent=2, ensure_ascii=False))
    else:
        sys.stdout.write(renderer(rep))


def file_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None
