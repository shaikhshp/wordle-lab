import math
import unittest

from wordle_analyzer import (
    ALL_GREEN,
    feedback_code,
    feedback_tiles,
    rank_guesses,
)


class FeedbackTests(unittest.TestCase):
    def test_all_green_has_largest_base_three_code(self):
        self.assertEqual(feedback_code("crane", "crane"), ALL_GREEN)
        self.assertEqual(feedback_tiles("crane", "crane"), "GGGGG")

    def test_duplicate_guess_letters_are_consumed_once(self):
        self.assertEqual(feedback_tiles("allee", "apple"), "GYBBG")

    def test_yellows_and_greens_share_limited_letter_copies(self):
        self.assertEqual(feedback_tiles("sassy", "asset"), "YYGBB")

    def test_no_matches(self):
        self.assertEqual(feedback_tiles("quick", "bland"), "BBBBB")


class ScoringTests(unittest.TestCase):
    def test_a_guess_that_separates_answers_has_expected_one_left(self):
        answers = ["cigar", "rebut", "sissy"]
        scores = rank_guesses(["cigar"], answers)
        self.assertTrue(math.isclose(scores[0].expected_remaining, 2 / 3))
        self.assertEqual(scores[0].worst_case_remaining, 1)

    def test_rank_is_descending_by_score(self):
        answers = ["cigar", "rebut", "sissy", "humph", "awake"]
        scores = rank_guesses(["cigar", "aaaaa", "rebut"], answers)
        self.assertEqual(
            [item.score for item in scores],
            sorted((item.score for item in scores), reverse=True),
        )


if __name__ == "__main__":
    unittest.main()
