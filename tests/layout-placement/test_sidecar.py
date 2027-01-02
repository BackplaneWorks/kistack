"""Companion behavior with a format-preserving save and a migrating save."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import mock_open, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills/layout-placement/scripts"))
import sidecar


class Save(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.board = str(Path(tmp.name) / "board")
        self.file = Path(sidecar.path_of(self.board))
        self.v1 = {"format": sidecar.FORMAT, "version": 1, "items": {
            "c3": {"custom_properties": {"note": "kept"}, "extra": 1}}}
        self.file.write_text(json.dumps(self.v1))
        self.snap = sidecar.Snapshot(self.board, {"c3"})

    def save_with(self, text):
        real_open = open

        def read(name, *args):
            return mock_open(read_data=text)() if name == self.board else real_open(name, *args)

        with patch("builtins.open", side_effect=read):
            return sidecar.after_save(self.snap)

    def test_unchanged_v1(self):
        for board in ('(kicad_pcb)', '(kicad_pcb (footprint (uuid "r1") (custom_property "note" "kept")))'):
            self.assertIn("version 1", self.save_with(board))
            self.assertEqual(self.file.read_bytes(), self.snap.raw)

    def test_concurrent_v1_change(self):
        self.v1["items"]["c3"]["extra"] = 2
        changed = json.dumps(self.v1)
        self.file.write_text(changed)
        with self.assertRaisesRegex(ValueError, "changed"):
            sidecar.after_save(self.snap)
        self.assertEqual(self.file.read_text(), changed)

    def test_migrated_v2_still_checked(self):
        self.file.write_text(json.dumps({"format": sidecar.FORMAT, "version": 2,
                                         "extensions": {"c3": {"extra": 1}}}))
        for board in ('(kicad_pcb (footprint (uuid "r1") (custom_property "note" "kept")))',
                      '(kicad_pcb (footprint (uuid "c3") (pad (uuid "p") (custom_property "note" "kept"))))'):
            with self.assertRaisesRegex(ValueError, "lacks custom properties"):
                self.save_with(board)
        self.assertIn("moved", self.save_with('(kicad_pcb (footprint (custom_property "note" "kept") (uuid "c3")))'))

    def test_root_and_pad(self):
        props = {"root": {"r": "value"}, "p": {"note": "a (b)"}}
        text = '(kicad_pcb (property "r" "value") (footprint (uuid "c3") (pad (uuid p) (custom_property "note" "a (b)"))))'
        self.assertEqual(sidecar.lost_properties(props, text), [])
        # KiCad writes a literal tab inside the quoted value.
        props["p"]["note"] = "a\t(b)"
        self.assertEqual(sidecar.lost_properties(props, text.replace("a (b)", "a\t(b)")), [])


if __name__ == "__main__":
    unittest.main()
