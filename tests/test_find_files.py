"""find_files.py: the "no path given" helper. Written by skills-workbench/shared/sync_find_files.py; edit it there."""
import glob
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile

SCRIPTS = glob.glob(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "skills", "*", "scripts"))[0]
START = 'info.py'
OURS = 'ride.gpx'
OTHERS = ['notes.txt']
IN_ZIP = 'tracks/a.fit'
DATA = b'x'


def run(home, script, *args):
    env = dict(os.environ, HOME=home, USERPROFILE=home, PYTHONIOENCODING="cp1252")
    p = subprocess.run([sys.executable, os.path.join(SCRIPTS, script), *args], capture_output=True, cwd=home, env=env)
    return p.returncode, p.stdout.decode("utf-8"), p.stderr.decode("utf-8")


@unittest.skipIf(os.path.isdir("/mnt/user-data/uploads"), "chat uploads folder would be searched too")
class FindFiles(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home = os.path.realpath(t.name)
        self.dl = os.path.join(self.home, "Downloads")
        os.makedirs(self.dl)

    def put(self, name, data=DATA, age=0):
        p = os.path.join(self.dl, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        os.utime(p, (time.time() - age, time.time() - age))
        return p

    def found(self):
        code, out, err = run(self.home, "find_files.py", "--json")
        return code, [os.path.basename(r["path"]) for r in json.loads(out)["found"]]

    def test_first_script_with_no_file_lists_them(self):
        self.put(OURS)
        for name in OTHERS:
            self.put(name)
        code, out, err = run(self.home, START)
        self.assertEqual((0, ""), (code, err))
        self.assertIn(os.path.join(self.dl, OURS), out)
        self.assertIn(f"scripts/{START} ", out)
        self.assertEqual((0, [OURS]), self.found())
        self.assertEqual(json.loads(run(self.home, START, "--json")[1])["found"][0]["status"][:5], "ready")

    def test_nothing_there(self):
        code, out, err = run(self.home, START)
        self.assertEqual((1, ""), (code, err))
        self.assertIn("pass its path", out)

    def test_newest_first_and_emoji_name(self):
        self.put(OURS, age=5000)
        stem, ext = os.path.splitext(OURS)
        new = stem + " \U0001F600" + ext
        if OURS not in ("export.xml",):
            self.put(new)
        code, out, _ = run(self.home, "find_files.py", "--newest")
        self.assertEqual(0, code)
        self.assertIn(os.path.basename(out.strip()), (new, OURS))
        self.assertEqual(new if len(self.found()[1]) == 2 else OURS, os.path.basename(out.strip()))

    def test_half_downloaded(self):
        self.put(OURS + ".crdownload")
        code, out, _ = run(self.home, "find_files.py")
        self.assertEqual(1, code)
        self.assertIn("still downloading", out)

    @unittest.skipUnless(IN_ZIP, "this skill has no zip exports")
    def test_zip_is_recognized_by_what_is_inside(self):
        for name, inside in (("download.zip", IN_ZIP), ("other.zip", "readme.md")):
            with zipfile.ZipFile(os.path.join(self.dl, name), "w") as z:
                z.writestr(inside, "x")
        self.assertEqual(["download.zip"], self.found()[1])


class WindowsOutput(unittest.TestCase):
    def test_every_script_prints_utf8(self):
        for p in glob.glob(os.path.join(SCRIPTS, "*.py")):
            with open(p, encoding="utf-8") as f:
                text = f.read()
            if '\nif __name__ == "__main__":' in text:
                self.assertIn("reconfigure(encoding", text, os.path.basename(p))


if __name__ == "__main__":
    unittest.main()
