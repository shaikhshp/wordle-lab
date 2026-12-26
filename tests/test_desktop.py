import os
import tempfile
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QLabel

from desktop import Window
from desktop_engine import position, ranked
from game_data import dataset


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.data = dataset()

    def test_native_controls(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch(
                "desktop.QSettings",
                return_value=QSettings(tmp + "/prefs.ini", QSettings.IniFormat),
            ),
        ):
            w = Window()
            self.assertEqual(w.tabs.count(), 6)
            icon = w.windowIcon().pixmap(48, 48).toImage()
            self.assertFalse(icon.isNull())
            # Sample above the letters in each of the nine tiles.
            for row in range(3):
                for col in range(3):
                    color = icon.pixelColor(16 * col + 8, 16 * row + 2)
                    self.assertEqual(color.name(), "#a6e3a1" if col <= row else "#45475a")
                    self.assertEqual(color.alpha(), 255)
            labels = w.findChildren(QLabel)
            (footer,) = [x for x in labels if "Sulaiman Shaikh" in x.text()]
            self.assertEqual(footer.text(), "Sulaiman Shaikh · Independent of the New York Times")
            self.assertFalse(w.tabs.isAncestorOf(footer))
            (credit,) = [x for x in labels if "AI assistance" in x.text()]
            self.assertTrue(w.settings_page.isAncestorOf(credit))
            self.assertEqual(w.pick.text(), "TARSE")
            w.mode.setCurrentIndex(1)
            self.assertEqual(w.pick.text(), "SALET")
            w.mode.setCurrentIndex(0)
            w.guess.setText("tarse")
            w.marks.setText("BYYBB")
            w.submit()
            self.assertEqual(w.pick.text(), "BROND")
            w.paste.setText("crane:BYYBY,slate:YBYYY")
            w.import_moves()
            self.assertEqual(w.pick.text(), "ASTER")
            w.query.setText("raise")
            self.assertEqual(w.ranks.rowCount(), 1)
            w.compare(0, 0)
            self.assertIn("RAISE", w.detail.toPlainText())
            w.close()

    def test_hard_path_and_contradiction(self):
        tier, pool, node, _ = position(self.data, "hard", [("salet", "BYBBB")])
        self.assertEqual((tier, len(pool)), ("legacy", 101))
        self.assertEqual(self.data["guesses"][node["best_guess"]], "adorn")
        with self.assertRaises(ValueError):
            position(self.data, "normal", [("salet", "GGGGY")])

    def test_ranking(self):
        ref = dict((r[0], r[1]) for r in self.data["ranks"])
        for word, score, *_ in ranked(self.data, [35, 35, 15, 8, 5, 2]):
            self.assertAlmostEqual(score, ref[word])
