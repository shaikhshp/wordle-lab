"""Offline game reviews. Score the decision before looking at its outcome."""

import hashlib
from heapq import nsmallest
import json
import mmap
import struct
from collections import Counter
from contextlib import ExitStack
from math import log2
from pathlib import Path
from typing import NamedTuple

from wordle_analyzer import ALL_GREEN, feedback_code, feedback_tiles, load_words


# Verified against exhaustive first-turn scoring in web/tests/engine.test.mjs.
OPENING_PICKS = ("tarse", "tiare", "roate", "soare", "raise")
OPENING_ANSWERS = "67213a671a9109f638b004dbfad7a7d5d9008d2b2b16a1e62c3f637602816e39"
OPENING_GUESSES = "95085f7ccfb85cf0cba6212b19a873d9e1cbb623c60c0355d17e4360580ac827"


class Choice(NamedTuple):
    guess: str
    cost: float
    mean: float
    worst: int
    possible: bool

    def rank(self):
        # Suppress roundoff between permutations of the same bucket sizes.
        return (
            round(self.cost, 12),
            self.mean,
            self.worst,
            not self.possible,
            self.guess,
        )


def opening_picks(guess_hash, answer_hash, guesses, accepted):
    """Skip scoring 34 million pairs only for the exact verified vocabulary."""
    if (
        guess_hash == OPENING_GUESSES
        and answer_hash == OPENING_ANSWERS
        and accepted == guesses
    ):
        return OPENING_PICKS
    return None


def parse_moves(args, accepted):
    from wordle_solver import normalize_feedback

    answer = args.answer.strip().lower() if args.answer else None
    if args.guesses_played:
        guesses = [word.lower() for word in args.guesses_played]
        answer = answer or guesses[-1]
        tiles = None
    else:
        pairs = [entry.strip().partition(":") for entry in args.history.split(",")]
        guesses = [word.strip().lower() for word, _, _ in pairs]
        tiles = [normalize_feedback(pattern) for _, _, pattern in pairs]
        if tiles[-1] == "GGGGG":
            answer = answer or guesses[-1]
    if not 1 <= len(guesses) <= 6:
        raise ValueError("Provide one to six guesses.")
    for word in guesses + ([answer] if answer else []):
        if word not in accepted:
            raise ValueError(f"Unknown word {word!r} in this dictionary.")
    if answer:
        computed = [feedback_tiles(word, answer) for word in guesses]
        if tiles and tiles != computed:
            raise ValueError("The supplied feedback disagrees with the answer.")
        tiles = computed
    if "GGGGG" in tiles[:-1]:
        raise ValueError("There are guesses after the game was solved.")
    return list(zip(guesses, tiles)), answer


def legal(word, previous):
    for guess, pattern in previous:
        required = Counter()
        for i, mark in enumerate(pattern):
            if mark == "G" and word[i] != guess[i]:
                return False
            if mark != "B":
                required[guess[i]] += 1
        if any(word.count(c) < n for c, n in required.items()):
            return False
    return True


def digest(path):
    return hashlib.sha256(path.read_bytes()).digest()


def open_matrix(stack, path, guesses, answers, guess_hash, answer_hash):
    if not path.exists():
        return None
    stream = stack.enter_context(path.open("rb"))
    header = struct.pack(
        "<8sIII32s32s",
        b"WDFBMAT1",
        1,
        len(guesses),
        len(answers),
        guess_hash,
        answer_hash,
    )
    if stream.read(84) != header or path.stat().st_size != 84 + len(guesses) * len(
        answers
    ):
        raise ValueError(
            f"Incompatible feedback matrix at {path}. Check dictionary versions."
        )
    data = stack.enter_context(mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ))
    return (
        data,
        {g: 84 + i * len(answers) for i, g in enumerate(guesses)},
        {a: i for i, a in enumerate(answers)},
    )


def measure(guess, candidates, matrix, columns):
    if matrix and guess in matrix[1]:
        data, offsets, _ = matrix
        start = offsets[guess]
        if columns is None:
            counts = Counter(data[start : start + len(candidates)])
        else:
            counts = Counter(data[start + i] for i in columns)
    else:
        counts = Counter(feedback_code(guess, a) for a in candidates)
    win = counts.pop(ALL_GREEN, 0)
    n = len(candidates)
    cost = sum(k * log2(k + 1) for k in counts.values()) / n
    return (
        cost,
        sum(k * k for k in counts.values()) / n,
        max(counts.values(), default=0),
        win,
        counts,
    )


def top_guesses(candidates, allowed, matrix, last):
    """Rank from the pre-guess pool alone. Reuse the same scale for the played word."""
    columns = None
    if matrix and len(candidates) != len(matrix[2]):
        columns = [matrix[2][a] for a in candidates]

    def assess(word):
        loss, mean, largest, possible, _ = measure(word, candidates, matrix, columns)
        return Choice(word, loss, mean, largest, bool(possible))

    if last or len(candidates) == 1:
        # Each possible answer is equally likely to win on the last try.
        return [assess(g) for g in nsmallest(5, candidates)]
    return nsmallest(5, map(assess, allowed), key=Choice.rank)


def evaluate(guess, tiles, candidates, ranked, matrix, last):
    n = len(candidates)
    columns = None
    if matrix and n != len(matrix[2]):
        columns = [matrix[2][a] for a in candidates]
    cost, expected, worst, win, counts = measure(guess, candidates, matrix, columns)
    survivors = [a for a in candidates if feedback_tiles(guess, a) == tiles]
    solved = tiles == "GGGGG"
    remaining = 0 if solved else len(survivors)
    if not survivors:
        luck = None
    else:
        # Midrank percentile, weighted by possible answers, with a solved branch of size zero.
        worse = sum(k for k in counts.values() if k > remaining)
        tied = win if solved else sum(k for k in counts.values() if k == remaining)
        luck = 100 * (worse + tied / 2) / n

    best, minimum, best_expected = ranked[0].guess, ranked[0].cost, ranked[0].mean
    baseline = log2(n + 1)

    def score(loss, possible):
        if last or n == 1:
            return 100 if possible else 0
        return round(
            min(100, max(0, 100 * (baseline - loss) / (baseline - minimum))), 2
        )

    skill = score(cost, win)
    choices = [
        dict(
            guess=x.guess,
            skill=score(x.cost, x.possible),
            expected_left=x.mean,
            worst_left=x.worst,
            possible_answer=x.possible,
        )
        for x in ranked
    ]
    if n == 1:
        note = (
            "Only one answer remained."
            if win
            else "You could have solved the remaining word."
        )
    elif last:
        note = (
            "Every candidate had equal odds."
            if win
            else "This guess had no chance to win on turn six."
        )
    elif worst == n:
        note = "Every candidate would give the same feedback."
    elif skill >= 99.999999:
        note = (
            "Tied for the best one-turn score."
            if best != guess
            else "Best one-turn score."
        )
    else:
        note = f"{best.upper()} would leave {best_expected:.2f} candidates on average."
    return dict(
        guess=guess,
        feedback=tiles,
        before=n,
        after=remaining,
        possible_answer=bool(win),
        expected_left=expected,
        worst_left=worst,
        alternative=best,
        alternative_expected_left=best_expected,
        skill=round(skill, 2),
        luck=None if luck is None else round(luck, 2),
        note=note,
        top_guesses=choices,
    ), survivors


def load_policy(args):
    """Load the matching tree, including for a replay that might later leave it."""
    root = Path(__file__).resolve().parent / "outputs"
    path = root / f"wordle-{args.mode}.policy.zst"
    summary = root / f"wordle-{args.mode}.summary.json"
    if not path.exists() or not summary.exists():
        return None
    meta = json.loads(summary.read_text())
    if (
        meta["answer_hash"] != digest(args.answers).hex()
        or meta["guess_hash"] != digest(args.guesses).hex()
    ):
        return None
    if digest(path).hex() != meta["policy_sha256"]:
        raise ValueError("Policy checksum mismatch.")
    try:
        import zstandard
    except ImportError:
        return None
    with (
        path.open("rb") as stream,
        zstandard.ZstdDecompressor().stream_reader(stream) as reader,
    ):
        policy = json.load(reader)
    if (
        policy["mode"] != args.mode
        or policy["max_guesses"] != 6
        or policy["format_version"] != 1
        or policy["answer_hash"] != meta["answer_hash"]
        or policy["guess_hash"] != meta["guess_hash"]
    ):
        raise ValueError("Policy identity mismatch.")
    return policy


def review_game(args):
    answers = load_words(args.answers)
    guesses = load_words(args.guesses)
    history = args.historical_answers
    past = load_words(history) if history.exists() and history.stat().st_size else []
    accepted = list(dict.fromkeys(guesses + answers + sorted(past)))
    guess_hash, answer_hash = digest(args.guesses), digest(args.answers)
    opening = opening_picks(guess_hash.hex(), answer_hash.hex(), guesses, accepted)
    moves, answer = parse_moves(args, accepted)
    policy = load_policy(args) if answer else None
    initial = {"legacy": answers, "historical": past, "accepted": accepted}
    # The boards commonly share a prefix, especially the costly first position.
    rankings = {}
    with ExitStack() as stack:
        matrices = {
            "legacy": open_matrix(
                stack, args.matrix, guesses, answers, guess_hash, answer_hash
            )
        }

        def matrix_for(tier):
            if tier != "legacy" and "fallback" not in matrices:
                key = hashlib.sha256(("\n".join(accepted) + "\n").encode()).digest()
                path = (
                    args.matrix.parent / "fallback" / key.hex()[:16] / "feedback-v1.bin"
                )
                matrices["fallback"] = open_matrix(
                    stack, path, accepted, accepted, key, key
                )
            return matrices["legacy" if tier == "legacy" else "fallback"]

        def analyze_line(played):
            # Each board follows its own clues. The answer only supplies feedback.
            pools = initial.copy()
            rows, history = [], []
            node = (
                policy["nodes"][policy["root_node"]]
                if policy and played is None
                else None
            )
            for index in range(len(played) if played is not None else 6):
                previous = history if args.mode == "hard" else []
                tier = next(name for name, pool in pools.items() if pool)
                candidates = pools[tier]
                matrix = matrix_for(tier)
                last = index == 5
                key = (tuple(candidates), tuple(previous), last)
                if key not in rankings:
                    if index == 0 and opening:
                        allowed = opening
                    elif not previous:
                        allowed = accepted
                    else:
                        allowed = (word for word in accepted if legal(word, previous))
                    rankings[key] = top_guesses(candidates, allowed, matrix, last)
                ranked = rankings[key]
                if played is None:
                    guess = guesses[node["best_guess"]] if node else ranked[0].guess
                    tiles = feedback_tiles(guess, answer)
                else:
                    guess, tiles = played[index]
                if not legal(guess, previous):
                    raise ValueError(f"Turn {index + 1} violates hard mode.")
                row, survivors = evaluate(
                    guess, tiles, candidates, ranked, matrix, last
                )
                for name, pool in pools.items():
                    pools[name] = (
                        survivors
                        if name == tier
                        else [a for a in pool if feedback_tiles(guess, a) == tiles]
                    )
                if not pools["accepted"]:
                    raise ValueError(
                        f"No accepted answer matches turn {index + 1} and earlier clues."
                    )
                new = next(name for name, pool in pools.items() if pool)
                remaining = [] if tiles == "GGGGG" else sorted(pools[new])
                row.update(
                    turn=index + 1,
                    universe=tier,
                    after_universe=new,
                    after=len(remaining),
                    remaining=remaining,
                )
                if new != tier:
                    row.update(
                        recovered_from=new,
                        note=f"Feedback outside {tier} set. Switched to {new}.",
                    )
                rows.append(row)
                history.append((guess, tiles))
                if tiles == "GGGGG":
                    break
                if node:
                    if new != "legacy":
                        node = None
                    else:
                        code = feedback_code(guess, answer)
                        edges = {
                            edge["feedback"]: edge["child"]
                            for edge in node["transitions"]
                        }
                        if code not in edges:
                            raise ValueError("Saved policy failed replay.")
                        node = policy["nodes"][edges[code]]
            return rows

        rows = analyze_line(moves)
        solver = analyze_line(None) if answer else []

    certified = policy is not None and answer in answers
    if certified and solver[-1]["feedback"] != "GGGGG":
        raise ValueError("Saved policy failed replay.")

    def average(metric):
        values = [
            r[metric]
            for r in rows
            if r[metric] is not None
            and (r["before"] > 1 or (metric == "skill" and not r["possible_answer"]))
        ]
        return round(sum(values) / len(values), 2) if values else None

    outcome = (
        "solved"
        if moves[-1][1] == "GGGGG"
        else "lost"
        if len(rows) == 6
        else "unfinished"
    )
    return dict(
        mode=args.mode,
        outcome=outcome,
        answer=answer,
        turns=rows,
        skill=average("skill"),
        luck=average("luck"),
        policy_path=[r["guess"] for r in solver] if certified else None,
        solver_turns=solver,
        solver_kind=("optimal" if certified else "fallback" if policy else "one-turn")
        if solver
        else None,
    )


def command_review(args):
    report = review_game(args)
    if args.json:
        print(json.dumps(report, indent=2))
        return

    def score(value):
        return "—" if value is None else f"{value:.1f}"

    print(
        f"{report['mode'].upper()}   {report['outcome'].upper()}   {len(report['turns'])}/6"
    )
    print(
        f"One-turn skill {score(report['skill'])}/100   Luck {score(report['luck'])}/100 (50 neutral)"
    )

    def show_turns(rows):
        for r in rows:
            print(
                f"  {r['turn']}  {r['guess'].upper()}  {r['feedback']}   "
                f"{r['before']} → {r['after']}   Skill {score(r['skill'])}   Luck {score(r['luck'])}"
            )
            print(f"     [{r['universe']}] {r['note']}")
            print(f"     Avg left {r['expected_left']:.2f}   Worst {r['worst_left']}")
            print("     Top one-turn guesses   Skill   Avg left   Worst")
            for i, choice in enumerate(r["top_guesses"], 1):
                print(
                    f"     {i}. {choice['guess'].upper()}              {score(choice['skill']):>6}"
                    f"   {choice['expected_left']:8.2f}   {choice['worst_left']:5}"
                )
            if args.show_remaining and r["remaining"]:
                print(
                    f"     Remaining ({r['after_universe']})   "
                    + ", ".join(r["remaining"]).upper()
                )

    print("Your game")
    show_turns(report["turns"])
    solver = report["solver_turns"]
    if solver:
        name = {
            "optimal": "Optimal policy",
            "fallback": "Fallback solver",
            "one-turn": "One-turn solver",
        }[report["solver_kind"]]
        result = "solved" if solver[-1]["feedback"] == "GGGGG" else "unsolved"
        print(f"{name} ({len(solver)}/6, {result})")
        show_turns(solver)
    else:
        print("Supply the answer for a solver replay.")
