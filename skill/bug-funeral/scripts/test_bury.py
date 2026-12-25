"""Run with: python3 -m unittest test_bury   (from this folder)"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("bury.py")


def grave(**changes):
    base = {
        "name": "The Pagination That Was Always Off by One",
        "born": "2026-01-10",
        "died": "2026-03-01",
        "cause": "The offset was computed from a 1-based page number.",
        "killer": "a1b2c3d",
        "repo": "shop",
        "files": ["src/a.ts"],
        "epitaph": "It skipped one row, and then our hearts.",
        "eulogy": " ".join(["word"] * 60),
        "last_words": "Expected 10 items, received 9",
        "lesson": "Test the first and last page.",
    }
    base.update(changes)
    return base


class BuryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / "yard"
        self.json = self.dir / "graves.json"
        self.page = self.dir / "index.html"

    def run_script(self, *args, stdin=b""):
        env = {**os.environ, "BUG_GRAVEYARD": str(self.dir)}
        env.pop("PYTHONUTF8", None)
        env["PYTHONIOENCODING"] = "cp1252"  # the script must not depend on the console
        return subprocess.run([sys.executable, str(SCRIPT), *args], input=stdin,
                              capture_output=True, env=env)

    def add(self, **changes):
        return self.run_script("add", stdin=json.dumps(grave(**changes)).encode())

    def add_ok(self, **changes):
        result = self.add(**changes)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        return self.stored()[-1]

    def stored(self):
        return json.loads(self.json.read_text("utf-8"))

    def page_data(self):
        html = self.page.read_text("utf-8")
        return json.loads(re.search(r'id="data">(.*?)</script>', html, re.S)[1])

    def assertRefused(self, result, phrase):
        message = result.stderr.decode("utf-8").strip()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(phrase, message)
        self.assertEqual(len(message.splitlines()), 1, message)

    # add
    def test_add_stores_grave_and_builds_page(self):
        g = self.add_ok()
        self.assertRegex(g["id"], r"^[0-9a-f]{10}$")
        self.assertEqual(g["style"], "crematorium")
        self.assertIsNone(g["rises_from"])
        self.assertEqual(self.page_data()["graves"][0]["days"], 50)

    def test_each_missing_field_is_refused_without_writing(self):
        for field in grave():
            with self.subTest(field):
                g = grave()
                del g[field]
                self.assertRefused(self.run_script("add", stdin=json.dumps(g).encode()), field)
        self.assertFalse(self.dir.exists())

    def test_bad_values_are_refused(self):
        cases = [
            ({"born": "2026-03-02"}, "reversed"),
            ({"died": "2026-02-30"}, "died"),
            ({"died": "20260301"}, "died"),
            ({"name": "  "}, "name"),
            ({"name": "\ud800"}, "Unicode"),
            ({"files": []}, "files"),
            ({"files": "src/a.ts"}, "files"),
            ({"killer": "HEAD"}, "killer"),
            ({"style": "viking"}, "style"),
            ({"id": "mine"}, "Unknown field"),
            ({"rises_from": "nope"}, "does not exist"),
            ({"epitaph": "word " * 21}, "21 words"),
            ({"eulogy": "too short"}, "2 words"),
            ({"style": "straw-mat"}, "60"),
        ]
        for changes, phrase in cases:
            with self.subTest(changes):
                self.assertRefused(self.add(**changes), phrase)
        self.assertFalse(self.json.exists())

    def test_invalid_stdin_is_refused(self):
        for raw in (b"", b"{", b"\xff\xfe", b"[]", b"null"):
            with self.subTest(raw):
                self.assertNotEqual(self.run_script("add", stdin=raw).returncode, 0)
        self.assertFalse(self.dir.exists())

    def test_unknown_birth_and_last_words_are_allowed(self):
        self.add_ok(born=None, last_words=None)
        data = self.page_data()
        self.assertIsNone(data["graves"][0]["days"])
        self.assertIsNone(data["stats"]["average_days"])

    def test_same_commit_cannot_be_buried_twice(self):
        self.add_ok()
        before = self.json.read_bytes()
        self.assertRefused(self.add(), "already has a grave")
        self.assertRefused(self.add(killer="A1B2C3D4E5"), "already has a grave")
        self.assertEqual(self.json.read_bytes(), before)
        self.add_ok(repo="blog")

    def test_non_ascii_survives(self):
        name = "Café naïveté 🪦"
        result = self.run_script("add", stdin=json.dumps(grave(name=name), ensure_ascii=False).encode())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.stored()[0]["name"], name)
        out = self.run_script("similar", "--repo", "shop", "--files", "src/a.ts")
        self.assertEqual(json.loads(out.stdout.decode("utf-8"))[0]["name"], name)

    # storage
    def test_backup_holds_previous_version_and_no_temp_files_remain(self):
        self.add_ok()
        before = self.json.read_bytes()
        self.add_ok(killer="bbbbbbb")
        self.assertEqual((self.dir / "graves.json.bak").read_bytes(), before)
        self.assertEqual(list(self.dir.glob("*.tmp")), [])

    def test_damaged_file_stops_everything_and_is_left_alone(self):
        self.add_ok()
        page = self.page.read_bytes()
        half = self.json.read_bytes()[:-20]
        for broken in (half, b"", b"{}", b"[{}]", b"[1]", b"\xff"):
            self.json.write_bytes(broken)
            for args in (("add",), ("build",), ("similar", "--repo", "shop", "--files", "x")):
                with self.subTest(broken=broken[:10], args=args):
                    stdin = json.dumps(grave(killer="ccccccc")).encode()
                    self.assertRefused(self.run_script(*args, stdin=stdin), "damaged")
                    self.assertEqual(self.json.read_bytes(), broken)
                    self.assertEqual(self.page.read_bytes(), page)

    # similar and rising
    def test_similar_needs_same_repo_and_shared_file(self):
        self.add_ok(files=["src/a.ts", "src/b.ts"])
        self.add_ok(killer="bbbbbbb", files=["src/c.ts"])
        self.add_ok(killer="ccccccc", repo="blog")
        out = self.run_script("similar", "--repo", "shop", "--files", ".\\src\\b.ts", "src/z.ts")
        found = json.loads(out.stdout)
        self.assertEqual([f["killer"] for f in found], ["a1b2c3d"])
        self.assertEqual(found[0]["shared_files"], ["src/b.ts"])

    def test_similar_in_empty_graveyard(self):
        out = self.run_script("similar", "--repo", "shop", "--files", "x")
        self.assertEqual((out.returncode, json.loads(out.stdout)), (0, []))
        self.assertFalse(self.dir.exists())

    def test_third_burial_and_statistics(self):
        one = self.add_ok(files=["src/a.ts", "src/b.ts"])
        two = self.add_ok(killer="bbbbbbb", died="2026-04-01", born="2026-03-22",
                          files=["src/a.ts", "src/c.ts"], rises_from=one["id"])
        self.assertRefused(self.add(killer="ccccccc", died="2026-05-01", rises_from=one["id"]), two["id"])
        self.add_ok(killer="ccccccc", died="2026-05-01", born=None, rises_from=two["id"])
        data = self.page_data()
        self.assertEqual(data["graves"][2]["past"], [two["id"], one["id"]])
        self.assertEqual(data["stats"], {
            "total": 3, "average_days": 30.0, "oldest_id": one["id"],
            "most_risen": {"repo": "shop", "file": "src/a.ts", "times": 2},
        })

    def test_cannot_rise_from_other_repo_or_the_future(self):
        old = self.add_ok()
        self.assertRefused(self.add(killer="bbbbbbb", repo="blog", rises_from=old["id"]), "different repo")
        self.assertRefused(self.add(killer="bbbbbbb", died="2026-02-01", rises_from=old["id"]), "died later")

    # page
    def test_build_on_empty_graveyard(self):
        result = self.run_script("build")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(self.page), result.stdout.decode())
        self.assertEqual(self.page_data()["graves"], [])
        self.assertFalse(self.json.exists())

    def test_hostile_text_cannot_become_markup(self):
        evil = "</script><script>alert(1)</script><img src=x onerror=alert(1)> \"'& __GRAVES__ <!--"
        self.add_ok(name=evil, cause=evil, repo=evil, files=[evil], epitaph=evil, lesson=evil,
                    last_words=evil, eulogy=evil + " word" * 55)
        html = self.page.read_text("utf-8")
        self.assertNotIn("<img", html)
        self.assertNotIn("alert(1)</script>", html)
        self.assertEqual(html.count("</script>"), 2)
        self.assertEqual(self.page_data()["graves"][0]["name"], evil)
        for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(sink, html)

    def test_page_loads_nothing_external(self):
        self.run_script("build")
        html = self.page.read_text("utf-8").replace("http://www.w3.org/2000/svg", "")
        self.assertNotRegex(html, r"https?://|@import|url\(")


if __name__ == "__main__":
    unittest.main()
