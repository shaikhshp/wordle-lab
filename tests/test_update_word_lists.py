import argparse
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from update_word_lists import (
    HISTORY_START,
    encode_history,
    history_cutoff,
    parse_history_records,
    update_history,
)


class HistoricalAnswerTests(unittest.TestCase):
    def test_incremental_history_is_validated_and_resumable(self):
        second_day = HISTORY_START + timedelta(days=1)
        responses = {
            HISTORY_START.isoformat(): (100, "cigar"),
            second_day.isoformat(): (101, "rebut"),
        }
        calls = []

        def fetcher(url):
            day = url.removesuffix(".json").rsplit("/", 1)[-1]
            calls.append(day)
            puzzle_id, solution = responses[day]
            return (
                json.dumps({"print_date": day, "id": puzzle_id, "solution": solution}),
                url,
            )

        with tempfile.TemporaryDirectory() as directory:
            progress = Path(directory) / "history.jsonl"
            records = update_history(
                second_day,
                records={},
                fetcher=fetcher,
                progress_path=progress,
            )
            self.assertEqual(calls, [HISTORY_START.isoformat(), second_day.isoformat()])
            self.assertEqual(parse_history_records(progress), records)
            calls.clear()
            resumed = update_history(
                second_day,
                records=parse_history_records(progress),
                fetcher=fetcher,
                progress_path=progress,
            )
            self.assertEqual(calls, [])
            self.assertEqual(encode_history(resumed), progress.read_text())

    def test_wrong_endpoint_date_is_rejected(self):
        def fetcher(url):
            return json.dumps(
                {"print_date": "2022-02-02", "id": 100, "solution": "cigar"}
            ), url

        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "wrong print_date"):
                update_history(
                    HISTORY_START,
                    records={},
                    fetcher=fetcher,
                    progress_path=Path(directory) / "history.jsonl",
                )

    def test_cutoff_requires_explicit_today_opt_in(self):
        today = date(2026, 9, 11)
        default = argparse.Namespace(through=None, include_today=False)
        self.assertEqual(history_cutoff(default, today), date(2026, 9, 10))
        include = argparse.Namespace(through=None, include_today=True)
        self.assertEqual(history_cutoff(include, today), today)
        unsafe = argparse.Namespace(through=today.isoformat(), include_today=False)
        with self.assertRaisesRegex(ValueError, "include-today"):
            history_cutoff(unsafe, today)


if __name__ == "__main__":
    unittest.main()
