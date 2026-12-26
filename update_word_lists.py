#!/usr/bin/env python3
"""Update Wordle's accepted words, legacy answers, and official answer history."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Sequence
from zoneinfo import ZoneInfo


WORDLE_URL = "https://wordle.rd.nyt.net/"
DAILY_URL = "https://www.nytimes.com/svc/wordle/v2/{day}.json"
HISTORY_START = date(2021, 6, 19)
NYT_TIMEZONE = ZoneInfo("America/New_York")
DATA_DIR = Path(__file__).with_name("data")
HISTORY_JSONL = DATA_DIR / "historical_answers.jsonl"
HISTORY_WORDS = DATA_DIR / "historical_answers.txt"


def fetch_text(url: str) -> tuple[str, str]:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 wordle-starter-analyzer/2.0"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8"), response.geturl()


def fetch_json_with_retries(
    url: str,
    *,
    attempts: int = 4,
    fetcher: Callable[[str], tuple[str, str]] = fetch_text,
) -> tuple[dict[str, object], str]:
    delay = 0.5
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            payload, final_url = fetcher(url)
            value = json.loads(payload)
            if not isinstance(value, dict):
                raise ValueError("endpoint returned a non-object JSON value")
            return value, final_url
        except (OSError, ValueError, json.JSONDecodeError, urllib.error.URLError) as error:
            last_error = error
            if attempt + 1 < attempts:
                time.sleep(delay)
                delay *= 2
    assert last_error is not None
    raise last_error


def find_javascript_url(page: str, page_url: str) -> str:
    script_paths = re.findall(r'<script[^>]+src=["\']([^"\']+\.js)["\']', page)
    matches = [path for path in script_paths if "wordle" in path.lower()]
    if not matches:
        raise ValueError("Could not find the Wordle JavaScript file in the game page")
    return urllib.parse.urljoin(page_url, matches[-1])


def extract_word_lists(javascript: str) -> tuple[list[str], list[str]]:
    """Return the legacy sequence and the bundle's complete accepted-word array."""
    candidates = list(re.finditer(r'((?:"[a-z]{5}",){100,}"[a-z]{5}")', javascript))
    if not candidates:
        raise ValueError("Could not locate a five-letter word array in the app")
    word_block = max(candidates, key=lambda match: len(match.group(1))).group(1)
    all_words = re.findall(r'"([a-z]{5})"', word_block)
    if len(all_words) < 10_000 or len(all_words) != len(set(all_words)):
        raise ValueError("The embedded word array has an unexpected shape")
    split_at = next(
        (index for index in range(1, len(all_words)) if all_words[index] < all_words[index - 1]),
        None,
    )
    if split_at is None or split_at < 5_000 or len(all_words) - split_at < 1_000:
        raise ValueError("Could not distinguish accepted-only words from legacy answers")
    legacy_answers = all_words[split_at:]
    if legacy_answers[:3] != ["cigar", "rebut", "sissy"]:
        raise ValueError("The legacy answer section failed its sanity check")
    return legacy_answers, all_words


def validate_history_record(record: dict[str, object], expected_date: date) -> None:
    if record.get("print_date") != expected_date.isoformat():
        raise ValueError(f"endpoint returned the wrong print_date for {expected_date}")
    solution = record.get("solution")
    if not isinstance(solution, str) or not re.fullmatch(r"[a-z]{5}", solution):
        raise ValueError(f"invalid solution for {expected_date}: {solution!r}")
    puzzle_id = record.get("id")
    if not isinstance(puzzle_id, int) or puzzle_id < 0:
        raise ValueError(f"invalid puzzle id for {expected_date}: {puzzle_id!r}")


def parse_history_records(path: Path = HISTORY_JSONL) -> dict[date, dict[str, object]]:
    if not path.exists():
        return {}
    records: dict[date, dict[str, object]] = {}
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
            record_date = date.fromisoformat(str(record["print_date"]))
            validate_history_record(record, record_date)
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
            raise ValueError(f"Invalid historical record at {path}:{line_number}: {error}") from error
        if record_date in records and records[record_date] != record:
            raise ValueError(f"Conflicting historical records for {record_date}")
        records[record_date] = record
    return records


def dates_between(first: date, last: date) -> Iterable[date]:
    current = first
    while current <= last:
        yield current
        current += timedelta(days=1)


def encode_history(records: dict[date, dict[str, object]]) -> str:
    return "".join(
        json.dumps(records[day], sort_keys=True, separators=(",", ":")) + "\n"
        for day in sorted(records)
    )


def encoded_word_list(words: Iterable[str]) -> str:
    return "".join(f"{word}\n" for word in words)


def write_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(content, encoding="utf-8", newline="\n")
    temporary.replace(path)


def update_history(
    through: date,
    *,
    records: dict[date, dict[str, object]] | None = None,
    fetcher: Callable[[str], tuple[str, str]] = fetch_text,
    progress_path: Path = HISTORY_JSONL,
) -> dict[date, dict[str, object]]:
    records = dict(parse_history_records(progress_path) if records is None else records)
    for day in dates_between(HISTORY_START, through):
        if day in records:
            continue
        endpoint = DAILY_URL.format(day=day.isoformat())
        raw, final_url = fetch_json_with_retries(endpoint, fetcher=fetcher)
        record = {
            "print_date": raw.get("print_date"),
            "id": raw.get("id"),
            "solution": str(raw.get("solution", "")).lower(),
            "source": final_url,
        }
        validate_history_record(record, day)
        records[day] = record
        write_atomic(progress_path, encode_history(records))
    return records


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def history_cutoff(args: argparse.Namespace, today: date) -> date:
    if args.through is not None:
        through = date.fromisoformat(args.through)
        if through >= today and not args.include_today:
            raise ValueError("Use --include-today to include today's solution")
    else:
        through = today if args.include_today else today - timedelta(days=1)
    if through > today:
        raise ValueError("Historical updates cannot request future dates")
    if through < HISTORY_START:
        raise ValueError(f"Historical cutoff must be on or after {HISTORY_START}")
    return through


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--include-today", action="store_true", help="include today's answer (spoiler)")
    parser.add_argument("--through", help="last historical date in YYYY-MM-DD form")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--skip-history", action="store_true", help="only refresh the JavaScript lists")
    source.add_argument("--history-only", action="store_true", help="preserve the certified word lists")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.history_only:
            meta = json.loads((DATA_DIR / "source.json").read_text(encoding="utf-8"))
            final_page_url, final_javascript_url = meta["source_page"], meta["javascript_url"]
            legacy_answers = (DATA_DIR / "answers.txt").read_text().split()
            accepted = (DATA_DIR / "allowed_guesses.txt").read_text().split()
        else:
            page, final_page_url = fetch_text(WORDLE_URL)
            javascript_url = find_javascript_url(page, final_page_url)
            javascript, final_javascript_url = fetch_text(javascript_url)
            legacy_answers, accepted = extract_word_lists(javascript)
        today = datetime.now(NYT_TIMEZONE).date()
        through = history_cutoff(args, today)
        if args.include_today:
            print("Warning: the historical archive will contain today's Wordle answer.", file=sys.stderr)
        history = parse_history_records()
        if not args.skip_history:
            progress = DATA_DIR / "historical.partial"
            for day, record in parse_history_records(progress).items():
                if history.get(day, record) != record:
                    raise ValueError(f"Conflicting record for {day}")
                if day <= through:
                    history[day] = record
            history = update_history(through, records=history, progress_path=progress)
    except (OSError, ValueError, json.JSONDecodeError, urllib.error.URLError) as error:
        print(f"Download failed: {error}", file=sys.stderr)
        return 1

    answers_text = encoded_word_list(legacy_answers)
    accepted_text = encoded_word_list(accepted)
    history_text = encode_history(history)
    historical_words = sorted({str(record["solution"]) for record in history.values()})
    historical_text = encoded_word_list(historical_words)
    if not args.history_only:
        write_atomic(DATA_DIR / "answers.txt", answers_text)
        write_atomic(DATA_DIR / "allowed_guesses.txt", accepted_text)
    write_atomic(HISTORY_JSONL, history_text)
    write_atomic(HISTORY_WORDS, historical_text)
    metadata = {
        "downloaded_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_page": final_page_url,
        "javascript_url": final_javascript_url,
        "legacy_answer_count": len(legacy_answers),
        "answer_count": len(legacy_answers),
        "accepted_guess_count": len(accepted),
        "historical_record_count": len(history),
        "historical_unique_answer_count": len(historical_words),
        "historical_first_date": min(history).isoformat() if history else None,
        "historical_through_date": max(history).isoformat() if history else None,
        "legacy_answers_sha256": sha256(answers_text),
        "answers_sha256": sha256(answers_text),
        "allowed_guesses_sha256": sha256(accepted_text),
        "historical_records_sha256": sha256(history_text),
        "historical_answers_sha256": sha256(historical_text),
        "history_endpoint": DAILY_URL,
        "note": (
            "answers.txt is the legacy 2,309-word certification set, not a complete "
            "list of future NYT answers. Historical answers are official published results."
        ),
    }
    write_atomic(DATA_DIR / "source.json", json.dumps(metadata, indent=2) + "\n")
    print(
        f"Saved {len(legacy_answers):,} legacy answers, {len(accepted):,} accepted guesses, "
        f"and {len(history):,} historical daily records."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
