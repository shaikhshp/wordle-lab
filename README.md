# Wordle Lab

**[Open Wordle Lab](https://shaikhshp.github.io/wordle-lab/)** · [Desktop setup](#native-desktop-app) · [Game reviews](#review-your-game) · [Development](#web-development)

![Tests and deployment](https://github.com/shaikhshp/wordle-lab/actions/workflows/checks.yml/badge.svg)

I started Wordle Lab to answer a question about my first guess. How much does a
good starter actually tell me, and how much does that change the rest of a game?
The project grew into a starter explorer, a six-turn recursive solver, an
assistant for games in progress, and a way to separate decision quality from luck.

**A personal project by [Sulaiman Shaikh](https://github.com/shaikhshp).**

## Which version should I use?

| Version | How to start | Where the solver runs |
|---|---|---|
| [Website](https://shaikhshp.github.io/wordle-lab/) | Open the link on a phone or computer. | Your browser loads both saved strategies and runs additional searches in TypeScript. |
| [Native desktop](#native-desktop-app) | Download the source, install the Python dependencies and run `python desktop.py`. | Qt reads the saved strategies directly. Rust builds on demand for legacy and automatic exact searches. |
| [Command line](#command-line-setup) | Download the source and run the Python commands. | The Python launcher compiles the Rust solver on demand. The starter analyzer and review commands also work with Python alone. |

Both [saved policies](outputs/) and the [Rust source](solver_core/src/) are
public. The policies contain the decisions for every answer along the optimal
paths. All three interfaces can use them immediately after setup. The project
ships source code and data. Compiled desktop installers, a hosted solver API
and the large search databases are outside the distribution.

## Try a game

Open **Assistant** in normal mode. Enter **TARSE** and set the marks to
`BYYBB`. You should see **BROND** with 69 legacy candidates left. Add
`BROND:BYBBB` to reach 10 candidates. You can also paste both turns at once
using `tarse:BYYBB,brond:BYBBB`. Select an earlier row to correct it.

| Mark | Meaning | Other inputs |
|---|---|---|
| B | Absent, or an extra copy | 0, ⬛, ⬜ |
| Y | Present elsewhere | 1, 🟨, 🟦 |
| G | Correct position | 2, 🟩, 🟧 |

Greens consume letters first, then yellows use unmatched copies from left to
right. A shared emoji grid alone lacks the guessed letters. Enter each word
with its five marks. Candidate lists can reveal the solution, so they start
collapsed.

### The six screens

- **Assistant** accepts your own guesses as well as the suggested one. Use
  **Review game** to transfer clues without retyping.
- **Starters** filters 14,855 words, compares up to five and exports the
  filtered rows as CSV. Select a word again to remove it. Weight changes
  affect the composite ranking only. The desktop editor uses **Apply**.
- **Solver** replays a target word or a past puzzle. Select a turn to
  explore a different branch. Tap each letter to cycle gray → yellow → green
  → gray, check the matching count and choose **Apply feedback**. You can
  also select a branch from the list. **Back** undoes one turn, **Root**
  returns to the opener and **Continue in Assistant** transfers your clues.
- **Review** accepts guesses in order or word/feedback pairs. Try
  `tarse cigar`, then select any row on either board to compare the top
  guesses or reveal the remaining answers. Use **Save game** to keep your result.
- **History** tracks wins, guesses per win, skill and luck. Unfinished games
  stay out of completed-game averages. Export a JSON backup before clearing
  browser data. Import it into the other client to move between devices.
- **Settings** controls appearance and clue visibility. Desktop settings
  also control CPU threads, memory budget and native maintenance jobs.

### Choosing an answer dictionary

In **Assistant**, **Solver** and **Review**, the selector next to Normal / Hard
changes which words may be answers. All five modes allow the same guesses
subject to hard-mode clues. The starter table uses the original 2,309 answers.
The clients remember your choice. Games saved before this feature open in
Automatic. Changing the dictionary rechecks Assistant clues, resets the Solver
tree and clears the previous review scores.

| Dictionary | CLI key | Possible answers |
|---|---|---|
| Automatic (default) | `auto` | Start with legacy answers. When none match all clues, try the archive, then the full accepted vocabulary. |
| Legacy | `legacy` | Only the 2,309 answers used to certify the saved policies. Incompatible clues produce an error. |
| Legacy + historical | `combined` | The union of legacy answers and past solutions from turn one, each counted once. |
| All accepted | `all` | All accepted guesses plus any archive-only words, with equal odds. |
| Weighted adaptive | `weighted` | The same broad pool with estimated starting probabilities that update after each clue. |

Try **TARSE** in Automatic with **YYYYY**. The legacy pool is empty and the
archive supplies **ASTER**. In All accepted, four words fit that pattern.
Try **GYYYY** for **TEARS**, an accepted word outside the bundled legacy
and historical lists. Automatic only widens the pool when needed. If you
want to include new answers even when legacy candidates still fit, choose
All accepted or Weighted adaptive. A replay uses its target only to generate
feedback. The solver makes its decision before seeing those tiles.

#### How weighted answers work

The model assigns 100 units to each unused legacy word, 4 to each past
solution (including legacy repeats), and 1 to each other word. These are
estimates from the 365 archived puzzles ending December 24, 2026. For each
day, group membership uses only earlier results. The calculation divides
each group's wins by the sum of its daily word counts. The three rates were 269/197,501,
34/663,034 and 62/4,561,540. Dividing by the smallest rate gives approximately
100, 4 and 1. These estimates describe the archive. Actual NYT odds are unknown.
Archive updates change which group a word belongs to. Historical replays
use the currently loaded archive, which may include the puzzle being replayed.

Each clue removes incompatible answers. Divide each survivor's weight by
the sum of all surviving weights to get its new probability. Candidate counts
still count unique words. Solver shows the probability of each feedback
branch. For example, if a 4-unit word and three 1-unit words remain, the
first has a 4/7 chance. The one-turn ranking, expected words left, luck
and exact expected guesses all use those probabilities. Last-turn skill
is the word's winning probability divided by the best available probability,
scaled to 100.

### Which recommendation am I seeing?

| Label | What it means |
|---|---|
| Saved policy | The complete state matches a decision in the bundled optimal tree. |
| Exact | A search finished for this state or only one answer remains. The guarantee applies to the active pool and remaining turns. |
| One-turn / heuristic | A fast information-based pick. There is no six-turn guarantee. |

The browser checks saved states first. For other states it can run a bounded
recursive search in a Web Worker. Choose 1, 10 or 60 seconds. You can stop
the calculation. Native **Run exact search** uses Rust for Automatic and
Legacy. The desktop 10/60-second options apply to fallback searches and the
three expanded pools. A legacy deviation may take longer. Use **Compare
one-turn picks** for a fast estimate.

The expanded pools use one-turn recommendations for Solver replays and
Review. To attempt a proof for a position, open it in Assistant and choose
exact search. Custom dictionary searches run in a Python worker on desktop
and in a TypeScript worker on the web, using an in-memory cache. They minimize
weighted or uniform expected guesses subject to the same six-turn limit.
Every possible answer must still be solvable. A timeout leaves the position
uncertified. The original policy files and Rust checkpoints stay separate.

No public future-answer pool is assumed. The historical archive contains
past spoilers. The website uses a data snapshot and never asks for today's
answer to generate a suggestion.

## Native desktop app

The desktop client uses **PySide6 / Qt Widgets**. It runs in its own window
without a browser or local web server. Use a writable checkout, Python 3.11
to 3.13 (3.13 tested), and a current stable [Rust toolchain](https://rustup.rs/)
with Cargo for native computation. Install platform build tools for Rust
if your OS requires them. On Linux you also need a graphical session and Qt
platform libraries. On minimal Ubuntu installations, install `libegl1`,
`libgl1`, `libxkbcommon0` and `libxcb-cursor0` if needed. No Node.js installation is needed for desktop.

```bash
git clone https://github.com/shaikhshp/wordle-lab.git
cd wordle-lab
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python desktop.py
```

On Windows PowerShell, use `py -3.13 -m venv .venv` and
`.\.venv\Scripts\Activate.ps1` instead of the Unix activation step.
Run commands from the repository root. The first engine task may download
and compile Rust dependencies. You do **not** need to rebuild the policies.
Saved policy lookup, tree exploration and the ranking table work directly
with the included data.

If you want to prepare the engine and the optional broad matrix ahead of
time, run `python wordle_solver.py prepare-fallback`. The standard matrix
uses about 33 MiB, the broad matrix about 211 MiB. Full recursive builds
can take hours and several GB of disk. Keep those out of version control.

### Local data and privacy

Guesses, scores and preferences stay in browser local storage or native
Qt settings. The clients do not send your guesses to a solver service.
GitHub Pages serves static files. Saved games do not sync automatically.
Exported JSON includes actual guesses and may include solutions.
The website caches the application after its first successful online load.
Use your browser's install option where available. Close existing tabs and
reopen online to pick up an updated service worker.

## Command-line setup

Use the same checkout as the desktop app, or download and extract the
[source ZIP](https://github.com/shaikhshp/wordle-lab/archive/refs/heads/main.zip).
Run these commands from the directory containing `wordle_solver.py` with
Python 3.11–3.13 and [Rust with Cargo](https://rustup.rs/) installed.
The CLI works without Qt. Installing `zstandard` enables the optional
saved policy comparison in Python reviews.

```bash
python wordle_solver.py inspect --mode normal
python wordle_solver.py suggest --mode normal --history tarse:BYYBB
python wordle_solver.py play --mode hard
```

The first solver command builds the native executable in
`solver_core/target/release/` using Cargo. Later commands reuse it until the
Rust sources change. The first suggestion also prepares a local feedback
matrix. These setup steps are separate from `python wordle_solver.py build`,
which runs the full optimization. **Skip that expensive command for normal
use.** To check the included policies without the original search databases,
install `zstandard` and run `python game_data.py`.

## Web development

Use Node.js 24 with npm and Python with `zstandard`. The exporter reads the
pinned policy files, checks their hashes and replays both modes. It generates
`web/public/dataset.json`, which is ignored by Git.

```bash
python game_data.py
npm ci --prefix web
npm --prefix web run dev
```

Open the development URL printed by Vite. For the deployable version run
`npm --prefix web run build`. Serve `web/dist` over HTTP, for example with
`python -m http.server 8080 --bind 127.0.0.1 --directory web/dist`.
Only the production build registers the offline worker.

### Architecture

| File or directory | Responsibility |
|---|---|
| `desktop.py`, `desktop_engine.py` | Qt windows, local settings, background work and Rust process control |
| `web/src/` | React, TypeScript, worker search, scoring and game review |
| `game_data.py` | Shared dataset validation, policy replay and browser export |
| `wordle_dictionary.py`, `wordle_decisions.py` | Answer pools, prior weights, replay and custom dictionary search |
| `solver_core/` | Rust dynamic programming, feedback, checkpoints and policy verification |
| `wordle_analyzer.py`, `wordle_review.py` | Python reference metrics and game reviews |
| `wordle_solver.py` | Python command line and engine launcher |
| `data/`, `outputs/` | Versioned dictionaries, dated archive, rankings, policies and summaries |
| `work/` | Local compilation and search caches, never published |

Browser calculations run in TypeScript. The included trees come from the
native Rust engine. The website never downloads the redb databases.

## Exact recursive solver

The exact solver minimizes the average number of guesses over all candidate
answers while requiring every answer to be solved within six turns. A compiled
Rust engine performs the dynamic-programming search. The Python command
provides the user interface and builds the engine automatically.

For research or a new dictionary, build both policies with the following
command. This writes the output files, so keep separate paths for experiments.

```bash
python wordle_solver.py build --mode both
```

The full search is deliberately resumable. Pressing Ctrl+C leaves completed
subproblems in `work/solver-cache`. Running the same command resumes from that
checkpoint. The default memory budget is 14 GB and can be changed with
`--memory-gb`. Normal and hard mode are built sequentially.

Use `play` to follow either policy interactively. The `play`, `suggest` and
`review` commands take the [dictionary keys](#choosing-an-answer-dictionary)
above. The default is `auto`.

```bash
python wordle_solver.py suggest --dictionary weighted --history tarse:YYYYY
python wordle_solver.py suggest --dictionary all --fallback-strategy heuristic
python wordle_solver.py play --dictionary combined --mode hard
```

For `combined`, `all` and `weighted`, the default strategy attempts a bounded
exact search at ten or fewer candidates and uses a one-turn ranking for larger
sets. Use `--fallback-timeout SECONDS` to adjust the default 10-second budget.
Use `--fallback-strategy heuristic` for a quick pick or `--fallback-strategy exact`
for an unlimited search on a small position. The Python search for these
pools has no persistent checkpoints. Avoid an unlimited full-dictionary
search. Rust build and verification commands still target the pinned lists
unless you supply custom files.

For the default Automatic mode, run either command below.

```bash
python wordle_solver.py play --mode normal
python wordle_solver.py play --mode hard
```

If feedback eliminates every legacy answer, the assistant permanently falls
back to official historical solutions and then to all accepted words. In
interactive play it asks whether to try an exact recovery for 10 seconds, 60
seconds, without a deadline, or use an immediate heuristic. Exact fallback
results are labeled separately from heuristic results.

Prepare the broader accepted-word feedback matrix ahead of time if you expect
to use exact fallback search. This one-time operation can take a while.

```bash
python wordle_solver.py prepare-fallback
```

Or request a move from an existing history. `B`, `Y`, and `G` mean gray, yellow,
and green respectively. The CLI also accepts `0/1/2` and Wordle emoji.

```bash
python wordle_solver.py suggest \
  --mode normal \
  --history 'tarse:BYYBB,brond:BYBBB'
```

Inspect a policy with `inspect`. Use `python game_data.py` to verify the
bundled files on a fresh clone. The two `verify` commands below additionally
require the matching local search database from a completed build.

```bash
python wordle_solver.py inspect --mode normal
python wordle_solver.py verify --mode normal
python wordle_solver.py verify --mode normal --audit
```

`verify` replays every candidate answer, checks all feedback transitions and hard
mode guesses, reconstructs every Bellman total, and compares policy nodes with
the exact-state database. `--audit` additionally recomputes the root search while
ignoring its cached root value.

### Exact objective and recurrence

For remaining answer set `S`, legal guess `g`, feedback partitions `S[g,p]`, and
turns remaining `r`, the engine minimizes the integer total

```text
V(S, r) = |S| + min_g sum(V(S[g,p], r-1))  for non-green p
```

Dividing that total by `|S|` gives the expected number of guesses. A branch that
cannot finish inside the turn limit is infeasible. Equal totals are resolved by
lower worst-case depth, then alphabetical guess order.

Heuristic scores decide which actions to investigate first. Pruning uses admissible lower bounds, exact memoized child values, and a
known feasible upper bound. Finished summaries report equal root lower and upper
bounds before using the status `optimal-certified`.

Each search state carries a compact answer-membership bitset, the remaining turn
count, and (in hard mode) its accumulated green positions and minimum revealed
letter counts. Disk keys contain the complete canonical state. The starter analyzer's entropy/reduction/frequency composite
score orders promising actions and helps find an early feasible policy.
It never discards an action.

Normal mode permits every accepted guess. Hard mode locks green
positions and requires at least as many copies of each letter as a previous
guess revealed in green and yellow combined. Gray letters may be reused, and a
yellow letter is not separately prohibited from its previous position.

### Generated files

The exact build writes a policy and a summary for each mode.

```text
outputs/wordle-normal.policy.zst
outputs/wordle-normal.summary.json
outputs/wordle-hard.policy.zst
outputs/wordle-hard.summary.json
```

The included policies have been exactly certified on the bundled 2,309-answer
and 14,855-guess lists.

| Mode | Optimal opener | Total guesses | Average | Worst case | Turns 1–6 |
|---|---|---:|---:|---:|---|
| Normal | `TARSE` | 7,883 | 3.414032 | 6 | 0, 65, 1,262, 944, 37, 1 |
| Hard | `SALET` | 8,097 | 3.506713 | 6 | 0, 127, 1,041, 996, 134, 11 |

Each total is both a feasible upper bound and an independently derived lower
bound. The verification command replays all answers and checks every stored
policy node against the exact-state cache.

Policy and cache headers contain SHA-256 hashes of both word lists. Updating a
word list invalidates stale matrices, caches and policies.

## Review your game

Enter your guesses in **Review** and choose **Analyze game** (desktop
**Analyze**). Your game appears alongside a solver replay of the same
solution in the selected mode. Each row shows the feedback for that guess.
If you only have a partial grid, enter word/feedback pairs. You can still
inspect your turns. The solver board waits until the solution is known.

Select a turn on either board to see its skill, luck, candidate count and
up to five legal guesses ranked by one-turn skill. A check mark identifies
the played word when it makes the list. **Avg left** and **Worst** describe
how many answers would remain on average and in the largest unsolved group.
Every ranking uses just the clues **before** the selected guess on that board.
On the last turn equally likely answers tie. Weighted adaptive ranks the most
probable first. Alphabetical order breaks ties. A forced finish shows just one word.

Expand **Remaining answers** to see all words matching the feedback **after**
the selected guess. The list closes when you change turns. For example, with
`tarse cigar`, both boards begin with 69 remaining answers after TARSE. You
solve on turn two, while the solver plays BROND and leaves 10 answers.

### Command-line reviews

Run these from the project directory. With `--played`, the last word is
assumed to be the solution. Supply `--answer` for a loss or unfinished game.
Alternatively, use your guesses and actual tiles, even without knowing the
answer. Add `--show-remaining` to reveal all matching words. The `--json`
report includes both `turns` and `solver_turns`, each with `top_guesses`,
feedback and the complete `remaining` list.

```bash
python wordle_solver.py review --played crane slate aster
python wordle_solver.py review --dictionary weighted --played tarse aster
python wordle_solver.py review --played tarse cigar --show-remaining
python wordle_solver.py review --mode hard --played salet asset
python wordle_solver.py review --played tarse brond --answer cigar
python wordle_solver.py review --history 'crane:BYYBY,slate:YBYYY'
```

These are independent scores. Each turn starts with the selected dictionary
filtered by previous clues. Each word has equal weight except in Weighted
adaptive. A green win leaves zero candidates.

- **Skill** measures one-turn progress. For each legal guess, group answers
  by feedback. Average log₂(1 + remaining candidates) over all answers.
  The logarithm rewards narrowing 10 words to 1 as well as 100 to 10.
  Zero progress scores 0 and the best legal reduction scores 100.
  The table ranks guesses by this measure, breaking ties by average remaining,
  worst remaining, candidate membership, then alphabetical order. On turn
  six or with one candidate, only the highest-probability answers score 100.
- **Luck** measures the percentage of answers that would leave more words
  than your actual feedback, plus half the percentage tied. Higher is
  luckier. If feedback forces a dictionary switch, the new count is shown
  and luck is omitted for that turn.
- Game scores average scored turns, excluding forced finishes with one
  candidate. Missing that finish still counts against skill.
- **Optimal policy** minimizes average turns across the certified dictionary
  with a six-turn guarantee. It can choose a different guess from the top
  one-turn pick. **Fallback solver** follows the same policy until the feedback
  exhausts the legacy answers, then plays one-turn picks. With no matching
  policy or without Python's optional `zstandard` package, the CLI uses
  one-turn picks throughout. These replays can end unsolved at turn six.

Reviews run offline and read existing feedback matrices when available.
Without a matrix, the native app can score many answers together using
byte-packed feedback. Cached opening rankings are used only with matching
word lists. The web export recalculates missing rankings after archive updates.

## Starter analyzer quick start

The standalone starter analyzer uses the Python standard library.

```bash
python wordle_analyzer.py rank --top 25
python wordle_analyzer.py score crane slate adieu
```

Add `--csv` to export the full ranking for a spreadsheet.

```bash
python wordle_analyzer.py rank --top 25 --csv outputs/all_rankings.csv
```

The full analysis tests every accepted guess against every plausible answer, so
it can take a little while. It automatically uses all available CPU cores. Use
`--jobs 1` for a single-process run or `--answers-only` for a quicker ranking of
only plausible answer words.

You can supply other word lists as newline-delimited text or JSON arrays.

```bash
python wordle_analyzer.py \
  --answers my_answers.txt \
  --guesses my_allowed_guesses.txt \
  rank --top 20
```

## What the score means

The overall rating is a weighted score on a 0–100 scale.

| Component | Weight | What it rewards |
|---|---:|---|
| Entropy | 35% | Many evenly distributed feedback outcomes |
| Expected candidate reduction | 35% | Few answers left on an average first turn |
| Worst-case reduction | 15% | Protection from an especially unhelpful result |
| Common-letter coverage | 8% | Distinct letters appearing across many answers |
| Position frequency | 5% | Letters commonly found in each guessed position |
| Unique letters | 2% | Broad first-turn coverage |

The first three measures come from simulating the exact feedback for every
guess/answer pair. They capture letter co-occurrence, positional information,
duplicate letters and how evenly a
guess divides the remaining answer pool.

`AVG LEFT` treats an all-green result as zero words left because the game is
already solved. `WORST` excludes that solved branch. Entropy still includes all
distinct feedback patterns in the standard way.

Wordle Lab uses its own scoring system. Hard mode, a preference for familiar
follow-ups or different answer probabilities can change the ideal opener.

## Word-list accuracy

`update_word_lists.py` downloads the current official Wordle web app and extracts
its accepted-word array and original 2,309-word answer sequence. That sequence is
the stable set used to certify the included exact policies. Future NYT
answers can fall outside that set.

The updater also incrementally archives official published answers from NYT's
dated Wordle endpoint. By default it stops at yesterday in the New York timezone
to avoid revealing the current puzzle.

```bash
python update_word_lists.py --history-only
python update_word_lists.py --history-only --include-today  # spoiler
```

Daily records are stored in `data/historical_answers.jsonl`, with a deduplicated
solver list in `data/historical_answers.txt`. Downloads are resumable and written
atomically. Exact source URLs, covered dates, counts, and checksums are saved in
`data/source.json`.

To avoid treating obscure accepted guesses as equally likely answers during
normal play, the tool keeps `answers.txt` and `allowed_guesses.txt` separate.
When the legacy list becomes inconsistent, `suggest` and `play` report the
candidate universe and whether the result is legacy-certified, fallback-exact,
or heuristic. Noninteractive recovery can be controlled with
`--fallback-strategy auto|heuristic|exact` and `--fallback-timeout SECONDS`.

Use `--history-only` for routine refreshes and restart the native app when
done. Re-run `python game_data.py` before building the website. Running the
updater without this flag also replaces the base lists from the current
game client. A change can invalidate both policies and the ranking export.
Keep a backup and regenerate all dependent files before publishing.

## Tests and deployment

```bash
python -m unittest discover -s tests -v
cargo test --locked --manifest-path solver_core/Cargo.toml
python game_data.py
npm --prefix web test
npm --prefix web run build
cd web
npx playwright install chromium
npm run e2e
```

The browser tests use phone and desktop viewports, including offline reloads.
For an existing Chromium installation set `CHROMIUM_PATH` to its executable.
Desktop tests use Qt's offscreen platform with temporary settings.

### How publishing works

[GitHub Actions](https://github.com/shaikhshp/wordle-lab/actions) runs the
[project workflow](.github/workflows/checks.yml) on pushes to `main`, pull
requests, manual runs and a daily schedule at 10:27 UTC.

| Job | What it does |
|---|---|
| `engine` | Compiles Rust, tests Rust and Python, runs Qt without a display and replays both saved policies. The executable lives on the temporary runner. |
| `web` | Validates the data, tests the browser solver, builds the site and checks phone and desktop layouts in Chromium. Eligible builds package `web/dist` for Pages. |
| `publish` | Waits for both checks to pass. Only runs on `main` outside pull requests. The previous site remains available if a check fails. |

The scheduled run also refreshes the deployed archive through yesterday in
New York and caches validated records between runs. The archive in a source
download stays at the committed snapshot. Refresh it locally with
`python update_word_lists.py --history-only`.

[Dependabot](.github/dependabot.yml) separately checks GitHub Actions,
Python, Rust and JavaScript dependencies monthly. It proposes upgrades as
pull requests for review. A skipped publish job is expected on a pull request.
For a fork, enable Pages with GitHub Actions as its source and replace the
project links.

### Troubleshooting

- **No matching answer** — check repeated letters, the order of marks and
  hard-mode rules. The solver only knows the loaded vocabulary.
- **Hash mismatch** — use dictionaries and both policies from the same
  revision. Keep custom searches in separate matrix, checkpoint and output paths.
- **Qt platform plugin error** — check your display session and Qt's Linux
  system dependencies. Use the web version on headless machines.
- **Slow first search** — compilation and local matrix preparation are
  separate from recursive search time. The time budget starts after setup.

## License and attribution

Wordle Lab is independent of The New York Times and uses its own scoring
system. AI assistance included debugging and generating parts of the interface code.

Original code and documentation are [MIT licensed](LICENSE). See
[sources and credits](NOTICE.md) for third-party data and dependencies.
