"""Answer pools shared by the native solver, review command and web exporter."""

DICTIONARIES = {
    "auto": "Automatic",
    "legacy": "Legacy",
    "combined": "Legacy + historical",
    "all": "All accepted",
    "weighted": "Weighted adaptive",
}

DESCRIPTIONS = {
    "auto": "Start with legacy answers. If none fit, try past solutions, then all accepted words.",
    "legacy": "Only the 2,309 answers covered by the saved policies.",
    "combined": "Legacy and historical answers together, counting each word once.",
    "all": "Every accepted word and past solution has equal weight.",
    "weighted": "Starting weights per word · 100× unused legacy, 4× past solutions, 1× other accepted. Clues update the odds.",
}


def pools_for(dictionary, answers, past, accepted):
    """Automatic keeps each fallback pool alive independently across turns."""
    if dictionary == "auto":
        return {"legacy": answers, "historical": past, "accepted": accepted}
    if dictionary == "legacy":
        return {"legacy": answers}
    if dictionary == "combined":
        return {"combined": list(dict.fromkeys(answers + past))}
    if dictionary in ("all", "weighted"):
        return {"weighted" if dictionary == "weighted" else "accepted": accepted}
    raise ValueError("Unknown answer dictionary.")


def prior_for(dictionary, answers, past):
    # Fixed per-word rates estimated from archived results. Past takes precedence
    # over legacy membership. Omitted words have unit weight.
    if dictionary == "weighted":
        return dict.fromkeys(answers, 100) | dict.fromkeys(past, 4)
    return {}


def active_pool(pools, dictionary, turn):
    for name, words in pools.items():
        if words:
            return name, words
    if dictionary in ("legacy", "combined"):
        raise ValueError(
            f"No {DICTIONARIES[dictionary]} answer matches turn {turn} and earlier clues. "
            "Check the tiles or choose All accepted."
        )
    raise ValueError(f"No accepted answer matches turn {turn} and earlier clues.")


def check_target(word, dictionary, pools, accepted):
    if word not in accepted:
        raise ValueError("Unknown solution. Choose an accepted word or past solution.")
    if not any(word in words for words in pools.values()):
        raise ValueError(
            f"{word.upper()} is outside {DICTIONARIES[dictionary]}. Choose Automatic or All accepted."
        )
