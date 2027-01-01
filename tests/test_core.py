import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import server  # noqa: E402


class TestStyle(unittest.TestCase):
    def test_norm_style_defaults_and_clamps(self):
        st = server.norm_style({"top": "#abc", "bottom": "#112233", "width": 99, "height": 0.1,
                                "radius": 2, "glow": -3, "opacity": 5, "spacing": 0.3})
        self.assertEqual(st["top"], server.DEFAULT_STYLE["top"])
        self.assertEqual(st["bottom"], "#112233")
        self.assertEqual(st["width"], 8.0)
        self.assertEqual(st["height"], 0.25)
        self.assertEqual(st["radius"], 1.0)
        self.assertEqual(st["glow"], 0.0)
        self.assertEqual(st["opacity"], 1.0)
        self.assertEqual(st["spacing"], 0.5)

    def test_presets_valid(self):
        self.assertTrue(server.PRESETS)
        for p in server.PRESETS:
            self.assertIn("name", p)
            st = server.norm_style(p["style"])
            self.assertTrue(st["top"].startswith("#") and len(st["top"]) == 7)


class TestRender(unittest.TestCase):
    def test_png_header(self):
        png = server.render_icon_png({"top": "#FFFFFF", "bottom": "#FF0000"}, 64)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        w = int.from_bytes(png[16:20], "big")
        h = int.from_bytes(png[20:24], "big")
        self.assertEqual((w, h), (64, 64))
        self.assertGreater(len(png), 100)

    def test_make_iconset_and_icns(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            master = tmp / "master.png"
            master.write_bytes(server.render_icon_png(server.DEFAULT_STYLE, 128))
            iconset = tmp / "AppIcon.iconset"
            server.make_iconset(master, iconset)
            for _, name in server.ICON_SPECS:
                self.assertTrue((iconset / name).exists(), name)
            icns = tmp / "app.icns"
            p = subprocess.run(["/usr/bin/iconutil", "-c", "icns", str(iconset), "-o", str(icns)], capture_output=True)
            self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))
            self.assertGreater(icns.stat().st_size, 0)


class TestTiles(unittest.TestCase):
    def test_pads(self):
        self.assertEqual(server.make_pad_entries(0), [])
        self.assertEqual([e["tile-type"] for e in server.make_pad_entries(0.5)], ["small-spacer-tile"])
        self.assertEqual([e["tile-type"] for e in server.make_pad_entries(1.0)], ["spacer-tile"])
        self.assertEqual([e["tile-type"] for e in server.make_pad_entries(1.5)], ["spacer-tile", "small-spacer-tile"])
        self.assertEqual([e["tile-type"] for e in server.make_pad_entries(2.0)], ["spacer-tile", "spacer-tile"])

    def test_sep_id_from_entry(self):
        self.assertEqual(server.sep_id_from_entry({
            "tile-data": {"bundle-identifier": "com.local.dockseparator.sep-main.r15"}
        }), "sep-main")
        self.assertEqual(server.sep_id_from_entry({
            "tile-data": {"bundle-identifier": "com.oldvendor.dockseparator.sep-main.r2"}
        }), "sep-main")
        self.assertEqual(server.sep_id_from_entry({
            "tile-data": {"bundle-identifier": "com.local.dockseparator.test"}
        }), "sep-main")
        self.assertIsNone(server.sep_id_from_entry({"tile-data": {"bundle-identifier": "com.apple.finder"}}))

    def test_make_tile_entry(self):
        with tempfile.TemporaryDirectory() as td:
            app = Path(td) / "Test.app"
            app.mkdir()
            entry = server.make_tile_entry(1234567890, "sep-abc", app, 3)
            self.assertEqual(entry["tile-type"], "file-tile")
            self.assertEqual(entry["tile-data"]["bundle-identifier"], "com.local.dockseparator.sep-abc.r3")
            self.assertTrue(entry["tile-data"]["file-data"]["_CFURLString"].startswith("file://"))


class TestBundleBuild(unittest.TestCase):
    def test_compile_helpers(self):
        with tempfile.TemporaryDirectory() as td:
            old_asset = server.ASSET_DIR
            server.ASSET_DIR = Path(td) / "assets"
            try:
                dummy = server.compile_dummy_binary()
                seticon = server.compile_seticon_binary()
                self.assertTrue(dummy.exists() and dummy.stat().st_size > 0)
                self.assertTrue(seticon.exists() and seticon.stat().st_size > 0)
            finally:
                server.ASSET_DIR = old_asset

    def test_build_separator_bundle_without_finder_icon(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            old_sep, old_asset = server.SEP_DIR, server.ASSET_DIR
            old_seticon, old_dummy = server.compile_seticon_binary, server.compile_dummy_binary
            server.SEP_DIR = tmp / "separators"
            server.ASSET_DIR = tmp / "assets"
            dummy_bin = server.compile_dummy_binary()
            server.compile_dummy_binary = lambda: dummy_bin
            server.compile_seticon_binary = lambda: (_ for _ in ()).throw(RuntimeError("skip in test"))
            try:
                app = server.build_separator_bundle("sep-test", 1, server.DEFAULT_STYLE)
                self.assertTrue(app.exists())
                info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
                self.assertEqual(info["CFBundleIdentifier"], "com.local.dockseparator.sep-test.r1")
                self.assertTrue((app / "Contents" / "MacOS" / "DockSeparator").exists())
                self.assertTrue((app / "Contents" / "Resources" / "SeparatorIcon.icns").exists())
            finally:
                server.SEP_DIR = old_sep
                server.ASSET_DIR = old_asset
                server.compile_seticon_binary = old_seticon
                server.compile_dummy_binary = old_dummy


if __name__ == "__main__":
    unittest.main()
