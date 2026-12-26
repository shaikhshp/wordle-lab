"""Cross-feature checks for selectable answer dictionaries."""

import os
import tempfile
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from desktop import Window
from wordle_decisions import branches, exact_position, position, simulate
from game_data import dataset
from wordle_analyzer import feedback_code, feedback_tiles
from wordle_dictionary import DICTIONARIES, prior_for
from wordle_review import legal, packed_rows, review_game, opening_for
from wordle_solver import build_parser, request_suggestion


class DictionaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.data = dataset()

    def test_distinct_pools_and_no_legacy_leakage(self):
        d = self.data
        expected = {
            "auto": len(d["answers"]),
            "legacy": len(d["answers"]),
            "combined": len(set(d["history"] + d["answers"])),
            "all": len(set(d["guesses"] + d["history"])),
            "weighted": len(set(d["guesses"] + d["history"])),
        }
        for dictionary in DICTIONARIES:
            _, pool, node, _ = position(d, "normal", [], dictionary)
            self.assertEqual(len(pool), expected[dictionary])
            self.assertEqual(bool(node), dictionary in ("auto", "legacy"))
        clue = [("tarse", "YYYYY")]
        with self.assertRaisesRegex(ValueError, "All accepted"):
            position(d, "normal", clue, "legacy")
        self.assertEqual(position(d, "normal", clue, "combined")[1], ["aster"])
        for dictionary in ("all", "weighted"):
            self.assertEqual(
                position(d, "normal", clue, dictionary)[1],
                ["arets", "aster", "resat", "stear"],
            )
        self.assertIsNone(
            opening_for("weighted", d["guesses"], d["answers"], [], d["guesses"])
        )

    def test_replay_and_automatic_branches(self):
        d = self.data
        pools = position(d, "normal", [], include_pools=True)[-1]
        options = branches(d, "auto", pools, "tarse")
        self.assertEqual(options["YYYYY"], "1 historical")
        self.assertEqual(options["GYYYY"], "1 accepted")
        self.assertEqual(
            simulate(d, "normal", "tears"), [("tarse", "GYYYY"), ("tears", "GGGGG")]
        )
        with self.assertRaisesRegex(ValueError, "outside Legacy"):
            simulate(d, "normal", "tears", "combined")
        with self.assertRaisesRegex(ValueError, "Unknown solution"):
            simulate(d, "normal", "zzzzz")
        for dictionary in ("auto", "combined", "all", "weighted"):
            route = simulate(d, "hard", "aster", dictionary)
            self.assertLessEqual(len(route), 6)
            for i, (g, t) in enumerate(route):
                self.assertTrue(legal(g, route[:i]))
                self.assertEqual(t, feedback_tiles(g, "aster"))
            args = build_parser().parse_args(
                [
                    "review",
                    "--mode",
                    "hard",
                    "--dictionary",
                    dictionary,
                    "--played",
                    "aster",
                ]
            )
            report = review_game(args)
            self.assertIsNone(report["policy_path"])
            self.assertEqual(report["dictionary"], dictionary)
            self.assertEqual(
                route, [(r["guess"], r["feedback"]) for r in report["solver_turns"]]
            )

    def test_weighting_preserves_counts_but_changes_scores(self):
        d = self.data
        prior = prior_for("weighted", d["answers"], d["history"])
        self.assertEqual(prior["cigar"], 4)
        self.assertEqual(prior["aster"], 4)
        self.assertEqual(prior.get("tears", 1), 1)
        self.assertEqual(prior[next(iter(set(d["answers"]) - set(d["history"])))], 100)

        def report(key):
            args = build_parser().parse_args(
                ["review", "--dictionary", key, "--played", "tarse", "aster"]
            )
            return review_game(args)

        uniform, weighted = report("all"), report("weighted")
        self.assertEqual(
            uniform["turns"][0]["remaining"], weighted["turns"][0]["remaining"]
        )
        self.assertAlmostEqual(weighted["skill"], 98.32)
        self.assertAlmostEqual(weighted["luck"], 85.49)
        self.assertNotEqual(uniform["luck"], weighted["luck"])
        self.assertEqual(weighted["solver_kind"], "one-turn")
        args = build_parser().parse_args(
            [
                "review",
                "--dictionary",
                "weighted",
                "--played",
                *(["tarse"] * 5),
                "stear",
            ]
        )
        final = review_game(args)["turns"][-1]
        self.assertEqual(final["skill"], 25)
        self.assertEqual(final["top_guesses"][0]["guess"], "aster")

    def test_suggestion_modes(self):
        def query(key, history, strategy="auto"):
            args = build_parser().parse_args(
                ["suggest", "--dictionary", key, "--fallback-strategy", strategy]
            )
            return request_suggestion(args, history, None)

        self.assertEqual(
            query("legacy", "tarse:YYYYY")["status"], "contradictory-history"
        )
        self.assertEqual(query("combined", "tarse:YYYYY")["candidate_count"], 1)
        self.assertEqual(query("all", "", "heuristic")["best_guess"], "tares")
        result = query("weighted", "tarse:11111")
        self.assertEqual(result["status"], "exact")
        self.assertEqual(result["candidate_count"], 4)
        self.assertEqual(result["best_guess"], "aster")
        self.assertAlmostEqual(result["expected_remaining_guesses"], 10 / 7)
        self.assertEqual(
            query("weighted", "tarse:YYYYY,aster:GGGGG")["status"], "solved"
        )

    def test_weighted_exact(self):
        words = ["cigar", "rebut", "sissy"]
        prior = {"rebut": 4, "sissy": 100}
        for mode in ("normal", "hard"):
            proof = exact_position(words, words, [], mode, prior, 1)
            self.assertEqual(proof["best_guess"], "sissy")
            self.assertAlmostEqual(proof["expected_remaining_guesses"], 110 / 105)
            self.assertEqual(proof["worst_remaining_depth"], 2)
            failure = exact_position(
                words, words, [("tarse", "BBBBB")] * 5, mode, prior, 1
            )
            self.assertIn("No guaranteed", failure["message"])

    def test_packed_scoring_matches_scalar_duplicate_cases(self):
        words = self.data["guesses"][::107] + [
            "apple",
            "sassy",
            "assay",
            "allee",
            "teeth",
            "esses",
            "sisss",
            "aaaaa",
        ]
        row = packed_rows(words)
        for g in words:
            self.assertEqual(row(g), bytes(feedback_code(g, a) for a in words))

    def test_native_tiles_and_reopen(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch(
                "desktop.QSettings",
                return_value=QSettings(tmp + "/prefs.ini", QSettings.IniFormat),
            ),
        ):
            w = Window()
            try:
                w.show()
                w.tabs.setCurrentIndex(2)
                self.assertEqual(w.dictionary.count(), 5)
                self.assertTrue(w.dictionary.isVisible())
                for _ in range(3):
                    w.tree_tiles[0].click()
                self.assertEqual(w.pattern, "BBBBB")
                for button in w.tree_tiles:
                    button.click()
                w.apply.click()
                self.assertEqual(w.tree_guess, "aster")
                w.apply.click()
                self.assertEqual(len(w.tree), 1)
                self.assertIn("No accepted", w.feedback_hint.text())
                for button in w.tree_tiles:
                    button.click()
                    button.click()
                w.apply.click()
                self.assertFalse(w.tile_editor.isVisible())
                w.back.click()
                self.assertEqual(w.tree_guess, "aster")
                w.dictionary.setCurrentText("Weighted adaptive")
                self.assertEqual(w.tree, [])
                self.assertEqual(w.tree_guess, "tares")
                self.assertIn("%", w.feedback_hint.text())
                self.assertEqual(w.pick.text(), "TARES")
                w.tabs.setCurrentIndex(3)
                args = build_parser().parse_args(
                    ["review", "--dictionary", "weighted", "--played", "tarse", "aster"]
                )
                w.show_report(review_game(args))
                w.save_game()
                self.assertEqual(w.games[0]["dictionary"], "weighted")
                self.assertFalse(w.dictionary.isVisible())
                w.dictionary.setCurrentText("Automatic")
                with patch.object(w, "analyze"):
                    w.reopen(0, 0)
                self.assertEqual(w.dictionary_key(), "weighted")
            finally:
                w.close()
