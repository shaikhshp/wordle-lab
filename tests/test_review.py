import unittest
from argparse import Namespace
from pathlib import Path
from tempfile import TemporaryDirectory

from wordle_review import review_game, legal


class Reviews(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.args = Namespace(answers=root/"answers", guesses=root/"guesses",
                              historical_answers=root/"past", matrix=root/"matrix",
                              mode="normal", guesses_played=None, answer=None, history="")
        self.args.answers.write_text("cigar\nrebut\nsissy\n")
        self.args.guesses.write_text("cigar\nrebut\nsissy\naster\nsalet\n")
        self.args.historical_answers.write_text("aster\n")

    def test_no_hindsight_and_historical_switch(self):
        self.args.guesses_played = ["cigar", "aster"]
        report = review_game(self.args)
        first, last = report["turns"]
        self.assertIsNone(first["luck"])
        self.assertEqual(last["universe"], "historical")
        self.args.guesses_played = ["cigar"]
        won = review_game(self.args)["turns"][0]
        self.assertEqual(first["skill"], won["skill"])
        self.assertGreater(won["luck"], 50)

    def test_loss_and_repeat(self):
        self.args.answer = "rebut"
        self.args.guesses_played = ["cigar"]*6
        report = review_game(self.args)
        self.assertEqual(report["outcome"], "lost")
        self.assertEqual(report["turns"][1]["skill"], 0)
        self.assertEqual(report["turns"][-1]["alternative"], "rebut")

    def test_partial_and_inconsistent(self):
        self.args.history = "cigar:00010"
        self.assertEqual(review_game(self.args)["outcome"], "unfinished")
        self.args.history = "cigar:GGGGG,rebut:GGGGG"
        with self.assertRaises(ValueError):
            review_game(self.args)

    def test_hard_duplicates(self):
        self.assertFalse(legal("aside", [("sassy", "YYGBB")]))
        self.assertTrue(legal("asset", [("sassy", "YYGBB")]))
