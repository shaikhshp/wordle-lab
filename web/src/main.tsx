import {
  useMemo,
  useState,
  useEffect,
  useRef,
  createContext,
  useContext,
} from "react";
import { createRoot } from "react-dom/client";
import {
  Compass,
  ChartNoAxesColumn,
  GitBranch,
  BookOpen,
  History,
  Settings,
  ArrowRight,
  Undo2,
  Check,
  ArrowLeftRight,
  Minus,
} from "lucide-react";
import {
  type Mode,
  type Dictionary,
  descriptions,
  dictionaries,
  feedbackBranches,
  type Data,
  type Move,
  type RecordGame,
  type Rank,
  state,
  weights,
  labels,
  score,
  review,
  groups,
  tiles,
  normalize,
  parseInput,
  replay,
  alternatives,
  feedback,
} from "./engine";
import { exact } from "./search";
import "./style.css";
const screens = [
  "Assistant",
  "Starters",
  "Solver",
  "Review",
  "History",
  "Settings",
];
const icons = [
  Compass,
  ChartNoAxesColumn,
  GitBranch,
  BookOpen,
  History,
  Settings,
];
const modes: Mode[] = ["normal", "hard"];
let data: Data;
const fmt = (n: number | null, d = 1) => (n == null ? "—" : n.toFixed(d));
const upper = (w: string) => w.toUpperCase();
const ctx = createContext({
  mode: "normal" as Mode,
  hidden: true,
  dictionary: "auto" as Dictionary,
});
function remember<T>(key: string, initial: T): [T, (v: T) => void] {
  const [v, set] = useState<T>(() => {
    try {
      return JSON.parse(localStorage.getItem("wl-" + key) ?? "null") ?? initial;
    } catch {
      return initial;
    }
  });
  return [
    v,
    (x: T) => {
      set(x);
      try {
        localStorage.setItem("wl-" + key, JSON.stringify(x));
      } catch {
        alert(
          "Device storage unavailable. Changes will only last this session.",
        );
      }
    },
  ];
}
function download(name: string, content: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([content], { type: "text/plain" }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
function Title({ tag, title }: { tag: string; title: string }) {
  return (
    <div className="title">
      <small>{tag}</small>
      <h1>{title}</h1>
    </div>
  );
}
function Metric({ name, value }: { name: string; value: string | number }) {
  return (
    <div className="metric">
      <b>{value}</b>
      {name}
    </div>
  );
}
function Tiles({
  word,
  pattern,
  onChange,
}: {
  word: string;
  pattern: string;
  onChange?: (v: string) => void;
}) {
  return (
    <span className="tiles">
      {[...word.padEnd(5, "·")].map((l, i) => {
        const m = pattern[i],
          Icon = m === "G" ? Check : m === "Y" ? ArrowLeftRight : Minus;
        const label =
          l +
          " " +
          (
            { G: "correct", B: "absent", Y: "misplaced" } as Record<
              string,
              string
            >
          )[m];
        const inside = (
          <>
            {upper(l)}
            <Icon size={14} aria-hidden />
          </>
        );
        return onChange ? (
          <button
            aria-label={label}
            key={i}
            className={m}
            onClick={() =>
              onChange(
                pattern.slice(0, i) +
                  "YGB"["BYG".indexOf(m)] +
                  pattern.slice(i + 1),
              )
            }
          >
            {inside}
          </button>
        ) : (
          <span aria-label={label} key={i} className={m}>
            {inside}
          </span>
        );
      })}
    </span>
  );
}
type Result = {
  error?: string;
  choices?: ReturnType<typeof alternatives>;
  proof?: ReturnType<typeof exact>;
  path?: Move[];
  report?: ReturnType<typeof review>;
};
function useCompute() {
  const worker = useRef<Worker | null>(null),
    [busy, setBusy] = useState(false),
    [result, set] = useState<Result>({});
  function cancel() {
    worker.current?.terminate();
    worker.current = null;
    setBusy(false);
  }
  useEffect(() => () => worker.current?.terminate(), []);
  function run(msg: object, preserve = false) {
    cancel();
    if (!preserve) set({});
    setBusy(true);
    const w = new Worker(new URL("./worker.ts", import.meta.url), {
      type: "module",
    });
    worker.current = w;
    w.onmessage = (e) => {
      if (w !== worker.current) return;
      set((prev) => ({ ...prev, ...e.data }));
      cancel();
    };
    w.onerror = () => {
      set({ error: "Calculation failed. Reload this page." });
      cancel();
    };
    w.postMessage({ data });
    w.postMessage(msg);
  }
  return {
    busy,
    result,
    run,
    cancel,
    clear: () => {
      cancel();
      set({});
    },
  };
}
function CandidateList({
  words,
  hidden,
  onChoose,
}: {
  words: string[];
  hidden: boolean;
  onChoose: (w: string) => void;
}) {
  // Avoid creating 14,855 buttons when the answer list is collapsed.
  const [opened, show] = useState(!hidden),
    [limit, more] = useState(150);
  return (
    <details open={opened} onToggle={(e) => show(e.currentTarget.open)}>
      <summary>Remaining words ({words.length})</summary>
      {opened && (
        <div className="pool">
          {words.slice(0, limit).map((w) => (
            <button key={w} onClick={() => onChoose(w)}>
              {upper(w)}
            </button>
          ))}
          {limit < words.length && (
            <button onClick={() => more(limit + 250)}>Show more</button>
          )}
        </div>
      )}
    </details>
  );
}
function Assistant({
  moves,
  update,
  send,
}: {
  moves: Move[];
  update: (m: Move[]) => void;
  send: (m: Move[]) => void;
}) {
  const { mode, hidden, dictionary } = useContext(ctx),
    [g, guess] = useState(""),
    [p, pattern] = useState("BBBBB"),
    [error, err] = useState(""),
    [edit, setEdit] = useState(-1);
  const [paste, setPaste] = useState(""),
    [seconds, time] = useState(10);
  const snapshot = useMemo(() => {
    try {
      return state(data, mode, moves, dictionary);
    } catch (e) {
      return (e as Error).message;
    }
  }, [moves, mode, dictionary]);
  const task = useCompute();
  useEffect(() => {
    task.clear();
    err("");
    setEdit(-1);
    if (
      typeof snapshot !== "string" &&
      !snapshot.solved &&
      moves.length < 6 &&
      !snapshot.node &&
      snapshot.candidates.length > 1
    )
      task.run({ type: "choices", dictionary, moves, mode });
  }, [snapshot]);
  function commit(next: Move[]) {
    try {
      state(data, mode, next, dictionary);
      update(next);
      guess("");
      pattern("BBBBB");
      setEdit(-1);
      err("");
    } catch (e) {
      err((e as Error).message);
    }
  }
  function add() {
    try {
      const next = moves.slice();
      next[edit < 0 ? next.length : edit] = [
        g.trim().toLowerCase(),
        normalize(p),
      ];
      commit(next);
    } catch (e) {
      err((e as Error).message);
    }
  }
  const s = typeof snapshot === "string" ? null : snapshot;
  const finished = s?.solved || moves.length === 6;
  const { proof, choices } = task.result;
  const optimal = s?.node
    ? {
        word: data.guesses[s.node.best_guess],
        total: s.node.total_guesses,
        worst: s.node.worst_depth,
      }
    : s?.candidates.length === 1
      ? { word: s.candidates[0], total: s.totalMass, worst: 1 }
      : proof && typeof proof === "object"
        ? proof
        : null;
  const next = optimal?.word || choices?.[0]?.g;
  return (
    <>
      <Title
        tag="Live assistant"
        title={
          finished
            ? s?.solved
              ? "Puzzle solved"
              : "Six turns played"
            : "Plan your next guess"
        }
      />
      <div className="split">
        <div className="panel">
          <div className="spread">
            <h2>Your clues</h2>
            <span>{moves.length} / 6</span>
          </div>
          {moves.map(([w, t], i) => (
            <div key={i} className="spread clue">
              <Tiles word={w} pattern={t} />
              <button
                onClick={() => {
                  guess(w);
                  pattern(t);
                  setEdit(i);
                }}
              >
                Edit {i + 1}
              </button>
            </div>
          ))}
          {(!finished || edit >= 0) && (
            <>
              <div className="row">
                <label>
                  Guess
                  <input
                    value={upper(g)}
                    placeholder="TARSE"
                    maxLength={5}
                    onChange={(e) => guess(e.target.value.toLowerCase())}
                  />
                </label>
                <label>
                  Feedback
                  <input
                    value={p}
                    onChange={(e) => {
                      try {
                        pattern(normalize(e.target.value));
                      } catch {
                        pattern(e.target.value.toUpperCase());
                      }
                    }}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") add();
                    }}
                  />
                </label>
              </div>
              <Tiles
                word={g}
                pattern={/^[BYG]{5}$/.test(p) ? p : "BBBBB"}
                onChange={pattern}
              />
              <p>Tap to cycle · − absent · ↔ misplaced · ✓ correct</p>
              <button className="primary" onClick={add}>
                {edit < 0 ? "Add clue" : "Save turn " + (edit + 1)}{" "}
                <ArrowRight size={16} />
              </button>
              {edit >= 0 && (
                <button
                  onClick={() => {
                    setEdit(-1);
                    guess("");
                    pattern("BBBBB");
                  }}
                >
                  Cancel edit
                </button>
              )}
            </>
          )}
          {moves.length > 0 && (
            <div className="row">
              <button onClick={() => commit(moves.slice(0, -1))}>
                <Undo2 size={15} />
                Undo
              </button>
              <button onClick={() => commit([])}>Reset</button>
              <button onClick={() => send(moves)}>Review game</button>
            </div>
          )}
          <details>
            <summary>Import previous turns</summary>
            <label>
              Words and tiles
              <input
                placeholder="tarse:BYYBB,brond:BYBBB"
                value={paste}
                onChange={(e) => setPaste(e.target.value)}
              />
            </label>
            <button
              onClick={() => {
                try {
                  if (!paste.includes(":"))
                    throw Error("Include the feedback marks for each word.");
                  commit(parseInput(paste, "").moves);
                } catch (e) {
                  err((e as Error).message);
                }
              }}
            >
              Replace clues
            </button>
          </details>
          {(error || !s) && <p role="alert">{error || String(snapshot)}</p>}
        </div>
        {s && (
          <div className="stack" aria-live="polite">
            <div className="panel highlight">
              <small>
                {finished
                  ? "Result"
                  : s.node
                    ? "Saved optimal policy"
                    : optimal
                      ? "Exact for these candidates"
                      : "One-turn recommendation"}
              </small>
              <div className="bigword">
                {finished
                  ? s.solved
                    ? "Solved"
                    : "Limit"
                  : next
                    ? upper(next)
                    : "…"}
              </div>
              <div className="row">
                <Metric
                  name={s.tier + " candidates"}
                  value={s.solved ? 0 : s.candidates.length}
                />
                {!finished && optimal && (
                  <>
                    <Metric
                      name="Expected turns"
                      value={fmt(optimal.total / s.totalMass, 2)}
                    />
                    <Metric name="Worst case" value={optimal.worst} />
                  </>
                )}
              </div>
              {dictionary === "auto" && s.tier !== "legacy" && (
                <p>No legacy match. Using the {s.tier} set only.</p>
              )}
              {!finished && next && (
                <button
                  className="primary"
                  onClick={() => {
                    setEdit(-1);
                    guess(next);
                    pattern("BBBBB");
                  }}
                >
                  Use {upper(next)}
                </button>
              )}
              {!finished && !s.node && s.candidates.length > 1 && (
                <>
                  <p>
                    {proof === null
                      ? "No guaranteed finish in the turns left."
                      : proof === "timeout"
                        ? "Time expired. Showing a heuristic."
                        : "One-turn picks favor smaller remaining groups. Only proven moves have a guarantee."}
                  </p>
                  {!optimal && (
                    <div className="row">
                      <select
                        aria-label="Time budget"
                        value={seconds}
                        onChange={(e) => time(+e.target.value)}
                      >
                        {[1, 10, 60].map((x) => (
                          <option key={x} value={x}>
                            {x} seconds
                          </option>
                        ))}
                      </select>
                      <button
                        disabled={task.busy}
                        onClick={() =>
                          task.run(
                            { type: "exact", dictionary, moves, mode, seconds },
                            true,
                          )
                        }
                      >
                        Try exact search
                      </button>
                    </div>
                  )}
                </>
              )}
              {task.busy && (
                <button onClick={task.cancel}>Calculating · Stop</button>
              )}
              {task.result.error && <p role="alert">{task.result.error}</p>}
            </div>
            {!finished && (
              <div className="panel">
                <CandidateList
                  key={dictionary + mode + JSON.stringify(moves)}
                  words={s.candidates}
                  hidden={hidden}
                  onChoose={guess}
                />
                <details
                  onToggle={(e) => {
                    if (e.currentTarget.open && !choices && !task.busy)
                      task.run(
                        { type: "choices", dictionary, mode, moves },
                        true,
                      );
                  }}
                >
                  <summary>Compare one-turn alternatives</summary>
                  {choices?.map((x) => (
                    <div className="spread" key={x.g}>
                      <button onClick={() => guess(x.g)}>{upper(x.g)}</button>
                      {fmt(x.mean, 2)} avg left · {x.worst} worst
                    </div>
                  ))}
                </details>
                <details>
                  <summary>How to read this</summary>
                  <p>
                    Saved decisions minimize average turns with a six-turn limit
                    over 2,309 legacy answers. A one-turn pick minimizes average
                    log₂(1 + words left) and may be a probe. Hard mode keeps
                    greens fixed and reuses all revealed copies.
                  </p>
                </details>
              </div>
            )}
          </div>
        )}
      </div>
    </>
  );
}
function Distribution({
  word,
  pool,
  choose,
}: {
  word: string;
  pool: string[];
  choose?: (t: string) => void;
}) {
  const list = groups(word, pool);
  return (
    <details>
      <summary>{list.length} feedback patterns</summary>
      <div className="pool">
        {list.map(([k, a]) => (
          <div className="spread" key={k}>
            {choose ? (
              <button onClick={() => choose(tiles(k))}>{tiles(k)}</button>
            ) : (
              <code>{tiles(k)}</code>
            )}
            <span>
              {a.length} · {fmt((100 * a.length) / pool.length)}%
            </span>
          </div>
        ))}
      </div>
    </details>
  );
}
function Starters() {
  const [query, find] = useState(""),
    [incl, include] = useState(""),
    [excl, exclude] = useState(""),
    [only, toggle] = useState(false),
    [unique, toggleUnique] = useState(false),
    [w, set] = remember("weights", weights),
    [sort, order] = useState(1),
    [selected, pick] = useState(["soare"]),
    [limit, more] = useState(50);
  const answers = useMemo(() => new Set(data.answers), []);
  const ranked = useMemo(
    () =>
      data.ranks
        .map((r) => {
          const a: Rank = [...r];
          a[1] = score(a, w, data.answers.length);
          return a;
        })
        .sort(
          (a, b) =>
            ([3, 4].includes(sort) ? 1 : -1) *
              (Number(a[sort]) - Number(b[sort])) ||
            b[2] - a[2] ||
            a[3] - b[3] ||
            a[0].localeCompare(b[0]),
        ),
    [w, sort],
  );
  const filtered = ranked.filter(
    ([g, , , , , , , u]) =>
      g.includes(query) &&
      (!only || answers.has(g)) &&
      (!unique || u === 5) &&
      [...incl].every((c) => g.includes(c)) &&
      [...excl].every((c) => !g.includes(c)),
  );
  return (
    <>
      <Title
        tag="14,855 guesses · 2,309 legacy answers"
        title="Explore starters"
      />
      <div className="panel">
        <div className="row">
          {(
            [
              [query, find, "Find word"],
              [incl, include, "Must contain"],
              [excl, exclude, "Exclude"],
            ] as const
          ).map(([v, f, l]) => (
            <label key={l}>
              {l}
              <input
                value={v}
                onChange={(e) => f(e.target.value.toLowerCase())}
              />
            </label>
          ))}
          <label>
            Sort by
            <select value={sort} onChange={(e) => order(+e.target.value)}>
              {[
                "Score",
                "Entropy",
                "Mean left",
                "Worst left",
                "Coverage",
                "Position",
                "Unique",
                "Patterns",
              ].map((k, i) => (
                <option key={k} value={i + 1}>
                  {k}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="row">
          <label>
            <input
              type="checkbox"
              checked={only}
              onChange={() => toggle(!only)}
            />{" "}
            Legacy answers only
          </label>
          <label>
            <input
              type="checkbox"
              checked={unique}
              onChange={() => toggleUnique(!unique)}
            />{" "}
            No repeats
          </label>
          <button
            onClick={() =>
              download(
                "starters.csv",
                [
                  "word,score,entropy,mean,worst,coverage,position,unique,patterns",
                  ...filtered.map((r) => r.join(",")),
                ].join("\n"),
              )
            }
          >
            Export CSV
          </button>
        </div>
        <details>
          <summary>Adjust score weights</summary>
          {labels.map((l, i) => (
            <label key={l}>
              {l} · {w[i]}
              <input
                type="range"
                min={0}
                max={100}
                value={w[i]}
                onChange={(e) => {
                  const copy = w.slice();
                  copy[i] = +e.target.value;
                  if (copy.some(Boolean)) set(copy);
                }}
              />
            </label>
          ))}
          <button onClick={() => set(weights)}>Reset weights</button>
        </details>
      </div>
      <div className="split ranks">
        <div className="panel">
          <small>{filtered.length.toLocaleString()} matches</small>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Word</th>
                  <th>Score</th>
                  <th>Bits</th>
                  <th>Avg left</th>
                  <th>Worst</th>
                </tr>
              </thead>
              <tbody>
                {filtered.slice(0, limit).map(([g, s, b, m, x]) => (
                  <tr key={g}>
                    <td>
                      <button
                        aria-pressed={selected.includes(g)}
                        disabled={
                          !selected.includes(g) && selected.length === 5
                        }
                        onClick={() =>
                          pick(
                            selected.includes(g)
                              ? selected.filter((v) => v !== g)
                              : [g, ...selected],
                          )
                        }
                      >
                        {upper(g)}
                      </button>
                    </td>
                    <td>{fmt(s, 2)}</td>
                    <td>{fmt(b, 3)}</td>
                    <td>{fmt(m, 2)}</td>
                    <td>{x}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {limit < filtered.length && (
            <button onClick={() => more(limit + 50)}>Show more</button>
          )}
        </div>
        <div className="stack">
          <div className="spread">
            <h2>Compare · {selected.length}/5</h2>
            <button onClick={() => pick([])}>Clear</button>
          </div>
          {!selected.length && <p>Select a word from the rankings.</p>}
          {selected.map((g) => {
            const i = ranked.findIndex((r) => r[0] === g),
              r = ranked[i];
            return (
              <div key={g} className="panel">
                <div className="spread">
                  <h2>{upper(g)}</h2>
                  <button
                    aria-label={"Remove " + g}
                    onClick={() => pick(selected.filter((x) => x !== g))}
                  >
                    ×
                  </button>
                </div>
                <small>
                  #{i + 1} · {answers.has(g) ? "Possible answer" : "Probe"} ·{" "}
                  {fmt(r[1], 2)} / 100
                </small>
                <p>
                  {fmt(r[2], 3)} bits · {fmt(r[3], 2)} average left · {r[4]}{" "}
                  worst
                </p>
                <p>
                  Coverage {fmt(r[5])}% · Position {fmt(r[6])}% · {r[7]} unique
                </p>
                <details>
                  <summary>Letter frequency</summary>
                  {[...g].map((c, j) => (
                    <p key={j}>
                      {upper(c)}　
                      {fmt(
                        (data.answers.filter((a) => a.includes(c)).length *
                          100) /
                          data.answers.length,
                      )}
                      % anywhere ·{" "}
                      {fmt(
                        (data.answers.filter((a) => a[j] === c).length * 100) /
                          data.answers.length,
                      )}
                      % in position {j + 1}
                    </p>
                  ))}
                </details>
                <Distribution word={g} pool={data.answers} />
              </div>
            );
          })}
        </div>
      </div>
    </>
  );
}

function Solver({ send }: { send: (m: Move[]) => void }) {
  const { mode, dictionary } = useContext(ctx);
  const [target, select] = useState("cigar"),
    [date, selectDate] = useState("");
  return (
    <SolverView
      key={mode + dictionary}
      send={send}
      target={target}
      date={date}
      onTarget={(word, day = "") => {
        select(word);
        selectDate(day);
      }}
    />
  );
}

function SolverView({
  send,
  target,
  date,
  onTarget,
}: {
  send: (m: Move[]) => void;
  target: string;
  date: string;
  onTarget: (w: string, day?: string) => void;
}) {
  const { mode, dictionary } = useContext(ctx);
  const [moves, set] = useState<Move[]>([]);
  const [pattern, mark] = useState("BBBBB");
  const [error, showError] = useState("");
  const route = useCompute(),
    branch = useCompute();
  const s = useMemo(
    () => state(data, mode, moves, dictionary),
    [mode, dictionary, moves],
  );
  const node = s.node,
    summary = data.policies[mode].summary;
  const size = useMemo(
    () => state(data, mode, [], dictionary).candidates.length,
    [mode, dictionary],
  );
  const saved = dictionary === "auto" || dictionary === "legacy";
  const certified = saved && data.answers.includes(target);
  const finished = s.solved || moves.length === 6;
  const path = certified
    ? replay(data, mode, target)
    : (route.result.path ?? []);
  useEffect(() => {
    route.clear();
    if (!certified && target.length === 5)
      route.run({ type: "simulate", mode, dictionary, answer: target });
  }, [target]);
  const direct = finished
    ? ""
    : node
      ? data.guesses[node.best_guess]
      : s.candidates.length === 1
        ? s.candidates[0]
        : !moves.length
          ? data.openings[dictionary]?.[0]
          : "";
  useEffect(() => {
    branch.clear();
    if (!direct && !finished)
      branch.run({ type: "choices", moves, mode, dictionary });
  }, [s]);
  const guess = direct || (!finished && branch.result.choices?.[0]?.g) || "";
  const branches = useMemo(
    () => (guess ? feedbackBranches(data, s, guess) : []),
    [guess, s],
  );
  const match = branches.find((b) => b.t === pattern);
  function navigate(next: Move[]) {
    try {
      state(data, mode, next, dictionary);
      branch.clear();
      set(next);
      mark("BBBBB");
      showError("");
    } catch (e) {
      showError((e as Error).message);
    }
  }
  function apply(t: string) {
    navigate([...moves, [guess, t]]);
  }
  const last = Object.keys(data.dates).at(-1);
  return (
    <>
      <Title
        tag={dictionaries[dictionary] + " · " + mode + " mode"}
        title="Explore the decision tree"
      />
      <div className="split solver-layout">
        <div className="stack">
          <div className="panel">
            {saved ? (
              <>
                <small>Optimal policy · 2,309 legacy answers</small>
                <div className="row">
                  <Metric name="Opener" value={upper(summary.optimal_opener)} />
                  <Metric
                    name="Mean guesses"
                    value={fmt(summary.expected_guesses, 4)}
                  />
                  <Metric
                    name="Worst case"
                    value={summary.worst_case_guesses}
                  />
                </div>
                <Bars counts={Object.values(summary.turn_histogram)} />
              </>
            ) : (
              <>
                <small>One-turn strategy</small>
                <div className="row">
                  <Metric
                    name="Opener"
                    value={upper(data.openings[dictionary]?.[0] ?? "…")}
                  />
                  <Metric
                    name="Starting answers"
                    value={size.toLocaleString()}
                  />
                </div>
                <p>
                  Each guess ranks legal moves using the current pool. A
                  six-turn finish is not guaranteed.
                </p>
              </>
            )}
          </div>
          <div className="panel">
            <h2>Replay a solution</h2>
            <div className="row">
              <label>
                Target word
                <input
                  maxLength={5}
                  value={upper(target)}
                  onChange={(e) => onTarget(e.target.value.toLowerCase())}
                />
              </label>
              <label>
                Past puzzle
                <input
                  type="date"
                  value={date}
                  min={Object.keys(data.dates)[0]}
                  max={last}
                  onChange={(e) =>
                    onTarget(data.dates[e.target.value] || "", e.target.value)
                  }
                />
              </label>
            </div>
            {route.busy && (
              <button onClick={route.cancel}>Replaying · Stop</button>
            )}
            {route.result.error && <p role="alert">{route.result.error}</p>}
            {target.length < 5 && (
              <p>Enter a five-letter solution or choose a date.</p>
            )}
            {path.length > 0 && (
              <p>
                {certified
                  ? "Optimal policy"
                  : saved
                    ? "Fallback solver"
                    : "One-turn solver"}{" "}
                · {path.at(-1)?.[1] === "GGGGG" ? "Solved" : "Unsolved"} in{" "}
                {path.length}/6
              </p>
            )}
            {path.map(([w, t], i) => (
              <div className="spread clue" key={i}>
                <Tiles word={w} pattern={t} />
                <button
                  onClick={() => {
                    navigate(path.slice(0, i));
                    if (window.matchMedia("(max-width:760px)").matches)
                      document.querySelector(".tree")?.scrollIntoView();
                  }}
                >
                  Turn {i + 1}
                </button>
              </div>
            ))}
            {certified && (
              <p>
                Other mode ·{" "}
                {replay(data, mode === "normal" ? "hard" : "normal", target)
                  .map(([g]) => upper(g))
                  .join(" → ")}
              </p>
            )}
          </div>
        </div>
        <section className="panel tree" aria-label="Decision tree">
          <div className="spread">
            <h2>
              {s.solved
                ? "Solved"
                : finished
                  ? "Turn limit reached"
                  : "Turn " + (moves.length + 1)}
            </h2>
            <div className="row">
              <button
                disabled={!moves.length}
                onClick={() => navigate(moves.slice(0, -1))}
              >
                Back
              </button>
              <button onClick={() => navigate([])}>Root</button>
            </div>
          </div>
          {moves.map(([w, t], i) => (
            <div className="clue" key={i}>
              <Tiles word={w} pattern={t} />
            </div>
          ))}
          <p aria-live="polite">
            {s.solved ? (
              upper(moves.at(-1)![0]) + " · " + moves.length + "/6"
            ) : (
              <>
                {s.candidates.length.toLocaleString()} {s.tier}{" "}
                {s.candidates.length === 1 ? "candidate" : "candidates"}
                {!finished &&
                  (node
                    ? " · Saved policy · " +
                      fmt(node.total_guesses / s.candidates.length, 2) +
                      " expected · " +
                      node.worst_depth +
                      " worst"
                    : s.candidates.length === 1
                      ? " · Forced finish"
                      : " · One-turn pick")}
              </>
            )}
          </p>
          {branch.busy && <p>Ranking legal guesses…</p>}
          {branch.result.error && <p role="alert">{branch.result.error}</p>}
          {guess && (
            <>
              <small>Feedback for {upper(guess)}</small>
              <Tiles
                word={guess}
                pattern={pattern}
                onChange={(p) => {
                  mark(p);
                  showError("");
                }}
              />
              <p>Tap a letter to cycle · − absent · ↔ misplaced · ✓ correct</p>
              <div className="row">
                <button className="primary" onClick={() => apply(pattern)}>
                  Apply feedback <ArrowRight size={16} />
                </button>
                <span aria-live="polite">
                  {pattern} · {match?.label ?? "No match"}
                </span>
              </div>
              {error && <p role="alert">{error}</p>}
            </>
          )}
          <button onClick={() => send(moves)}>Continue in Assistant</button>
          {!s.solved && (
            <details key={"answers" + moves.length}>
              <summary>Inspect candidates ({s.candidates.length})</summary>
              <p className="pool">{upper(s.candidates.join(" · "))}</p>
            </details>
          )}
          {guess && (
            <details key={"branches" + moves.length}>
              <summary>All feedback branches ({branches.length})</summary>
              <div className="pool">
                {branches.map((b) => (
                  <div key={b.t} className="spread">
                    <button onClick={() => apply(b.t)}>{b.t}</button>
                    {b.label}
                  </div>
                ))}
              </div>
            </details>
          )}
        </section>
      </div>
    </>
  );
}
function Bars({ counts }: { counts: number[] }) {
  return (
    <div className="bars">
      {counts.map((n, i) => (
        <div key={i}>
          <b>{i + 1}</b>
          <span>
            <i style={{ width: (100 * n) / Math.max(...counts, 1) + "%" }} />
          </span>
          {n}
        </div>
      ))}
    </div>
  );
}
type Report = ReturnType<typeof review>;
type BoardSide = "rows" | "solver";

function ReviewBoards({ report }: { report: Report }) {
  const [[side, index], select] = useState<[BoardSide, number]>(["rows", 0]);
  const r = report[side][index];
  const played = side === "rows";
  const oneTurn = report.record.dictionary !== "auto" && !report.certified;
  const solverTitle = report.certified
    ? "Optimal policy"
    : oneTurn
      ? "One-turn solver"
      : "Fallback solver";
  function board(which: BoardSide, title: string) {
    const turns = report[which];
    return (
      <section aria-label={title} className="review-board">
        <h2>{title}</h2>
        {turns.length ? (
          <>
            <p>
              {turns.length}/6 ·{" "}
              {turns.at(-1)?.t === "GGGGG"
                ? "Solved"
                : turns.length === 6
                  ? "Unsolved"
                  : "In progress"}
            </p>
            {turns.map((turn, i) => (
              <button
                type="button"
                key={i}
                aria-pressed={side === which && index === i}
                aria-label={
                  title +
                  " turn " +
                  (i + 1) +
                  ", " +
                  upper(turn.g) +
                  ", " +
                  turn.t
                }
                onClick={() => select([which, i])}
              >
                <span className="turn-number">{i + 1}</span>
                <Tiles word={turn.g} pattern={turn.t} />
              </button>
            ))}
          </>
        ) : (
          <p>Enter a solution to replay the solver’s guesses.</p>
        )}
      </section>
    );
  }
  return (
    <div className="review-layout">
      <section className="panel">
        <small>Select a turn on either board</small>
        <div className="review-boards">
          {board("rows", "Your game")}
          {board("solver", report.solver.length ? solverTitle : "Solver")}
        </div>
        {report.solver.length > 0 && (
          <p className="review-caption">
            {report.certified
              ? "The saved policy minimizes average turns. A one-turn skill score rewards narrowing the pool immediately."
              : oneTurn
                ? "The solver ranks legal guesses for the selected dictionary on every turn. There is no six-turn guarantee."
                : "This answer is outside the certified set. The solver follows its saved policy until the clues require a switch, then uses one-turn picks."}
          </p>
        )}
      </section>
      <section
        className="panel review-turn"
        key={side + index}
        aria-label="Selected turn"
      >
        <small>
          {played ? "Your game" : solverTitle} · Turn {index + 1} · {r.tier}
        </small>
        <div className="spread">
          <h2>{upper(r.g)}</h2>
          <span>
            {r.n.toLocaleString()} → {r.remaining.toLocaleString()} candidates
          </span>
        </div>
        <div className="row">
          <Metric name="Skill" value={fmt(r.skill)} />
          <Metric name="Luck" value={fmt(r.luck)} />
          <Metric name="Avg left" value={fmt(r.actual.mean, 2)} />
          <Metric name="Worst" value={r.actual.worst} />
        </div>
        <p>
          {r.changed
            ? "Switched dictionaries. These clues match the " +
              r.afterTier +
              " pool."
            : r.n === 1
              ? r.actual.win
                ? "Only one possible answer remained."
                : "There was one possible answer to play."
              : index === 5
                ? report.record.dictionary === "weighted"
                  ? "Final-turn skill compares the chance of winning."
                  : "On turn six all remaining answers have equal odds of winning."
                : r.skill === 100
                  ? "This guess earned the best one-turn score."
                  : r.actual.worst === r.n
                    ? "This guess gave no new information."
                    : upper(r.best.g) +
                      " would leave " +
                      fmt(r.best.mean, 2) +
                      " candidates on average."}
        </p>
        <h3>Top one-turn guesses</h3>
        <table aria-label="Top one-turn guesses">
          <thead>
            <tr>
              <th>#</th>
              <th>Guess</th>
              <th>Skill</th>
              <th>Avg left</th>
              <th>Worst</th>
            </tr>
          </thead>
          <tbody>
            {r.choices.map((x, i) => (
              <tr key={x.g} className={x.g === r.g ? "played" : ""}>
                <td>{i + 1}</td>
                <td>
                  {upper(x.g)}
                  {x.g === r.g && <span aria-label="Played"> ✓</span>}
                </td>
                <td>{fmt(x.skill)}</td>
                <td>{fmt(x.mean, 2)}</td>
                <td>{x.worst}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {r.answers.length ? (
          <details className="review-answers">
            <summary>Remaining answers ({r.remaining})</summary>
            <p>
              Matching {r.afterTier} answers after {upper(r.g)}
            </p>
            <div className="pool" tabIndex={0}>
              {upper(r.answers.join("  "))}
            </div>
          </details>
        ) : (
          <p>Solved · No answers left to guess.</p>
        )}
      </section>
    </div>
  );
}

function Review({
  init,
  save,
}: {
  init: Partial<RecordGame>;
  save: (g: RecordGame) => void;
}) {
  const [text, set] = useState(init.text || ""),
    [answer, solution] = useState(init.answer || ""),
    { mode, dictionary } = useContext(ctx);
  const { run, result, busy, cancel, clear } = useCompute(),
    report = result.report;
  const [saved, mark] = useState(false);
  useEffect(() => {
    clear();
    mark(false);
    if (init.text && init.text === text && init.mode === mode)
      run({ type: "review", text, answer, mode, dictionary });
  }, [mode, init, dictionary]);
  return (
    <>
      <Title tag="Game analysis" title="Skill and luck" />
      <div className="panel">
        <div className="row">
          <label className="long">
            Guesses in order or WORD:TILES
            <input
              value={text}
              placeholder="crane slate aster"
              onChange={(e) => {
                set(e.target.value);
                clear();
                mark(false);
              }}
            />
          </label>
          <label>
            Solution (optional)
            <input
              value={answer}
              maxLength={5}
              onChange={(e) => {
                solution(e.target.value);
                clear();
                mark(false);
              }}
            />
          </label>
        </div>
        <p>
          Plain words assume a win on the last guess. For a loss, enter the
          answer. For partial games, enter clues like TARSE:BYYBB.
        </p>
        {busy ? (
          <button onClick={cancel}>Calculating · Stop</button>
        ) : (
          <button
            className="primary"
            onClick={() =>
              run({ type: "review", text, answer, mode, dictionary })
            }
          >
            Analyze game
          </button>
        )}
        {result.error && <p role="alert">{result.error}</p>}
      </div>
      {report && (
        <>
          <div className="panel highlight">
            <div className="spread">
              <Metric
                name={report.record.outcome}
                value={report.rows.length + "/6"}
              />
              <Metric name="One-turn skill" value={fmt(report.record.skill)} />
              <Metric
                name="Luck · 50 neutral"
                value={fmt(report.record.luck)}
              />
              <button
                disabled={saved}
                onClick={() => {
                  save(report.record);
                  mark(true);
                }}
              >
                {saved ? "Saved" : "Save game"}
              </button>
            </div>
            <details>
              <summary>How scores work</summary>
              <p>
                Skill compares expected log₂(1 + words left) with the best legal
                move. Luck measures how often the same guess would leave more
                candidates, splitting ties. Forced finishes are excluded from
                averages unless a forced win was missed. A dictionary switch
                leaves luck unscored. Guesses are ranked with the clues
                available before the selected turn. Avg left and Worst count
                unsolved candidates across all possible results. Weighted
                adaptive uses the current odds for each answer. On the last turn
                skill measures the chance of winning relative to the best guess.
              </p>
            </details>
          </div>
          <ReviewBoards report={report} />
        </>
      )}
    </>
  );
}
function Saved({
  games,
  update,
  open,
}: {
  games: RecordGame[];
  update: (g: RecordGame[]) => void;
  open: (g: RecordGame) => void;
}) {
  const done = games.filter((g) => g.outcome !== "unfinished"),
    wins = done.filter((g) => g.outcome === "solved");
  function avg(key: "skill" | "luck" | "count", items = done) {
    const rows = items.filter((g) => g[key] != null);
    return rows.length
      ? fmt(rows.reduce((s, r) => s + r[key]!, 0) / rows.length)
      : "—";
  }
  return (
    <>
      <Title tag="Saved on this device" title="Your history" />
      <div className="split">
        <div className="panel">
          <div className="row">
            <Metric name="Completed" value={done.length} />
            <Metric
              name="Win rate"
              value={
                done.length ? fmt((wins.length * 100) / done.length) + "%" : "—"
              }
            />
            <Metric name="Guesses per win" value={avg("count", wins)} />
          </div>
          <Bars
            counts={[1, 2, 3, 4, 5, 6].map(
              (n) => wins.filter((g) => g.count === n).length,
            )}
          />
          <p>
            Skill {avg("skill")} · Luck {avg("luck")}
          </p>
          {modes.map((m) => (
            <p key={m}>
              {upper(m)} · {wins.filter((g) => g.mode === m).length} wins /{" "}
              {done.filter((g) => g.mode === m).length} games
            </p>
          ))}
          <details>
            <summary>Starter performance</summary>
            {[...new Set(done.map((g) => g.text.slice(0, 5)))].map((w) => (
              <p key={w}>
                {upper(w)} ·{" "}
                {avg(
                  "count",
                  wins.filter((g) => g.text.startsWith(w)),
                )}{" "}
                guesses per win
              </p>
            ))}
          </details>
        </div>
        <div className="panel">
          <h2>Game log</h2>
          {!games.length && <p>Save a review to start tracking results.</p>}
          <div className="pool">
            {games.map((g, i) => (
              <div className="line" key={i}>
                <button onClick={() => open(g)}>
                  {g.date} · {g.mode} · {dictionaries[g.dictionary ?? "auto"]} ·{" "}
                  {g.outcome} {g.count}/6
                </button>
                <p>
                  Skill {fmt(g.skill)} · Luck {fmt(g.luck)}　
                  <button
                    onClick={() => {
                      if (confirm("Delete this saved game?"))
                        update(games.filter((x) => x !== g));
                    }}
                  >
                    Delete
                  </button>
                </p>
              </div>
            ))}
          </div>
          <button
            onClick={() => download("wordle-lab.json", JSON.stringify(games))}
          >
            Export JSON
          </button>
          <label>
            Import saved games
            <input
              type="file"
              accept=".json"
              onChange={async (e) => {
                const file = e.target.files?.[0];
                if (!file) return;
                try {
                  const rows = JSON.parse(await file.text());
                  if (!Array.isArray(rows) || !rows.every(validGame))
                    throw Error();
                  update([
                    ...games,
                    ...rows.filter(
                      (g) =>
                        !games.some(
                          (x) =>
                            x.text === g.text &&
                            x.mode === g.mode &&
                            (x.dictionary ?? "auto") ===
                              (g.dictionary ?? "auto") &&
                            x.date === g.date,
                        ),
                    ),
                  ]);
                } catch {
                  alert("Invalid game archive.");
                }
              }}
            />
          </label>
        </div>
      </div>
    </>
  );
}
function validGame(g: RecordGame) {
  return (
    g &&
    modes.includes(g.mode) &&
    (g.dictionary === undefined ||
      (typeof g.dictionary === "string" &&
        Object.hasOwn(dictionaries, g.dictionary))) &&
    typeof g.text === "string" &&
    typeof g.answer === "string" &&
    /^\d{4}-\d\d-\d\d$/.test(g.date) &&
    [g.skill, g.luck].every((x) => x === null || Number.isFinite(x)) &&
    Number.isInteger(g.count) &&
    ["solved", "lost", "unfinished"].includes(g.outcome)
  );
}
function App() {
  const [page, go] = useState(0),
    [mode, change] = remember<Mode>("mode", "normal"),
    [stored, choose] = remember<Dictionary>("dictionary", "auto"),
    [hidden, hide] = remember("hidden", true),
    [contrast, access] = remember("contrast", false),
    [light, theme] = remember("light", false);
  const [games, update] = remember<RecordGame[]>("games", []),
    [moves, set] = remember<Move[]>("moves", []),
    [init, start] = useState<Partial<RecordGame>>({});
  const dictionary = Object.hasOwn(dictionaries, stored) ? stored : "auto";
  function navigate(i: number) {
    go(i);
    window.scrollTo(0, 0);
  }
  function open(g: Partial<RecordGame>) {
    start(g);
    if (g.mode) change(g.mode);
    choose(g.dictionary ?? "auto");
    navigate(3);
  }
  return (
    <ctx.Provider value={{ mode, hidden, dictionary }}>
      <div
        className={
          "app" + (light ? " light" : "") + (contrast ? " contrast" : "")
        }
      >
        <header>
          <div className="wrap">
            <div className="brand">
              <img src="./recap.svg" alt="" />
              Wordle Lab
            </div>
            <nav>
              {screens.map((name, i) => {
                const Icon = icons[i];
                return (
                  <button
                    key={name}
                    aria-pressed={page === i}
                    onClick={() => navigate(i)}
                  >
                    <Icon size={17} />
                    {name}
                  </button>
                );
              })}
            </nav>
            <div className="selectors">
              {[0, 2, 3].includes(page) && (
                <select
                  aria-label="Dictionary"
                  title={descriptions[dictionary]}
                  value={dictionary}
                  onChange={(e) => choose(e.target.value as Dictionary)}
                >
                  {Object.entries(dictionaries).map(([id, name]) => (
                    <option key={id} value={id}>
                      {name}
                    </option>
                  ))}
                </select>
              )}
              <select
                aria-label="Game mode"
                value={mode}
                onChange={(e) => change(e.target.value as Mode)}
              >
                <option value="normal">Normal</option>
                <option value="hard">Hard</option>
              </select>
            </div>
          </div>
        </header>
        <main className="wrap">
          {[0, 2, 3].includes(page) && (
            <p className="dictionary-note">{descriptions[dictionary]}</p>
          )}
          {page === 0 ? (
            <Assistant
              moves={moves}
              update={set}
              send={(m) =>
                open({
                  text: m.map((x) => x.join(":")).join(","),
                  mode,
                  dictionary,
                })
              }
            />
          ) : page === 1 ? (
            <Starters />
          ) : page === 2 ? (
            <Solver
              send={(m) => {
                if (
                  !moves.length ||
                  confirm("Replace current assistant clues?")
                ) {
                  set(m);
                  navigate(0);
                }
              }}
            />
          ) : page === 3 ? (
            <Review
              init={init}
              save={(g) =>
                update([
                  g,
                  ...games.filter(
                    (x) =>
                      x.date !== g.date ||
                      x.mode !== g.mode ||
                      (x.dictionary ?? "auto") !== (g.dictionary ?? "auto") ||
                      x.text !== g.text,
                  ),
                ])
              }
            />
          ) : page === 4 ? (
            <Saved games={games} update={update} open={open} />
          ) : (
            <>
              <Title tag="Preferences" title="Settings" />
              <div className="split">
                <div className="panel">
                  <h2>Appearance</h2>
                  <label>
                    <input
                      type="checkbox"
                      checked={light}
                      onChange={() => theme(!light)}
                    />{" "}
                    Light theme
                  </label>
                  <label>
                    <input
                      type="checkbox"
                      checked={contrast}
                      onChange={() => access(!contrast)}
                    />{" "}
                    Blue and orange feedback
                  </label>
                  <label>
                    <input
                      type="checkbox"
                      checked={hidden}
                      onChange={() => hide(!hidden)}
                    />{" "}
                    Collapse candidate words by default
                  </label>
                  <p>
                    Mode, preferences and game history stay in this browser. The
                    assistant remembers your last clues.
                  </p>
                </div>
                <div className="panel">
                  <h2>Dictionary</h2>
                  <p>
                    {data.answers.length} legacy answers · {data.guesses.length}{" "}
                    guesses
                  </p>
                  <p>
                    {data.history.length} unique past solutions through{" "}
                    {Object.keys(data.dates).at(-1)}.
                  </p>
                  <p>
                    Select an answer dictionary in Assistant, Solver or Review.
                    Exact results apply only to the active set.
                  </p>
                </div>
              </div>
              <section className="panel about">
                <img src="./recap.svg" alt="" width="72" height="72" />
                <div>
                  <h2>About Wordle Lab</h2>
                  <p>
                    AI assistance included debugging and generating parts of the
                    interface code.
                  </p>
                  <a href="https://github.com/shaikhshp/wordle-lab">
                    Documentation & source ↗
                  </a>
                  {import.meta.env.PROD && (
                    <>
                      {" "}
                      · <a href="./licenses.txt">Licenses</a>
                    </>
                  )}
                </div>
              </section>
            </>
          )}
        </main>
        <footer className="wrap">
          Sulaiman Shaikh · Independent of the New York Times
        </footer>
      </div>
    </ctx.Provider>
  );
}
const root = createRoot(document.getElementById("root")!);
fetch("./dataset.json")
  .then((r) => r.json())
  .then((d) => {
    data = d;
    root.render(<App />);
    if (import.meta.env.PROD && "serviceWorker" in navigator)
      navigator.serviceWorker.register("./sw.js");
  })
  .catch(() =>
    root.render(<p>Could not load the word data. Reconnect and refresh.</p>),
  );
