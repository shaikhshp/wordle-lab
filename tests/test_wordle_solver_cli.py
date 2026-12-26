import subprocess
import unittest
from pathlib import Path

from wordle_solver import normalize_feedback


class FeedbackInputTests(unittest.TestCase):
    def test_letters(self):
        self.assertEqual(normalize_feedback("bygGb"), "BYGGB")

    def test_digits(self):
        self.assertEqual(normalize_feedback("01220"), "BYGGB")

    def test_emoji(self):
        self.assertEqual(normalize_feedback("⬛🟨🟩🟩⬜"), "BYGGB")

    def test_invalid_feedback(self):
        with self.assertRaises(ValueError):
            normalize_feedback("BG")

    def test_rust_feedback_matches_python_examples(self):
        engine = Path(__file__).parents[1] / "solver_core/target/release/wordle-optimal"
        if not engine.exists():
            self.skipTest("release solver is not built")
        examples = {
            ("allee", "apple"): "GYBBG",
            ("sassy", "asset"): "YYGBB",
            ("crane", "crane"): "GGGGG",
            ("quick", "bland"): "BBBBB",
        }
        for (guess, answer), expected in examples.items():
            output = subprocess.check_output(
                [str(engine), "feedback", guess, answer],
                text=True,
            ).strip()
            self.assertEqual(output, expected)


if __name__ == "__main__":
    unittest.main()
