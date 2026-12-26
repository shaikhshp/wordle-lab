"""Native app computations. Keep long searches out of Qt's event loop."""

import json
import math
import sys
from collections import Counter

from game_data import dataset, verify
from wordle_analyzer import feedback_code
from wordle_review import legal, measure, review_game
from wordle_solver import (
    build_parser,
    normalize_feedback,
    DEFAULT_MATRIX,
    ensure_engine,
    run_engine,
)


def parse(text):
    moves = []
    for item in text.replace(",", " ").split():
        g, _, t = item.partition(":")
        moves.append((g.lower(), normalize_feedback(t)))
    return moves


def position(data, mode, moves):
    if len(moves) > 6:
        raise ValueError("At most six guesses")
    accepted = list(dict.fromkeys(data["guesses"] + data["history"]))
    pools = [data["answers"], data["history"], accepted]
    solved = False
    previous = []
    greens = [255] * 5
    counts = [0] * 26
    for i, (g, t) in enumerate(moves, 1):
        if solved or g not in accepted or (mode == "hard" and not legal(g, previous)):
            raise ValueError(
                f"Invalid guess at turn {i}. Check spelling, mode and earlier tiles."
            )
        pattern = sum("BYG".index(x) * 3**j for j, x in enumerate(t))
        pool = [a for a in pools[-1] if feedback_code(g, a) == pattern]
        if not pool:
            raise ValueError(f"No accepted word matches the clues at turn {i}.")
        keep = set(pool)
        pools = [[a for a in p if a in keep] for p in pools[:-1]] + [pool]
        previous.append((g, t))
        solved = t == "GGGGG"
        found = Counter()
        for j, mark in enumerate(t):
            if mark == "G":
                greens[j] = ord(g[j]) - 97
            if mark != "B":
                found[g[j]] += 1
        for char, n in found.items():
            counts[ord(char) - 97] = max(n, counts[ord(char) - 97])
    tier, pool = next(
        (name, p) for name, p in zip(("legacy", "historical", "accepted"), pools) if p
    )
    constraint = dict(greens=greens, minimum_counts=counts) if mode == "hard" else None
    node = None
    if tier == "legacy" and not solved:
        for record in data["policies"][mode]["nodes"]:
            if (
                record["turns_remaining"] == 6 - len(moves)
                and record["hard_constraint"] == constraint
                and len(record["answers"]) == len(pool)
                and [data["answers"][x] for x in record["answers"]] == pool
            ):
                node = record
                break
    return tier, pool, node, solved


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
        flags = ["review", "--mode", mode]
        if ":" in text:
            flags.extend(["--history", ",".join(text.replace(",", " ").split())])
        else:
            flags.extend(["--played", *text.replace(",", " ").split()])
        if rest[0]:
            flags.extend(["--answer", rest[0]])
        if not DEFAULT_MATRIX.exists():
            run_engine(["matrix"])
        return review_game(build_parser().parse_args(flags))
    if task == "compile":
        return str(ensure_engine())
    data = dataset()
    if task == "verify":
        verify(data)
        return "Both policies replayed successfully."
    moves = parse(text)
    _, pool, _, _ = position(data, mode, moves)
    if not moves and data["openingPicks"]:
        choices = data["openingPicks"]
    elif len(moves) == 5 or len(pool) == 1:
        choices = pool
    else:
        choices = list(dict.fromkeys(data["guesses"] + data["history"]))

    def key(g):
        cost, mean, worst, win, _ = measure(g, pool, None, None)
        return cost, mean, worst, -win, g

    return sorted(key(g) for g in choices if mode == "normal" or legal(g, moves))[:5]


if __name__ == "__main__":
    try:
        print(json.dumps(worker(sys.argv[1:])))
    except (ValueError, RuntimeError, OSError) as error:
        sys.exit(str(error))
