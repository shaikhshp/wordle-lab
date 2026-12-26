#!/usr/bin/env python3
"""Friendly Python interface for the exact Rust Wordle solver."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Sequence


PROJECT_DIR = Path(__file__).resolve().parent
RUST_DIR = PROJECT_DIR / "solver_core"
ENGINE = RUST_DIR / "target" / "release" / ("wordle-optimal.exe" if os.name == "nt" else "wordle-optimal")
DEFAULT_ANSWERS = PROJECT_DIR / "data" / "answers.txt"
DEFAULT_GUESSES = PROJECT_DIR / "data" / "allowed_guesses.txt"
DEFAULT_HISTORICAL_ANSWERS = PROJECT_DIR / "data" / "historical_answers.txt"
DEFAULT_MATRIX = PROJECT_DIR / "work" / "solver-cache" / "feedback-v1.bin"
DEFAULT_CHECKPOINTS = PROJECT_DIR / "work" / "solver-cache"
DEFAULT_OUTPUTS = PROJECT_DIR / "outputs"


def newest_source_mtime() -> float:
    sources = [RUST_DIR / "Cargo.toml", RUST_DIR / "Cargo.lock"]
    sources.extend((RUST_DIR / "src").glob("*.rs"))
    return max(path.stat().st_mtime for path in sources if path.exists())


def ensure_engine(force: bool = False) -> Path:
    needs_build = (
        force
        or not ENGINE.exists()
        or ENGINE.stat().st_mtime < newest_source_mtime()
    )
    if not needs_build:
        return ENGINE

    print("Building the optimized solver engine…", file=sys.stderr)
    environment = os.environ.copy()
    environment.setdefault(
        "CARGO_HOME",
        str(PROJECT_DIR / "work" / "cargo-home"),
    )
    completed = subprocess.run(
        [
            "cargo",
            "build",
            "--release",
            "--manifest-path",
            str(RUST_DIR / "Cargo.toml"),
        ],
        cwd=PROJECT_DIR,
        env=environment,
        check=False,
    )
    if completed.returncode != 0 or not ENGINE.exists():
        raise RuntimeError("The Rust solver engine could not be built.")
    return ENGINE


def data_arguments(args: argparse.Namespace) -> list[str]:
    return [
        "--answers",
        str(args.answers),
        "--guesses",
        str(args.guesses),
        "--historical-answers",
        str(args.historical_answers),
        "--matrix",
        str(args.matrix),
        "--jobs",
        str(args.jobs),
    ]


def run_engine(
    arguments: Sequence[str],
    *,
    capture: bool = True,
) -> str:
    engine = ensure_engine()
    completed = subprocess.run(
        [str(engine), *arguments],
        cwd=PROJECT_DIR,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"Solver command failed with exit code {completed.returncode}.")
    return completed.stdout if capture else ""


def default_policy(mode: str) -> Path:
    return DEFAULT_OUTPUTS / f"wordle-{mode}.policy.zst"


def default_summary(mode: str) -> Path:
    return DEFAULT_OUTPUTS / f"wordle-{mode}.summary.json"


def normalize_feedback(value: str) -> str:
    normalized = (
        value.strip()
        .upper()
        .replace("⬛", "B")
        .replace("⬜", "B")
        .replace("🟨", "Y")
        .replace("🟦", "Y")
        .replace("🟩", "G")
        .replace("🟧", "G")
        .translate(str.maketrans({"0": "B", "1": "Y", "2": "G"}))
    )
    if len(normalized) != 5 or any(tile not in "BYG" for tile in normalized):
        raise ValueError("Feedback must contain five B/Y/G tiles, 0/1/2, or Wordle emoji.")
    return normalized


def request_suggestion(
    args: argparse.Namespace,
    history: str,
    policy: Path | None,
    *,
    fallback_strategy: str | None = None,
    fallback_timeout: int | None = None,
) -> dict[str, object]:
    if args.dictionary != "auto":
        from wordle_decisions import dictionary_query

        selected = dictionary_query(
            args, history, fallback_strategy or args.fallback_strategy,
            args.fallback_timeout if fallback_timeout is None else fallback_timeout,
        )
        if selected is not None:
            return selected
    command = [
        "suggest",
        *data_arguments(args),
        "--mode",
        args.mode,
        "--history",
        history,
        "--max-guesses",
        str(args.max_guesses),
        "--memory-gb",
        str(args.memory_gb),
        "--checkpoint-dir",
        str(args.checkpoint_dir),
        "--fallback-strategy",
        fallback_strategy or args.fallback_strategy,
        "--fallback-timeout",
        str(args.fallback_timeout if fallback_timeout is None else fallback_timeout),
    ]
    if policy is not None and policy.exists():
        command.extend(["--policy", str(policy)])
    return json.loads(run_engine(command))


def print_suggestion(result: dict[str, object], *, show_candidates: bool = True) -> None:
    status = result["status"]
    if status == "solved":
        print("Solved.")
        return
    universe = str(result.get("candidate_universe", "legacy"))
    print(f"Remaining candidates: {result['candidate_count']} ({universe} set)")
    if status == "contradictory-history" or status == "no-guaranteed-policy":
        print(result.get("message") or "No guaranteed policy is available.")
        candidates = result.get("candidates", [])
        if candidates:
            print("Candidates: " + ", ".join(str(word).upper() for word in candidates))
        return

    if status == "one-turn":
        print(result["message"])
        print(f"Suggested guess   {str(result['best_guess']).upper()}")
        print(
            f"Average left   {result['expected_candidates_after_guess']:.2f}   "
            f"Worst   {result['worst_case_candidates_after_guess']}"
        )
        if show_candidates and len(result["candidates"]) <= 30:
            print("Candidates   " + ", ".join(result["candidates"]).upper())
        return

    if status.startswith("fallback-"):
        print("Fallback active: no legacy answer matches this feedback history.")
        if result.get("message"):
            print(result["message"])

    if status == "fallback-heuristic":
        if result.get("best_guess") is not None:
            print(f"Heuristic next guess: {str(result['best_guess']).upper()}")
            print(f"Composite score: {float(result['heuristic_score']):.2f}/100")
            print(
                "Expected candidates after guess: "
                f"{float(result['expected_candidates_after_guess']):.2f}"
            )
            print(
                "Worst feedback branch: "
                f"{result['worst_case_candidates_after_guess']} candidates"
            )
        if result.get("search_timed_out"):
            print("The exact attempt timed out; completed subproblems were checkpointed.")
        candidates = result.get("candidates", [])
        if show_candidates and len(candidates) <= 30:
            print("Candidates: " + ", ".join(str(word).upper() for word in candidates))
        return

    print(f"Optimal next guess: {str(result['best_guess']).upper()}")
    print(
        "Expected guesses from here: "
        f"{float(result['expected_remaining_guesses']):.6f}"
    )
    print(f"Worst case from here: {result['worst_remaining_depth']} guesses")
    print(f"Source: {result['source']}")
    candidates = result.get("candidates", [])
    if show_candidates and len(candidates) <= 30:
        print("Candidates: " + ", ".join(str(word).upper() for word in candidates))


def command_build(args: argparse.Namespace) -> None:
    command = [
        "build",
        *data_arguments(args),
        "--mode",
        args.mode,
        "--max-guesses",
        str(args.max_guesses),
        "--memory-gb",
        str(args.memory_gb),
        "--checkpoint-dir",
        str(args.checkpoint_dir),
        "--output-dir",
        str(args.output_dir),
    ]
    summaries = json.loads(run_engine(command))
    for summary in summaries:
        print()
        print(f"{summary['mode'].upper()} POLICY: certified optimal")
        print(f"Optimal opener: {summary['optimal_opener'].upper()}")
        print(f"Expected guesses: {summary['expected_guesses']:.6f}")
        print(f"Worst case: {summary['worst_case_guesses']}")
        print(f"Policy states: {summary['policy_node_count']:,}")


def command_prepare_fallback(args: argparse.Namespace) -> None:
    command = [
        "prepare-fallback",
        *data_arguments(args),
        "--checkpoint-dir",
        str(args.checkpoint_dir),
    ]
    run_engine(command, capture=False)


def command_suggest(args: argparse.Namespace) -> None:
    policy = args.policy or default_policy(args.mode)
    result = request_suggestion(args, args.history, policy)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print_suggestion(result)


def command_play(args: argparse.Namespace) -> None:
    policy = args.policy or default_policy(args.mode)
    history: list[str] = []
    print(f"Wordle assistant · {args.mode} mode · {args.dictionary} dictionary")
    print("B = gray, Y = yellow, G = green. Press Ctrl+C to stop.\n")
    while len(history) < args.max_guesses:
        result = request_suggestion(
            args,
            ",".join(history),
            policy,
            fallback_strategy="heuristic" if args.dictionary == "auto" else args.fallback_strategy,
        )
        if result["status"] == "fallback-heuristic":
            print("\nThe certified answer list no longer matches the feedback.")
            print("Choose fallback search for this turn:")
            print("  1. Try exact search for 10 seconds (default)")
            print("  2. Try exact search for 60 seconds")
            print("  3. Run exact search without a time limit")
            print("  4. Use the immediate heuristic suggestion")
            while True:
                selection = input("Selection [1]: ").strip() or "1"
                if selection in {"1", "2", "3", "4"}:
                    break
                print("Enter 1, 2, 3, or 4.")
            if selection in {"1", "2"}:
                result = request_suggestion(
                    args,
                    ",".join(history),
                    policy,
                    fallback_strategy="auto",
                    fallback_timeout=10 if selection == "1" else 60,
                )
            elif selection == "3":
                result = request_suggestion(
                    args,
                    ",".join(history),
                    policy,
                    fallback_strategy="exact",
                )
        print_suggestion(result)
        if result["status"] not in {"exact", "fallback-exact", "fallback-heuristic", "one-turn"}:
            return
        if result.get("best_guess") is None:
            return
        guess = str(result["best_guess"])
        while True:
            try:
                feedback = normalize_feedback(input(f"Feedback for {guess.upper()}: "))
                break
            except ValueError as error:
                print(error)
        history.append(f"{guess}:{feedback}")
        if feedback == "GGGGG":
            print(f"Solved in {len(history)} guesses.")
            return
        print()
    print("The six-turn limit has been reached.")


def command_inspect(args: argparse.Namespace) -> None:
    policy = args.policy or default_policy(args.mode)
    summary = args.summary or default_summary(args.mode)
    command = ["inspect", "--policy", str(policy)]
    if summary.exists():
        command.extend(["--summary", str(summary)])
    value = json.loads(run_engine(command))
    if args.json:
        print(json.dumps(value, indent=2))
        return
    if "optimal_opener" in value:
        print(f"Status: {value['status']}")
        print(f"Mode: {value['mode']}")
        print(f"Engine: {value['engine_version']}")
        print(f"Candidate answers: {value['answer_count']:,}")
        print(f"Accepted guesses: {value['guess_count']:,}")
        print(f"Optimal opener: {value['optimal_opener'].upper()}")
        print(f"Exact total guesses: {value['exact_total_guesses']:,}")
        print(f"Expected guesses: {value['expected_guesses']:.6f}")
        print(f"Worst case: {value['worst_case_guesses']}")
        print(f"Turn distribution: {value['turn_histogram']}")
        print(f"Policy states: {value['policy_node_count']:,}")
        print(
            "Certified root bounds: "
            f"{value['root_lower_bound']} = {value['root_upper_bound']}"
        )
        print(f"Policy SHA-256: {value['policy_sha256']}")
    else:
        print(json.dumps(value, indent=2))


def command_verify(args: argparse.Namespace) -> None:
    policy = args.policy or default_policy(args.mode)
    command = [
        "verify",
        *data_arguments(args),
        "--policy",
        str(policy),
        "--checkpoint-dir",
        str(args.checkpoint_dir),
        "--memory-gb",
        str(args.memory_gb),
    ]
    if args.audit:
        command.append("--audit")
    report = json.loads(run_engine(command))
    print(json.dumps(report, indent=2) if args.json else "Policy verification passed.")
    if not args.json:
        print(f"Answers replayed: {report['answers_verified']:,}")
        print(f"Expected guesses: {report['expected_guesses']:.6f}")
        print(f"Worst case: {report['worst_case_guesses']}")


def add_data_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--answers", type=Path, default=DEFAULT_ANSWERS)
    parser.add_argument("--guesses", type=Path, default=DEFAULT_GUESSES)
    parser.add_argument(
        "--historical-answers",
        type=Path,
        default=DEFAULT_HISTORICAL_ANSWERS,
    )
    parser.add_argument("--matrix", type=Path, default=DEFAULT_MATRIX)
    parser.add_argument("--jobs", type=int, default=0)


def add_query_arguments(parser: argparse.ArgumentParser) -> None:
    add_data_arguments(parser)
    parser.add_argument("--mode", choices=("normal", "hard"), default="normal")
    parser.add_argument("--policy", type=Path)
    parser.add_argument("--max-guesses", type=int, default=6)
    parser.add_argument("--memory-gb", type=float, default=14.0)
    parser.add_argument("--checkpoint-dir", type=Path, default=DEFAULT_CHECKPOINTS)
    parser.add_argument(
        "--fallback-strategy",
        choices=("auto", "heuristic", "exact"),
        default="auto",
    )
    parser.add_argument("--fallback-timeout", type=int, default=10)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--rebuild-engine",
        action="store_true",
        help="recompile the Rust engine before running",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    from wordle_review import command_review
    from wordle_dictionary import DICTIONARIES

    review = subparsers.add_parser("review", help="score your guesses and replay a game")
    add_data_arguments(review)
    review.add_argument("--mode", choices=("normal", "hard"), default="normal")
    review.add_argument("--dictionary", choices=tuple(DICTIONARIES), default="auto")
    moves = review.add_mutually_exclusive_group(required=True)
    moves.add_argument("--guesses-played", "--played", nargs="+", metavar="WORD")
    moves.add_argument("--history", help="comma-separated WORD:TILES entries")
    review.add_argument("--answer", help="solution for a loss or an unfinished game")
    review.add_argument(
        "--show-remaining", action="store_true",
        help="reveal the matching answers after each guess on both boards",
    )
    review.add_argument("--json", action="store_true")
    review.set_defaults(handler=command_review)

    build = subparsers.add_parser("build", help="build certified optimal policies")
    add_data_arguments(build)
    build.add_argument("--mode", choices=("normal", "hard", "both"), default="both")
    build.add_argument("--max-guesses", type=int, default=6)
    build.add_argument("--memory-gb", type=float, default=14.0)
    build.add_argument("--checkpoint-dir", type=Path, default=DEFAULT_CHECKPOINTS)
    build.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUTS)
    build.set_defaults(handler=command_build)

    prepare = subparsers.add_parser(
        "prepare-fallback",
        help="precompute the broad accepted-word feedback matrix",
    )
    add_data_arguments(prepare)
    prepare.add_argument("--checkpoint-dir", type=Path, default=DEFAULT_CHECKPOINTS)
    prepare.set_defaults(handler=command_prepare_fallback)

    suggest = subparsers.add_parser("suggest", help="recommend a next guess for the selected dictionary")
    add_query_arguments(suggest)
    suggest.add_argument("--dictionary", choices=tuple(DICTIONARIES), default="auto")
    suggest.add_argument("--history", default="")
    suggest.add_argument("--json", action="store_true")
    suggest.set_defaults(handler=command_suggest)

    play = subparsers.add_parser("play", help="use the interactive assistant")
    add_query_arguments(play)
    play.add_argument("--dictionary", choices=tuple(DICTIONARIES), default="auto")
    play.set_defaults(handler=command_play)

    inspect = subparsers.add_parser("inspect", help="inspect a completed policy")
    inspect.add_argument("--mode", choices=("normal", "hard"), default="normal")
    inspect.add_argument("--policy", type=Path)
    inspect.add_argument("--summary", type=Path)
    inspect.add_argument("--json", action="store_true")
    inspect.set_defaults(handler=command_inspect)

    verify = subparsers.add_parser("verify", help="replay and audit a policy")
    add_query_arguments(verify)
    verify.add_argument("--audit", action="store_true")
    verify.add_argument("--json", action="store_true")
    verify.set_defaults(handler=command_verify)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.rebuild_engine:
            ensure_engine(force=True)
        args.handler(args)
    except (RuntimeError, OSError, ValueError, json.JSONDecodeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        message = "Stopped."
        if args.command == "build":
            message += " Completed subproblems remain checkpointed."
        print("\n" + message, file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
