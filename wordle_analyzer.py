#!/usr/bin/env python3
"""Rank Wordle opening guesses using exact feedback partitions.

The analyzer intentionally keeps possible answers separate from accepted guesses:
every accepted word can be ranked as a guess, but only plausible answers are used
as hidden targets.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Sequence


WORD_LENGTH = 5
PATTERN_COUNT = 3**WORD_LENGTH
ALL_GREEN = PATTERN_COUNT - 1
DEFAULT_ANSWERS = Path(__file__).with_name("data") / "answers.txt"
DEFAULT_GUESSES = Path(__file__).with_name("data") / "allowed_guesses.txt"

# Exact feedback quality deliberately carries most of the score. Frequency
# measures are useful supporting signals, but feedback partitions already capture
# letter overlap, position, co-occurrence, and duplicate-letter behavior.
SCORE_WEIGHTS = {
    "entropy": 0.35,
    "expected_cut": 0.35,
    "worst_cut": 0.15,
    "letter_coverage": 0.08,
    "position_frequency": 0.05,
    "unique_letters": 0.02,
}


@dataclass(frozen=True)
class RawMetrics:
    word: str
    entropy_bits: float
    expected_remaining: float
    worst_case_remaining: int
    feedback_patterns: int


@dataclass(frozen=True)
class GuessScore:
    word: str
    score: float
    entropy_bits: float
    expected_remaining: float
    expected_reduction_pct: float
    worst_case_remaining: int
    worst_case_reduction_pct: float
    feedback_patterns: int
    letter_coverage_pct: float
    position_frequency_pct: float
    unique_letters: int
    possible_answer: bool
    first_guess_solve_pct: float


@dataclass(frozen=True)
class FrequencyModel:
    letter_presence: tuple[float, ...]
    position_frequency: tuple[tuple[float, ...], ...]
    best_five_presence_sum: float
    best_position_sum: float

    @classmethod
    def from_answers(cls, answers: Sequence[str]) -> "FrequencyModel":
        total = len(answers)
        presence = [0] * 26
        positions = [[0] * 26 for _ in range(WORD_LENGTH)]

        for answer in answers:
            for letter in set(answer):
                presence[ord(letter) - 97] += 1
            for position, letter in enumerate(answer):
                positions[position][ord(letter) - 97] += 1

        presence_rates = tuple(count / total for count in presence)
        position_rates = tuple(
            tuple(count / total for count in row) for row in positions
        )
        return cls(
            letter_presence=presence_rates,
            position_frequency=position_rates,
            best_five_presence_sum=sum(sorted(presence_rates, reverse=True)[:5]),
            best_position_sum=sum(max(row) for row in position_rates),
        )


def load_words(path: Path) -> list[str]:
    """Load five-letter ASCII words from a JSON array or newline text file."""
    if not path.exists():
        raise FileNotFoundError(
            f"Word list not found: {path}\n"
            "Run `python update_word_lists.py` to download the bundled defaults, "
            "or pass --answers and --guesses."
        )

    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        loaded = json.loads(text)
        if not isinstance(loaded, list):
            raise ValueError(f"Expected a JSON array in {path}")
        candidates: Iterable[object] = loaded
    else:
        candidates = (line.strip() for line in text.splitlines())

    words: list[str] = []
    seen: set[str] = set()
    rejected = 0
    for value in candidates:
        word = str(value).strip().lower()
        if len(word) != WORD_LENGTH or not word.isascii() or not word.isalpha():
            if word and not word.startswith("#"):
                rejected += 1
            continue
        if word not in seen:
            seen.add(word)
            words.append(word)

    if not words:
        raise ValueError(f"No valid five-letter words found in {path}")
    if rejected:
        print(
            f"Note: ignored {rejected} invalid entries in {path}.",
            file=sys.stderr,
        )
    return words


def feedback_code(guess: str, answer: str) -> int:
    """Return Wordle feedback as a base-3 integer (gray=0, yellow=1, green=2).

    Greens are allocated first, then yellows consume only the unmatched copies in
    the answer. This is the detail that makes repeated letters behave like Wordle.
    """
    marks = [0, 0, 0, 0, 0]
    remaining = [0] * 26

    for position in range(WORD_LENGTH):
        guess_letter = guess[position]
        answer_letter = answer[position]
        if guess_letter == answer_letter:
            marks[position] = 2
        else:
            remaining[ord(answer_letter) - 97] += 1

    for position in range(WORD_LENGTH):
        if marks[position] != 0:
            continue
        letter_index = ord(guess[position]) - 97
        if remaining[letter_index] > 0:
            marks[position] = 1
            remaining[letter_index] -= 1

    code = 0
    multiplier = 1
    for mark in marks:
        code += mark * multiplier
        multiplier *= 3
    return code


def feedback_tiles(guess: str, answer: str) -> str:
    """Human-readable feedback used by tests and interactive exploration."""
    code = feedback_code(guess, answer)
    tiles = []
    symbols = "BYG"
    for _ in range(WORD_LENGTH):
        tiles.append(symbols[code % 3])
        code //= 3
    return "".join(tiles)


def evaluate_partitions(guess: str, answers: Sequence[str]) -> RawMetrics:
    buckets = [0] * PATTERN_COUNT
    for answer in answers:
        buckets[feedback_code(guess, answer)] += 1

    total = len(answers)
    entropy = 0.0
    remaining_sum = 0
    worst_case = 0
    patterns = 0
    for pattern, size in enumerate(buckets):
        if not size:
            continue
        patterns += 1
        probability = size / total
        entropy -= probability * math.log2(probability)
        if pattern != ALL_GREEN:
            remaining_sum += size * size
            worst_case = max(worst_case, size)

    return RawMetrics(
        word=guess,
        entropy_bits=entropy,
        expected_remaining=remaining_sum / total,
        worst_case_remaining=worst_case,
        feedback_patterns=patterns,
    )


def combine_score(
    raw: RawMetrics,
    answers: Sequence[str],
    answer_set: set[str],
    frequencies: FrequencyModel,
) -> GuessScore:
    total = len(answers)
    max_entropy = math.log2(min(total, PATTERN_COUNT)) if total > 1 else 1.0
    entropy_quality = raw.entropy_bits / max_entropy
    expected_cut = 1.0 - raw.expected_remaining / total
    worst_cut = 1.0 - raw.worst_case_remaining / total

    unique = set(raw.word)
    letter_sum = sum(frequencies.letter_presence[ord(letter) - 97] for letter in unique)
    letter_quality = (
        letter_sum / frequencies.best_five_presence_sum
        if frequencies.best_five_presence_sum
        else 0.0
    )
    position_sum = sum(
        frequencies.position_frequency[position][ord(letter) - 97]
        for position, letter in enumerate(raw.word)
    )
    position_quality = (
        position_sum / frequencies.best_position_sum
        if frequencies.best_position_sum
        else 0.0
    )
    uniqueness = len(unique) / WORD_LENGTH

    components = {
        "entropy": entropy_quality,
        "expected_cut": expected_cut,
        "worst_cut": worst_cut,
        "letter_coverage": letter_quality,
        "position_frequency": position_quality,
        "unique_letters": uniqueness,
    }
    score = 100.0 * sum(
        SCORE_WEIGHTS[name] * max(0.0, min(1.0, value))
        for name, value in components.items()
    )

    return GuessScore(
        word=raw.word,
        score=score,
        entropy_bits=raw.entropy_bits,
        expected_remaining=raw.expected_remaining,
        expected_reduction_pct=100.0 * expected_cut,
        worst_case_remaining=raw.worst_case_remaining,
        worst_case_reduction_pct=100.0 * worst_cut,
        feedback_patterns=raw.feedback_patterns,
        letter_coverage_pct=100.0 * letter_quality,
        position_frequency_pct=100.0 * position_quality,
        unique_letters=len(unique),
        possible_answer=raw.word in answer_set,
        first_guess_solve_pct=(100.0 / total if raw.word in answer_set else 0.0),
    )


_WORKER_ANSWERS: tuple[str, ...] = ()


def _init_worker(answers: tuple[str, ...]) -> None:
    global _WORKER_ANSWERS
    _WORKER_ANSWERS = answers


def _evaluate_worker(guess: str) -> RawMetrics:
    return evaluate_partitions(guess, _WORKER_ANSWERS)


def rank_guesses(
    guesses: Sequence[str], answers: Sequence[str], jobs: int = 1
) -> list[GuessScore]:
    """Evaluate and sort guesses. Multiple processes make full-list runs faster."""
    answer_tuple = tuple(answers)
    answer_set = set(answer_tuple)
    frequencies = FrequencyModel.from_answers(answer_tuple)

    if jobs == 1 or len(guesses) < 32:
        raw_results = (evaluate_partitions(guess, answer_tuple) for guess in guesses)
        scored = [
            combine_score(raw, answer_tuple, answer_set, frequencies)
            for raw in raw_results
        ]
    else:
        worker_count = os.cpu_count() or 1 if jobs <= 0 else jobs
        if jobs <= 0:
            worker_count = os.cpu_count() or 1
        with ProcessPoolExecutor(
            max_workers=worker_count,
            initializer=_init_worker,
            initargs=(answer_tuple,),
        ) as executor:
            raw_results = executor.map(_evaluate_worker, guesses, chunksize=32)
            scored = [
                combine_score(raw, answer_tuple, answer_set, frequencies)
                for raw in raw_results
            ]

    return sorted(
        scored,
        key=lambda item: (
            -item.score,
            -item.entropy_bits,
            item.expected_remaining,
            item.word,
        ),
    )


def write_csv(path: Path, scores: Sequence[GuessScore]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(asdict(scores[0]).keys()))
        writer.writeheader()
        writer.writerows(asdict(score) for score in scores)


def print_table(scores: Sequence[GuessScore]) -> None:
    headers = (
        "#",
        "WORD",
        "SCORE",
        "ENTROPY",
        "AVG LEFT",
        "CUT",
        "WORST",
        "PATTERNS",
    )
    print(
        f"{headers[0]:>4}  {headers[1]:<5}  {headers[2]:>6}  "
        f"{headers[3]:>7}  {headers[4]:>8}  {headers[5]:>7}  "
        f"{headers[6]:>6}  {headers[7]:>8}"
    )
    for rank, item in enumerate(scores, 1):
        print(
            f"{rank:>4}  {item.word.upper():<5}  {item.score:>6.2f}  "
            f"{item.entropy_bits:>6.3f}b  {item.expected_remaining:>8.2f}  "
            f"{item.expected_reduction_pct:>6.2f}%  "
            f"{item.worst_case_remaining:>6}  {item.feedback_patterns:>8}"
        )


def print_details(scores: Sequence[GuessScore], total_answers: int) -> None:
    for index, item in enumerate(scores):
        if index:
            print()
        print(f"{item.word.upper()}: {item.score:.2f}/100")
        print(f"  Entropy:                 {item.entropy_bits:.3f} bits")
        print(f"  Expected words left:     {item.expected_remaining:.2f} of {total_answers}")
        print(f"  Expected reduction:      {item.expected_reduction_pct:.2f}%")
        print(f"  Worst-case words left:   {item.worst_case_remaining}")
        print(f"  Worst-case reduction:    {item.worst_case_reduction_pct:.2f}%")
        print(f"  Distinct feedbacks:      {item.feedback_patterns} of {PATTERN_COUNT}")
        print(f"  Letter coverage quality: {item.letter_coverage_pct:.2f}%")
        print(f"  Position quality:        {item.position_frequency_pct:.2f}%")
        print(f"  Unique letters:          {item.unique_letters} of {WORD_LENGTH}")
        answer_label = "yes" if item.possible_answer else "no"
        print(f"  Can be the answer:       {answer_label}")
        print(f"  First-guess solve chance:{item.first_guess_solve_pct:>7.4f}%")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Rank five-letter Wordle starters using exact outcome analysis."
    )
    parser.add_argument(
        "--answers",
        type=Path,
        default=DEFAULT_ANSWERS,
        help=f"possible-answer list (default: {DEFAULT_ANSWERS})",
    )
    parser.add_argument(
        "--guesses",
        type=Path,
        default=DEFAULT_GUESSES,
        help=f"accepted-guess list (default: {DEFAULT_GUESSES})",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    rank_parser = subparsers.add_parser("rank", help="rank all accepted starters")
    rank_parser.add_argument("--top", type=int, default=20, help="rows to display")
    rank_parser.add_argument(
        "--jobs",
        type=int,
        default=0,
        help="worker processes; 0 uses all available CPU cores",
    )
    rank_parser.add_argument(
        "--answers-only",
        action="store_true",
        help="rank only words that could be an answer",
    )
    rank_parser.add_argument("--csv", type=Path, help="save every ranked word to CSV")

    score_parser = subparsers.add_parser(
        "score", help="score one or more proposed starters"
    )
    score_parser.add_argument("words", nargs="+", help="five-letter words to score")
    return parser


def validate_cli_words(words: Sequence[str]) -> list[str]:
    normalized = []
    for value in words:
        word = value.strip().lower()
        if len(word) != WORD_LENGTH or not word.isascii() or not word.isalpha():
            raise ValueError(f"Starter must be exactly five A-Z letters: {value!r}")
        normalized.append(word)
    return normalized


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        answers = load_words(args.answers)
        accepted_guesses = load_words(args.guesses)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2

    # A valid answer is necessarily a valid guess, even if a third-party snapshot
    # accidentally omitted it from its accepted-guess file.
    guesses = list(dict.fromkeys([*accepted_guesses, *answers]))
    print(
        f"Loaded {len(answers):,} possible answers and {len(guesses):,} accepted guesses.",
        file=sys.stderr,
    )

    if args.command == "rank":
        candidates = answers if args.answers_only else guesses
        scores = rank_guesses(candidates, answers, jobs=args.jobs)
        display_count = max(0, min(args.top, len(scores)))
        print_table(scores[:display_count])
        if args.csv:
            write_csv(args.csv, scores)
            print(f"Saved {len(scores):,} rows to {args.csv}", file=sys.stderr)
        return 0

    try:
        requested = validate_cli_words(args.words)
    except ValueError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2

    scores = rank_guesses(requested, answers, jobs=1)
    print_details(scores, len(answers))
    unknown = sorted(set(requested) - set(guesses))
    if unknown:
        print(
            "\nWarning: not present in the accepted-guess snapshot: "
            + ", ".join(word.upper() for word in unknown),
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
