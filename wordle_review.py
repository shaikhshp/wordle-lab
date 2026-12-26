"""Offline game reviews. Score the decision before looking at its outcome."""
import hashlib
import json
import mmap
import struct
from collections import Counter
from contextlib import ExitStack
from math import log2
from pathlib import Path

from wordle_analyzer import ALL_GREEN, feedback_code, feedback_tiles, load_words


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
    header = struct.pack("<8sIII32s32s", b"WDFBMAT1", 1, len(guesses),
                         len(answers), guess_hash, answer_hash)
    if stream.read(84) != header or path.stat().st_size != 84 + len(guesses)*len(answers):
        raise ValueError(f"Incompatible feedback matrix at {path}. Check dictionary versions.")
    data = stack.enter_context(mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ))
    return data, {g: 84 + i*len(answers) for i, g in enumerate(guesses)}, {
        a: i for i, a in enumerate(answers)
    }


def measure(guess, candidates, matrix, columns):
    if matrix and guess in matrix[1]:
        data, offsets, _ = matrix
        start = offsets[guess]
        if columns is None:
            counts = Counter(data[start:start+len(candidates)])
        else:
            counts = Counter(data[start+i] for i in columns)
    else:
        counts = Counter(feedback_code(guess, a) for a in candidates)
    win = counts.pop(ALL_GREEN, 0)
    n = len(candidates)
    cost = sum(k*log2(k+1) for k in counts.values()) / n
    return cost, sum(k*k for k in counts.values()) / n, max(counts.values(), default=0), win, counts


def evaluate(guess, tiles, candidates, allowed, matrix, last):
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
        luck = 100*(worse + tied/2)/n

    if last or n == 1:
        best = guess if win else min(candidates)
        skill = 100 if win else 0
        best_expected = expected if win else measure(best, candidates, matrix, columns)[1]
    else:
        def rank(word):
            loss, mean, largest, possible, _ = measure(word, candidates, matrix, columns)
            return loss, mean, largest, -possible, word

        minimum, best_expected, _, _, best = min(map(rank, allowed))
        baseline = log2(n+1)
        skill = 100 * (baseline-cost)/(baseline-minimum)
    if n == 1:
        note = "Only one answer remained." if win else "You could have solved the remaining word."
    elif last:
        note = "Every candidate had equal odds." if win else "This guess had no chance to win on turn six."
    elif worst == n:
        note = "Every candidate would give the same feedback."
    elif skill >= 99.999999:
        note = "Tied for the best one-turn score." if best != guess else "Best one-turn score."
    else:
        note = f"{best.upper()} would leave {best_expected:.2f} candidates on average."
    return dict(guess=guess, feedback=tiles, before=n, after=remaining,
                possible_answer=bool(win), expected_left=expected, worst_left=worst,
                alternative=best, alternative_expected_left=best_expected,
                skill=round(skill, 2), luck=None if luck is None else round(luck, 2),
                note=note, remaining=survivors if not solved and remaining <= 15 else None), survivors


def policy_replay(args, answer, guesses, answers):
    """Only follow a matching, saved six-turn policy. Never launch a new search."""
    if answer not in answers:
        return None
    root = Path(__file__).resolve().parent / "outputs"
    path = root / f"wordle-{args.mode}.policy.zst"
    summary = root / f"wordle-{args.mode}.summary.json"
    if not path.exists() or not summary.exists():
        return None
    meta = json.loads(summary.read_text())
    if (meta["answer_hash"] != digest(args.answers).hex()
            or meta["guess_hash"] != digest(args.guesses).hex()):
        return None
    if digest(path).hex() != meta["policy_sha256"]:
        raise ValueError("Policy checksum mismatch.")
    try:
        import zstandard
    except ImportError:
        return None
    with path.open("rb") as stream, zstandard.ZstdDecompressor().stream_reader(stream) as reader:
        policy = json.load(reader)
    if (policy["mode"] != args.mode or policy["max_guesses"] != 6
            or policy["format_version"] != 1 or policy["answer_hash"] != meta["answer_hash"]
            or policy["guess_hash"] != meta["guess_hash"]):
        raise ValueError("Policy identity mismatch.")
    node = policy["nodes"][policy["root_node"]]
    route = []
    for _ in range(6):
        guess = guesses[node["best_guess"]]
        route.append(guess)
        code = feedback_code(guess, answer)
        if code == ALL_GREEN:
            return route
        edges = {edge["feedback"]: edge["child"] for edge in node["transitions"]}
        if code not in edges:
            break
        node = policy["nodes"][edges[code]]
    raise ValueError("Saved policy failed replay.")


def review_game(args):
    answers = load_words(args.answers)
    guesses = load_words(args.guesses)
    history = args.historical_answers
    past = load_words(history) if history.exists() and history.stat().st_size else []
    accepted = list(dict.fromkeys(guesses + answers + sorted(past)))
    moves, answer = parse_moves(args, accepted)
    pools = {"legacy": answers, "historical": past, "accepted": accepted}
    rows = []
    with ExitStack() as stack:
        base = open_matrix(stack, args.matrix, guesses, answers, digest(args.guesses), digest(args.answers))
        broad = None
        for index, (guess, tiles) in enumerate(moves):
            previous = moves[:index] if args.mode == "hard" else []
            if not legal(guess, previous):
                raise ValueError(f"Turn {index+1} violates hard mode.")
            tier = next(name for name, pool in pools.items() if pool)
            candidates = pools[tier]
            if tier != "legacy" and broad is None:
                key = hashlib.sha256(("\n".join(accepted)+"\n").encode()).digest()
                path = args.matrix.parent / "fallback" / key.hex()[:16] / "feedback-v1.bin"
                broad = open_matrix(stack, path, accepted, accepted, key, key)
            matrix = base if tier == "legacy" else broad
            allowed = (word for word in accepted if legal(word, previous))
            row, survivors = evaluate(guess, tiles, candidates, allowed, matrix, index == 5)
            for name, pool in pools.items():
                pools[name] = survivors if name == tier else [
                    a for a in pool if feedback_tiles(guess, a) == tiles
                ]
            if not pools["accepted"]:
                raise ValueError(f"No accepted answer matches turn {index+1} and earlier clues.")
            row.update(turn=index+1, universe=tier)
            if not survivors:
                new = next(name for name, pool in pools.items() if pool)
                row.update(after=0 if tiles == "GGGGG" else len(pools[new]), recovered_from=new,
                           remaining=None, note=f"Feedback outside {tier} set. Switched to {new}.")
            rows.append(row)

    def average(metric):
        values = [r[metric] for r in rows if r[metric] is not None and (
            r["before"] > 1 or (metric == "skill" and not r["possible_answer"])
        )]
        return round(sum(values)/len(values), 2) if values else None

    outcome = "solved" if moves[-1][1] == "GGGGG" else "lost" if len(rows) == 6 else "unfinished"
    return dict(mode=args.mode, outcome=outcome, answer=answer, turns=rows,
                skill=average("skill"), luck=average("luck"),
                policy_path=policy_replay(args, answer, guesses, answers))


def command_review(args):
    report = review_game(args)
    if args.json:
        print(json.dumps(report, indent=2))
        return

    def score(value):
        return "—" if value is None else f"{value:.1f}"

    print(f"{report['mode'].upper()}   {report['outcome'].upper()}   {len(report['turns'])}/6")
    print(f"One-turn skill {score(report['skill'])}/100   Luck {score(report['luck'])}/100 (50 neutral)")
    print(" #  Guess  Tiles    Candidates   Avg left   Worst   Skill   Luck   Pick")
    for r in report["turns"]:
        print(f"{r['turn']:2}  {r['guess'].upper()}  {r['feedback']}  "
              f"{r['before']:5} → {r['after']:<5} {r['expected_left']:8.2f} "
              f"{r['worst_left']:7} {score(r['skill']):>7} {score(r['luck']):>6}   "
              f"{r['alternative'].upper()}")
        print(f"    [{r['universe']}] {r['note']}")
        if r["remaining"]:
            print("    " + ", ".join(r["remaining"]).upper())
    if report["policy_path"]:
        path = report["policy_path"]
        print(f"Certified solver ({len(path)}/6)   " + " → ".join(path).upper())
    elif report["answer"]:
        print("No matching policy replay available.")
