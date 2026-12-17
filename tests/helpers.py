"""Shared test helpers: paths, script runner, synthetic files."""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures")
SCRIPTS = os.path.abspath(os.path.join(HERE, "..", "skills", "gpx-file-fixer", "scripts"))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import gpxkit as gk  # noqa: E402


def fx(name):
    return os.path.join(FIX, name)


def slurp(path, binary=False):
    with open(path, "rb" if binary else "r", **({} if binary else {"encoding": "utf-8"})) as f:
        return f.read()


def run(module, *argv):
    """Run a script's main() in-process. Returns (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = module.main(list(argv)) or 0
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    return code, out.getvalue(), err.getvalue()


def run_json(module, *argv):
    code, out, err = run(module, *argv, "--json")
    return code, (json.loads(out) if out.strip() else None), err


def gpx_text(points, name="T", segments=None):
    """GPX 1.1 text from (lat, lon[, ele[, iso time]]) tuples (or several segments)."""
    segs = segments or [points]
    body = []
    for seg in segs:
        body.append("<trkseg>")
        for p in seg:
            inner = ""
            if len(p) > 2 and p[2] is not None:
                inner += f"<ele>{p[2]}</ele>"
            if len(p) > 3 and p[3] is not None:
                inner += f"<time>{p[3]}</time>"
            body.append(f'<trkpt lat="{p[0]}" lon="{p[1]}">{inner}</trkpt>')
        body.append("</trkseg>")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="test" '
            'xmlns="http://www.topografix.com/GPX/1/1"><trk><name>' + name + "</name>"
            + "".join(body) + "</trk></gpx>\n")


def iso(epoch):
    return gk.format_time(epoch)


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gpxfix-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def path(self, name):
        return os.path.join(self.tmp, name)

    def write(self, name, text):
        p = self.path(name)
        mode = "wb" if isinstance(text, bytes) else "w"
        with open(p, mode) as f:
            f.write(text)
        return p

    def copy(self, fixture):
        p = self.path(os.path.basename(fixture))
        shutil.copy(fx(fixture), p)
        return p
