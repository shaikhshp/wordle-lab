"""Interactive dictionary decisions shared by the CLI and native client."""

import math
from collections import Counter, defaultdict
from time import monotonic

from wordle_analyzer import feedback_code, feedback_tiles, load_words
from wordle_dictionary import pools_for, prior_for, active_pool, check_target
from wordle_review import legal, top_guesses, opening_for


def parse(text):
    from wordle_solver import normalize_feedback

    moves = []
    for item in text.replace(",", " ").split():
        g, _, t = item.partition(":")
        moves.append((g.lower(), normalize_feedback(t)))
    return moves


def vocabulary(data):
    return list(dict.fromkeys(data["guesses"] + data["history"]))


def position(data, mode, moves, dictionary="auto", *, include_pools=False, limit=6):
    if len(moves) > limit:
        raise ValueError(f"At most {limit} guesses")
    accepted = vocabulary(data)
    pools = pools_for(dictionary, data["answers"], data["history"], accepted)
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
        broad = pools.get("accepted", next(iter(pools.values())))
        keep = {a for a in broad if feedback_code(g, a) == pattern}
        pools = {name: [a for a in words if a in keep] for name, words in pools.items()}
        active_pool(pools, dictionary, i)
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
    tier, pool = active_pool(pools, dictionary, len(moves))
    constraint = dict(greens=greens, minimum_counts=counts) if mode == "hard" else None
    node = None
    if tier == "legacy" and not solved and "policies" in data and limit == 6:
        for record in data["policies"][mode]["nodes"]:
            if (
                record["turns_remaining"] == 6 - len(moves)
                and record["hard_constraint"] == constraint
                and len(record["answers"]) == len(pool)
                and [data["answers"][x] for x in record["answers"]] == pool
            ):
                node = record
                break
    if include_pools:
        return tier, pool, node, solved, pools
    return tier, pool, node, solved


def branches(data, dictionary, pools, guess):
    """Return the first nonempty answer tier for every reachable pattern."""
    prior = prior_for(dictionary, data["answers"], data["history"])
    results = {}
    active = next(name for name, words in pools.items() if words)
    for name, words in pools.items():
        groups = defaultdict(list)
        for a in words:
            groups[feedback_tiles(guess, a)].append(a)
        total = sum(prior.get(a, 1) for a in words)
        for pattern, group in sorted(groups.items(), key=lambda item: -len(item[1])):
            hint = "Solved" if pattern == "GGGGG" else f"{len(group)} {name}"
            if prior or name == active:
                hint += f" · {sum(prior.get(a, 1) for a in group) / total:.2%}"
            results.setdefault(pattern, hint)
    return results


def choices_for(data, mode, moves, dictionary, pool, limit=6):
    choices = (not moves and data["openings"][dictionary]) or vocabulary(data)
    if mode == "hard":
        choices = [w for w in choices if legal(w, moves)]
    prior = prior_for(dictionary, data["answers"], data["history"])
    return top_guesses(pool, choices, None, len(moves) == limit - 1, prior)


def simulate(data, mode, answer, dictionary="auto"):
    accepted = vocabulary(data)
    check_target(
        answer,
        dictionary,
        pools_for(dictionary, data["answers"], data["history"], accepted),
        accepted,
    )
    moves = []
    while len(moves) < 6:
        _, pool, node, _ = position(data, mode, moves, dictionary)
        if node:
            guess = data["guesses"][node["best_guess"]]
        else:
            guess = choices_for(data, mode, moves, dictionary, pool)[0].guess
        pattern = feedback_tiles(guess, answer)
        moves.append((guess, pattern))
        if pattern == "GGGGG":
            break
    return moves


def exact_position(pool, allowed, moves, mode, prior, seconds, limit=6):
    """Exact search for custom pools, isolated from the uniform Rust policy cache."""
    deadline = monotonic() + seconds if seconds else math.inf
    memo = {}

    def mass(words):
        return sum(prior.get(w, 1) for w in words)

    def bound(words):
        # One answer at most can finish in one turn. The rest need at least two.
        return 2 * mass(words) - max(prior.get(w, 1) for w in words)

    def solve(words, choices, history):
        if monotonic() >= deadline:
            raise TimeoutError
        left = limit - len(history)
        if left <= 0:
            return None
        if len(words) == 1:
            return (mass(words), 1, words[0])
        if left == 1 or (left == 2 and len(words) > 243):
            return None
        key = (tuple(words), left, tuple(history) if mode == "hard" else ())
        if key in memo:
            return memo[key]
        total_mass = mass(words)
        candidates = set(words)
        best = None
        for g in [*words, *(w for w in choices if w not in candidates)]:
            if monotonic() >= deadline:
                raise TimeoutError
            buckets = defaultdict(list)
            for a in words:
                if a != g:
                    buckets[feedback_code(g, a)].append(a)
            groups = sorted(buckets.values(), key=len, reverse=True)
            if len(groups[0]) == len(words) or (left == 2 and len(groups[0]) > 1):
                continue
            total = total_mass + sum(map(bound, groups))
            if best and total > best[0]:
                continue
            worst = 2
            for group in groups:
                if len(group) == 1:
                    continue
                step = (g, feedback_tiles(g, group[0]))
                next_choices = (
                    choices
                    if mode == "normal"
                    else [w for w in choices if legal(w, [step])]
                )
                result = solve(group, next_choices, history + [step])
                if not result:
                    break
                total += result[0] - bound(group)
                worst = max(worst, result[1] + 1)
                if best and total > best[0]:
                    break
            else:
                candidate = (total, worst, g)
                if best is None or candidate < best:
                    best = candidate
        if len(memo) < 30000:
            memo[key] = best
        return best

    if mode == "hard":
        allowed = [w for w in allowed if legal(w, moves)]
    try:
        result = solve(pool, allowed, moves)
    except TimeoutError:
        return dict(
            search_timed_out=True,
            message="Time expired. No exact result. Try comparing one-turn picks.",
        )
    if not result:
        return dict(message="No guaranteed finish in the turns left.")
    return dict(
        best_guess=result[2],
        expected_remaining_guesses=result[0] / mass(pool),
        worst_remaining_depth=result[1],
    )


def dictionary_query(args, history, strategy, timeout):
    """Strict legacy validation or a standalone query for a broader prior."""
    if not 1 <= args.max_guesses <= 10 or timeout < 0:
        raise ValueError("Use a turn limit of 1–10 and a nonnegative timeout.")
    answers = load_words(args.answers)
    guesses = load_words(args.guesses)
    archive = args.historical_answers
    past = load_words(archive) if archive.exists() and archive.stat().st_size else []
    data = dict(
        answers=answers, guesses=list(dict.fromkeys(guesses + answers)), history=past
    )
    accepted = vocabulary(data)
    dictionary = args.dictionary
    moves = parse(history)
    try:
        tier, pool, _, solved = position(
            data, args.mode, moves, dictionary, limit=args.max_guesses
        )
    except ValueError as error:
        return dict(
            candidate_universe=dictionary,
            status="contradictory-history",
            message=str(error),
            candidate_count=0,
            candidates=[],
        )
    if dictionary == "legacy":
        # The strict pool is still viable. Rust can now safely query its policy.
        return None
    result = dict(
        candidate_universe=tier,
        dictionary=dictionary,
        candidate_count=len(pool),
        candidates=pool,
    )
    if solved:
        return dict(result, status="solved")
    left = args.max_guesses - len(moves)
    if not left:
        return dict(
            result, status="no-guaranteed-policy", message="Turn limit reached."
        )
    prior = prior_for(dictionary, answers, past)
    attempt = (
        strategy == "exact"
        or len(pool) == 1
        or (strategy == "auto" and timeout > 0 and len(pool) <= 10)
    )
    message = "One-turn pick. No six-turn guarantee."
    if attempt:
        proof = exact_position(
            pool,
            accepted,
            moves,
            args.mode,
            prior,
            0 if strategy == "exact" else timeout,
            args.max_guesses,
        )
        if "best_guess" in proof:
            return dict(result, status="exact", source="dictionary search", **proof)
        if not proof.get("search_timed_out"):
            return dict(result, status="no-guaranteed-policy", **proof)
        message = "Time expired. Showing a one-turn pick."
        result["search_timed_out"] = True
    data["openings"] = {
        dictionary: opening_for(dictionary, guesses, answers, past, accepted)
    }
    pick = choices_for(data, args.mode, moves, dictionary, pool, args.max_guesses)[0]
    return dict(
        result,
        status="one-turn",
        source="one-turn ranking",
        best_guess=pick.guess,
        expected_candidates_after_guess=pick.mean,
        worst_case_candidates_after_guess=pick.worst,
        message=message,
    )
