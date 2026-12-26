"""Native app computations. Keep long searches out of Qt's event loop."""

import json
import math
import sys
from game_data import dataset, verify
from wordle_dictionary import prior_for
from wordle_decisions import (
    choices_for,
    exact_position,
    parse,
    position,
    simulate,
    vocabulary,
)
from wordle_review import review_game
from wordle_solver import build_parser, ensure_engine


def ranked(data, weights):
    def row(r):
        g, _, entropy, mean, worst, coverage, pos, unique, patterns = r
        n = len(data["answers"])
        metrics = [
            entropy / math.log2(243),
            1 - mean / n,
            1 - worst / n,
            coverage / 100,
            pos / 100,
            unique / 5,
        ]
        score = 100 * sum(a * b for a, b in zip(weights, metrics)) / (sum(weights) or 1)
        return [g, score, *r[2:]]

    return sorted(map(row, data["ranks"]), key=lambda r: (-r[1], -r[2], r[3], r[0]))


def worker(args):
    task, mode, text, *rest = args
    if task == "review":
        flags = [
            "review",
            "--mode",
            mode,
            "--dictionary",
            rest[1] if len(rest) > 1 else "auto",
        ]
        if ":" in text:
            flags.extend(["--history", ",".join(text.replace(",", " ").split())])
        else:
            flags.extend(["--played", *text.replace(",", " ").split()])
        if rest[0]:
            flags.extend(["--answer", rest[0]])
        return review_game(build_parser().parse_args(flags))
    if task == "compile":
        return str(ensure_engine())
    data = dataset()
    if task == "verify":
        verify(data)
        return "Both policies replayed successfully."
    dictionary = rest[0] if rest else "auto"
    if task == "simulate":
        return simulate(data, mode, text, dictionary)
    moves = parse(text)
    _, pool, _, _ = position(data, mode, moves, dictionary)
    if task == "exact":
        return exact_position(
            pool,
            vocabulary(data),
            moves,
            mode,
            prior_for(dictionary, data["answers"], data["history"]),
            int(rest[1]),
        )
    if task == "choices":
        return [r._asdict() for r in choices_for(data, mode, moves, dictionary, pool)]
    raise ValueError("Unknown task")


if __name__ == "__main__":
    try:
        print(json.dumps(worker(sys.argv[1:])))
    except (ValueError, RuntimeError, OSError) as error:
        sys.exit(str(error))
