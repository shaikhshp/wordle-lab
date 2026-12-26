"""Load a matching set of solver assets for Qt or export it for the web."""

import csv
import json
import sys
from pathlib import Path

import zstandard

from wordle_analyzer import load_words, feedback_code, ALL_GREEN
from wordle_dictionary import DICTIONARIES, pools_for, prior_for
from wordle_review import digest, legal, opening_for, top_guesses

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
OUTPUTS = ROOT / "outputs"


def dataset():
    meta = json.loads((DATA / "source.json").read_text())
    for key, name in [
        ("answers", "answers.txt"),
        ("allowed_guesses", "allowed_guesses.txt"),
        ("historical_answers", "historical_answers.txt"),
        ("historical_records", "historical_answers.jsonl"),
    ]:
        if digest(DATA / name).hex() != meta[key + "_sha256"]:
            raise ValueError(
                f"Stale metadata for {name}. Finish updating the data first."
            )
    answers = load_words(DATA / "answers.txt")
    guesses = load_words(DATA / "allowed_guesses.txt")
    dates = {
        r["print_date"]: r["solution"]
        for r in map(
            json.loads, (DATA / "historical_answers.jsonl").read_text().splitlines()
        )
    }
    history = sorted(set(dates.values()))
    if history != (DATA / "historical_answers.txt").read_text().split():
        raise ValueError("Historical index mismatch")
    with (OUTPUTS / "all_rankings.csv").open(newline="") as file:
        ranks = [
            [
                r["word"],
                *[
                    float(r[k])
                    for k in (
                        "score",
                        "entropy_bits",
                        "expected_remaining",
                        "worst_case_remaining",
                        "letter_coverage_pct",
                        "position_frequency_pct",
                        "unique_letters",
                        "feedback_patterns",
                    )
                ],
            ]
            for r in csv.DictReader(file)
        ]
    if sorted(x[0] for x in ranks) != sorted(guesses):
        raise ValueError("Regenerate the starter rankings for this guess list.")
    policies = {}
    for mode in ("normal", "hard"):
        path = OUTPUTS / f"wordle-{mode}.policy.zst"
        summary = json.loads((OUTPUTS / f"wordle-{mode}.summary.json").read_text())
        if digest(path).hex() != summary["policy_sha256"]:
            raise ValueError(f"{mode} policy checksum mismatch")
        with (
            path.open("rb") as f,
            zstandard.ZstdDecompressor().stream_reader(f) as stream,
        ):
            policy = json.load(stream)
        for record in (policy, summary):
            if (
                record["mode"] != mode
                or record["max_guesses"] != 6
                or record["answer_hash"] != meta["answers_sha256"]
                or record["guess_hash"] != meta["allowed_guesses_sha256"]
                or record["answer_count"] != len(answers)
                or record["guess_count"] != len(guesses)
            ):
                raise ValueError(
                    f"{mode} policy does not match the bundled dictionary."
                )
        if (
            policy["format_version"] != 1
            or summary["policy_format_version"] != 1
            or summary["status"] != "optimal-certified"
        ):
            raise ValueError("Unsupported policy")
        policies[mode] = dict(
            root=policy["root_node"], nodes=policy["nodes"], summary=summary
        )
    accepted = list(dict.fromkeys(guesses + history))
    openings = {
        k: opening_for(k, guesses, answers, history, accepted) for k in DICTIONARIES
    }
    return dict(
        answers=answers,
        guesses=guesses,
        openingPicks=openings["auto"],
        openings=openings,
        history=history,
        dates=dates,
        ranks=ranks,
        policies=policies,
    )


def replay(data, mode, answer):
    if answer not in data["answers"]:
        return []
    policy = data["policies"][mode]
    node = policy["nodes"][policy["root"]]
    route = []
    for _ in range(6):
        guess = data["guesses"][node["best_guess"]]
        pattern = feedback_code(guess, answer)
        route.append((guess, pattern, len(node["answers"])))
        if pattern == ALL_GREEN:
            return route
        node = policy["nodes"][
            next(
                edge["child"]
                for edge in node["transitions"]
                if edge["feedback"] == pattern
            )
        ]
    raise ValueError("Broken six-turn policy")


def verify(data):
    from collections import Counter
    from wordle_analyzer import feedback_tiles

    for mode, policy in data["policies"].items():
        histogram = Counter()
        for answer in data["answers"]:
            path = replay(data, mode, answer)
            previous = []
            for word, _, _ in path:
                if mode == "hard" and not legal(word, previous):
                    raise ValueError(f"Invalid hard-mode move {word}")
                previous.append((word, feedback_tiles(word, answer)))
            histogram[str(len(path))] += 1
        if any(
            histogram[str(i)] != policy["summary"]["turn_histogram"][str(i)]
            for i in range(1, 7)
        ):
            raise ValueError(f"{mode} histogram mismatch")
        total = sum(int(turn) * count for turn, count in histogram.items())
        root = policy["nodes"][policy["root"]]
        summary = policy["summary"]
        if (
            total != root["total_guesses"]
            or total != summary["exact_total_guesses"]
            or total != summary["root_lower_bound"]
            or total != summary["root_upper_bound"]
            or total / len(data["answers"]) != summary["expected_guesses"]
            or max(map(int, histogram)) != summary["worst_case_guesses"]
            or data["guesses"][root["best_guess"]] != summary["optimal_opener"]
        ):
            raise ValueError(f"{mode} replay disagrees with the certified summary")
        print(mode, "verified", histogram.total(), "solutions", file=sys.stderr)


if __name__ == "__main__":
    data = dataset()
    verify(data)
    # A daily history update can change the combined and weighted openers.
    # Recompute them once on the build machine, never on the browser UI thread.
    accepted = list(dict.fromkeys(data["guesses"] + data["history"]))
    for name, picks in data["openings"].items():
        if not picks:
            answers, past = data["answers"], data["history"]
            pool = next(iter(pools_for(name, answers, past, accepted).values()))
            data["openings"][name] = [
                r.guess
                for r in top_guesses(
                    pool, accepted, None, False, prior_for(name, answers, past)
                )
            ]
    out = ROOT / "web/public/dataset.json"
    out.parent.mkdir(exist_ok=True, parents=True)
    out.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
