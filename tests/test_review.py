import unittest
from argparse import Namespace
from pathlib import Path
from tempfile import TemporaryDirectory

from wordle_review import review_game, legal
from wordle_analyzer import feedback_tiles


class Reviews(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.args = Namespace(
            answers=root / "answers",
            guesses=root / "guesses",
            historical_answers=root / "past",
            matrix=root / "matrix",
            mode="normal",
            guesses_played=None,
            answer=None,
            history="",
        )
        self.args.answers.write_text("cigar\nrebut\nsissy\n")
        self.args.guesses.write_text("cigar\nrebut\nsissy\naster\nsalet\n")
        self.args.historical_answers.write_text("aster\n")

    def test_no_hindsight_and_historical_switch(self):
        self.args.guesses_played = ["cigar", "aster"]
        report = review_game(self.args)
        first, last = report["turns"]
        self.assertIsNone(first["luck"])
        self.assertEqual(last["universe"], "historical")
        self.assertEqual(first["remaining"], ["aster"])
        self.assertEqual(first["after_universe"], "historical")
        self.assertEqual(last["remaining"], [])
        self.assertEqual([x["guess"] for x in last["top_guesses"]], ["aster"])
        self.args.guesses_played = ["cigar"]
        won = review_game(self.args)["turns"][0]
        self.assertEqual(first["skill"], won["skill"])
        self.assertEqual(first["top_guesses"], won["top_guesses"])
        self.assertEqual(len(first["top_guesses"]), 5)
        self.assertGreater(won["luck"], 50)

    def test_loss_and_repeat(self):
        self.args.answer = "rebut"
        self.args.guesses_played = ["cigar"] * 6
        report = review_game(self.args)
        self.assertEqual(report["outcome"], "lost")
        self.assertEqual(report["turns"][1]["skill"], 0)
        self.assertEqual(report["turns"][-1]["alternative"], "rebut")

    def test_final_turn_uses_equal_winning_odds(self):
        answers = ["batch", "catch", "hatch", "latch", "match", "patch", "watch"]
        self.args.answers.write_text("\n".join(answers))
        self.args.guesses.write_text("\n".join(answers + ["sissy"]))
        self.args.guesses_played = ["sissy"] * 5 + ["watch"]
        report = review_game(self.args)
        final = report["turns"][-1]
        self.assertEqual(final["skill"], 100)
        self.assertEqual([x["guess"] for x in final["top_guesses"]], answers[:5])
        self.assertTrue(all(x["skill"] == 100 for x in final["top_guesses"]))
        self.assertEqual(report["solver_kind"], "one-turn")
        self.assertIsNone(report["policy_path"])

    def test_ranked_hard_guesses_keep_duplicate_constraints(self):
        self.args.mode = "hard"
        self.args.answers.write_text("asset\nassot\nassay\nissue\nsissy\n")
        self.args.guesses.write_text(
            "sassy\nasset\nassot\nissue\nsissy\nassay\naster\n"
        )
        self.args.guesses_played = ["sassy", "asset"]
        report = review_game(self.args)
        for line in (report["turns"], report["solver_turns"]):
            history = []
            for r in line:
                self.assertEqual(r["feedback"], feedback_tiles(r["guess"], "asset"))
                self.assertTrue(
                    all(legal(x["guess"], history) for x in r["top_guesses"])
                )
                self.assertEqual(r["top_guesses"][0]["skill"], 100)
                self.assertEqual(len(r["remaining"]), r["after"])
                history.append((r["guess"], r["feedback"]))

    def test_partial_and_inconsistent(self):
        self.args.history = "cigar:00010"
        report = review_game(self.args)
        self.assertEqual(report["outcome"], "unfinished")
        self.assertEqual(report["solver_turns"], [])
        self.args.history = "cigar:GGGGG,rebut:GGGGG"
        with self.assertRaises(ValueError):
            review_game(self.args)

    def test_hard_duplicates(self):
        self.assertFalse(legal("aside", [("sassy", "YYGBB")]))
        self.assertTrue(legal("asset", [("sassy", "YYGBB")]))
