import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from PIL import Image

import refresh


class Publication(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(chdir(root))
        self.config = refresh.settings(root / "cache")
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute(
            "CREATE TABLE soulmark_icon (icon_id INTEGER, flash_icon_png BLOB)"
        )
        output = io.BytesIO()
        Image.new("RGBA", (3, 3), "red").save(output, "PNG")
        self.png = output.getvalue()
        self.db.executemany(
            "INSERT INTO soulmark_icon VALUES (?,?)",
            [(1, self.png), (2, self.png), (3, None)],
        )
        refresh.build(self.db, True, self.config, 0, 1)
        self.db.execute("ALTER TABLE soulmark_icon DROP COLUMN flash_icon_png")

    def manifest(self):
        return json.loads(Path("manifest.json").read_text())["icons"]

    def test_seed_and_independent_refresh(self):
        old = self.manifest()
        self.assertEqual(set(old), {"1", "2"})
        self.assertEqual(old["1"]["sha256"], refresh.digest(self.png))

        def fetch(key, previous, config):
            if key == 1:
                raise TimeoutError("unreachable")
            if key == 2:
                raise HTTPError("example", 410, "gone", {}, None)
            return refresh.entry(key, self.png, "a" * 64, config)

        with patch.object(refresh, "refresh", fetch):
            refresh.build(self.db, False, self.config, 0, 1)
        self.assertEqual(set(self.manifest()), {"1", "3"})
        self.assertEqual(old["1"], self.manifest()["1"])
        self.assertEqual(self.manifest()["3"]["swf_sha256"], "a" * 64)

    def test_corruption_and_unavailable(self):
        Path("effectIcon/2.png").write_bytes(b"corrupt")
        with patch.object(refresh, "refresh", side_effect=TimeoutError()):
            refresh.build(self.db, False, self.config, 0, 1)
        self.assertEqual(set(self.manifest()), {"1"})

    def test_unchanged_and_changed(self):
        swf = b"CWS" + bytes(80)
        previous = dict(self.manifest()["1"], swf_sha256=refresh.digest(swf))
        with patch.object(refresh, "urlopen", return_value=io.BytesIO(swf)):
            self.assertEqual(refresh.refresh(1, previous, self.config), previous)
        with (
            patch.object(refresh, "urlopen", return_value=io.BytesIO(swf + b"x")),
            patch.object(refresh, "_render_effect_icon_png") as render,
        ):
            render.return_value.data = self.png
            self.assertNotEqual(
                refresh.refresh(1, previous, self.config)["swf_sha256"],
                previous["swf_sha256"],
            )
            render.assert_called_once()

    def test_invalid_pixels(self):
        with self.assertRaises(ValueError):
            refresh.entry(1, b"bad", None, self.config)
        self.assertEqual(Path("effectIcon/1.png").read_bytes(), self.png)
