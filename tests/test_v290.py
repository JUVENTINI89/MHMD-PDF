"""2.9.0: نص السكانر (الجدول خلية خلية)، أولوية النسخ، ونافذة وحدة لكم ملف."""
import importlib
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class Layer(unittest.TestCase):
    def test_words_found_from_gaps(self):
        import scan_layer
        ink = np.zeros((20, 200), bool)
        for a, b in ((10, 40), (43, 60), (90, 120), (150, 190)):
            ink[5:15, a:b] = True
        self.assertEqual(scan_layer.word_spots(ink, 3, True), [(150, 190), (90, 120), (10, 60)])
        self.assertIsNone(scan_layer.word_spots(ink, 9, True))

    def test_tidy(self):
        from scan_layer import tidy
        self.assertEqual(tidy("العرض رقم )1"), "العرض رقم (1)")
        self.assertEqual(tidy("(مرفق رقم 5)"), "(مرفق رقم 5)")


class Turn(unittest.TestCase):
    def test_background_waits_for_copy(self):
        import turn
        order = []

        def background():
            turn.give_way()
            order.append("background")
        with turn.first():
            t = threading.Thread(target=background)
            t.start()
            time.sleep(.2)
            turn.give_way()                       # صاحب الأولوية ما ينتظر نفسه
            turn.keep(turn.give_way)()
            order.append("copy")
        t.join(3)
        self.assertEqual(order, ["copy", "background"])

    def test_never_hangs(self):
        import turn
        done = []
        with turn.first():
            t = threading.Thread(target=lambda: (turn.give_way(limit=.3), done.append(1)))
            t.start()
            t.join(3)
        self.assertEqual(done, [1])


class Spool(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = self.tmp.name
        import desktop
        self.d = importlib.reload(desktop)

    def tearDown(self):
        if self.old is None:
            os.environ.pop("LOCALAPPDATA")
        else:
            os.environ["LOCALAPPDATA"] = self.old
        importlib.reload(self.d)
        self.tmp.cleanup()

    def test_all_files_arrive_together(self):
        for name in ("a.pdf", "b.pdf", "a.pdf"):
            self.d.leave_files([name])
        paths, _, came = self.d.collect_files()
        self.assertTrue(came)
        self.assertEqual([Path(p).name for p in paths], ["a.pdf", "b.pdf"])
        self.assertEqual(self.d.collect_files(), ([], None, False))

    def test_leftovers_are_not_opened(self):
        note = self.d.leave_files(["old.pdf"])
        os.utime(note, (time.time() - 600,) * 2)
        self.assertEqual(self.d.collect_files()[0], [])
        self.assertFalse(note.exists())


if __name__ == "__main__":
    unittest.main()
