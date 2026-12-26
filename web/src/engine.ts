export type Mode = "normal" | "hard";
export const dictionaries = {
  auto: "Automatic",
  legacy: "Legacy",
  combined: "Legacy + historical",
  all: "All accepted",
  weighted: "Weighted adaptive",
} as const;
export type Dictionary = keyof typeof dictionaries;
export const descriptions: Record<Dictionary, string> = {
  auto: "Start with legacy answers. If none fit, try past solutions, then all accepted words.",
  legacy: "Only the 2,309 answers covered by the saved policies.",
  combined: "Legacy and historical answers together, counting each word once.",
  all: "Every accepted word and past solution has equal weight.",
  weighted:
    "Starting weights per word · 100× unused legacy, 4× past solutions, 1× other accepted. Clues update the odds.",
};
export type Prior = ReadonlyMap<string, number>;
export const weight = (word: string, prior?: Prior) => prior?.get(word) ?? 1;
export const mass = (pool: string[], prior?: Prior) =>
  prior ? pool.reduce((sum, a) => sum + weight(a, prior), 0) : pool.length;
export type Move = [string, string];
export type Rank = [
  string,
  number,
  number,
  number,
  number,
  number,
  number,
  number,
  number,
];
export type NodeData = {
  answers: number[];
  best_guess: number;
  total_guesses: number;
  worst_depth: number;
  turns_remaining: number;
  hard_constraint: null | { greens: number[]; minimum_counts: number[] };
  transitions: { feedback: number; child: number }[];
};
export type Data = {
  answers: string[];
  guesses: string[];
  openingPicks: string[] | null;
  openings: Record<Dictionary, string[] | null>;
  history: string[];
  dates: Record<string, string>;
  ranks: Rank[];
  policies: Record<
    Mode,
    {
      root: number;
      nodes: NodeData[];
      summary: {
        optimal_opener: string;
        expected_guesses: number;
        turn_histogram: Record<string, number>;
        worst_case_guesses: number;
      };
    }
  >;
};
export const weights = [35, 35, 15, 8, 5, 2];
export const labels = [
  "Entropy",
  "Mean reduction",
  "Worst reduction",
  "Letter coverage",
  "Position",
  "Unique letters",
];
export function score(r: Rank, w: number[], n: number) {
  const values = [
    r[2] / Math.log2(243),
    1 - r[3] / n,
    1 - r[4] / n,
    r[5] / 100,
    r[6] / 100,
    r[7] / 5,
  ];
  return (
    (100 * values.reduce((v, x, i) => v + x * w[i], 0)) /
    (w.reduce((a, b) => a + b, 0) || 1)
  );
}
export function normalize(s: string) {
  const map: Record<string, string> = {
    "0": "B",
    "1": "Y",
    "2": "G",
    "⬛": "B",
    "⬜": "B",
    "🟨": "Y",
    "🟩": "G",
    "🟦": "Y",
    "🟧": "G",
  };
  const p = Array.from(
    s
      .trim()
      .toUpperCase()
      .replace(/\uFE0F/g, ""),
    (x) => map[x] || x,
  ).join("");
  if (!/^[BYG]{5}$/.test(p))
    throw Error("Enter five feedback marks using B, Y, G or colored squares.");
  return p;
}
export const tiles = (code: number) =>
  [1, 3, 9, 27, 81].map((v) => "BYG"[Math.floor(code / v) % 3]).join("");
// Match greens first. A bit per answer position keeps repeated letters from being reused.
export function feedback(g: string, a: string) {
  let used = 0,
    code = 0;
  for (let i = 0, p = 1; i < 5; i++, p *= 3)
    if (g[i] === a[i]) {
      used |= 1 << i;
      code += 2 * p;
    }
  for (let i = 0, p = 1; i < 5; i++, p *= 3) {
    if (g[i] === a[i]) continue;
    for (let j = 0; j < 5; j++)
      if (!(used & (1 << j)) && g[i] === a[j]) {
        used |= 1 << j;
        code += p;
        break;
      }
  }
  return code;
}
export function constraints(moves: Move[]) {
  const greens = Array(5).fill(255),
    minimum_counts = Array(26).fill(0);
  for (const [g, t] of moves) {
    const seen = Array(26).fill(0);
    for (let i = 0; i < 5; i++) {
      const c = g.charCodeAt(i) - 97;
      if (t[i] === "G") greens[i] = c;
      if (t[i] !== "B")
        minimum_counts[c] = Math.max(minimum_counts[c], ++seen[c]);
    }
  }
  return { greens, minimum_counts };
}
export function allowed(word: string, c: ReturnType<typeof constraints>) {
  return (
    c.greens.every((v, i) => v === 255 || word.charCodeAt(i) - 97 === v) &&
    c.minimum_counts.every(
      (n, i) => !n || word.split(String.fromCharCode(i + 97)).length > n,
    )
  );
}
export const vocabulary = (d: Data) => [
  ...new Set([...d.guesses, ...d.history]),
];
export function poolsFor(
  d: Data,
  dictionary: Dictionary,
  accepted = vocabulary(d),
): Record<string, string[]> {
  switch (dictionary) {
    case "auto":
      return { legacy: d.answers, historical: d.history, accepted };
    case "legacy":
      return { legacy: d.answers };
    case "combined":
      return { combined: [...new Set([...d.answers, ...d.history])] };
    case "all":
      return { accepted };
    case "weighted":
      return { weighted: accepted };
  }
}
export function checkTarget(d: Data, dictionary: Dictionary, word: string) {
  const accepted = vocabulary(d);
  if (!accepted.includes(word))
    throw Error("Unknown solution. Choose an accepted word or past solution.");
  if (
    !Object.values(poolsFor(d, dictionary, accepted)).some((pool) =>
      pool.includes(word),
    )
  )
    throw Error(
      word.toUpperCase() +
        " is outside " +
        dictionaries[dictionary] +
        ". Choose Automatic or All accepted.",
    );
}
export function state(
  d: Data,
  mode: Mode,
  moves: Move[],
  dictionary: Dictionary = "auto",
) {
  if (moves.length > 6) throw Error("Only six turns are available.");
  const accepted = vocabulary(d);
  const pools = poolsFor(d, dictionary, accepted);
  const prior =
    dictionary === "weighted"
      ? new Map<string, number>([
          ...d.answers.map((a) => [a, 100] as const),
          ...d.history.map((a) => [a, 4] as const),
        ])
      : undefined;
  let solved = false;
  for (const [i, [g, t]] of moves.entries()) {
    if (solved) throw Error("The puzzle was already solved.");
    if (!accepted.includes(g))
      throw Error("Unknown guess on turn " + (i + 1) + ".");
    if (mode === "hard" && !allowed(g, constraints(moves.slice(0, i))))
      throw Error("Turn " + (i + 1) + " breaks hard-mode clues.");
    const pattern = normalize(t);
    const code = [...pattern].reduce(
      (v, x, j) => v + "BYG".indexOf(x) * 3 ** j,
      0,
    );
    for (const k of Object.keys(pools))
      pools[k] = pools[k].filter((a) => feedback(g, a) === code);
    if (!Object.values(pools).some((words) => words.length)) {
      if (dictionary === "legacy" || dictionary === "combined")
        throw Error(
          "No " +
            dictionaries[dictionary] +
            " answer matches turn " +
            (i + 1) +
            " and earlier clues. Check the tiles or choose All accepted.",
        );
      throw Error(
        "No words match turn " +
          (i + 1) +
          " and the earlier clues. Check the tiles.",
      );
    }
    solved = pattern === "GGGGG";
  }
  const tier = Object.keys(pools).find((k) => pools[k].length)!;
  const candidates = pools[tier],
    c = constraints(moves);
  const node =
    tier === "legacy" && !solved
      ? d.policies[mode].nodes.find(
          (n) =>
            n.turns_remaining === 6 - moves.length &&
            n.answers.length === candidates.length &&
            n.answers.every((x, i) => d.answers[x] === candidates[i]) &&
            (mode === "normal" ||
              (n.hard_constraint?.greens.join() === c.greens.join() &&
                n.hard_constraint?.minimum_counts.join() ===
                  c.minimum_counts.join())),
        )
      : undefined;
  return {
    tier,
    candidates,
    prior,
    totalMass: mass(candidates, prior),
    // In Automatic, allow a branch that only exists in a fallback pool.
    branchPool: pools.accepted ?? candidates,
    node,
    solved,
    legal: mode === "normal" ? accepted : accepted.filter((w) => allowed(w, c)),
  };
}
export function replay(d: Data, mode: Mode, answer: string) {
  if (!d.answers.includes(answer)) return [];
  const p = d.policies[mode],
    path: Move[] = [];
  let n = p.nodes[p.root];
  while (n && path.length < 6) {
    const g = d.guesses[n.best_guess],
      code = feedback(g, answer);
    path.push([g, tiles(code)]);
    if (code === 242) return path;
    const edge = n.transitions.find((e) => e.feedback === code);
    if (!edge) break;
    n = p.nodes[edge.child];
  }
  throw Error("This saved policy could not be replayed.");
}
export function groups(g: string, pool: string[]) {
  const buckets = new Map<number, string[]>();
  for (const a of pool) {
    const k = feedback(g, a);
    if (!buckets.has(k)) buckets.set(k, []);
    buckets.get(k)!.push(a);
  }
  return [...buckets].sort((a, b) => b[1].length - a[1].length || a[0] - b[0]);
}
function measure(g: string, pool: string[], weights?: number[]) {
  const counts = new Uint16Array(243),
    masses = weights ? new Uint32Array(243) : counts;
  for (let i = 0; i < pool.length; i++) {
    const code = feedback(g, pool[i]);
    counts[code]++;
    if (weights) masses[code] += weights[i];
  }
  let cost = 0,
    mean = 0,
    worst = 0,
    total = masses[242];
  for (let i = 0; i < 242; i++) {
    const k = counts[i];
    if (k) {
      total += masses[i];
      cost += masses[i] * Math.log2(k + 1);
      mean += masses[i] * k;
      worst = Math.max(worst, k);
    }
  }
  return { g, cost: cost / total, mean: mean / total, worst, win: masses[242] };
}
export function alternatives(
  candidates: string[],
  legal: string[],
  last: boolean,
  prior?: Prior,
) {
  const weights = prior ? candidates.map((a) => weight(a, prior)) : undefined;
  if (last || candidates.length === 1) {
    return [...candidates]
      .sort((a, b) => weight(b, prior) - weight(a, prior) || a.localeCompare(b))
      .slice(0, 5)
      .map((g) => measure(g, candidates, weights));
  }
  return legal
    .map((g) => measure(g, candidates, weights))
    .sort(
      (a, b) =>
        Math.round(a.cost * 1e12) - Math.round(b.cost * 1e12) ||
        a.mean - b.mean ||
        a.worst - b.worst ||
        b.win - a.win ||
        a.g.localeCompare(b.g),
    )
    .slice(0, 5);
}

export function picks(
  d: Data,
  dictionary: Dictionary,
  before: ReturnType<typeof state>,
  index: number,
) {
  const opening = index === 0 ? d.openings?.[dictionary] : null;
  return alternatives(
    before.candidates,
    opening ?? before.legal,
    index === 5,
    before.prior,
  );
}

// Guess selection never receives the target. It is used only to produce tiles.
export function simulate(
  d: Data,
  mode: Mode,
  answer: string,
  dictionary: Dictionary = "auto",
) {
  checkTarget(d, dictionary, answer);
  const moves: Move[] = [];
  while (moves.length < 6) {
    const s = state(d, mode, moves, dictionary);
    const g = s.node
      ? d.guesses[s.node.best_guess]
      : picks(d, dictionary, s, moves.length)[0].g;
    const t = tiles(feedback(g, answer));
    moves.push([g, t]);
    if (t === "GGGGG") break;
  }
  return moves;
}

export function parseInput(
  text: string,
  solution: string,
): { moves: Move[]; answer: string } {
  const parts = text
    .toLowerCase()
    .trim()
    .split(/[,\s]+/)
    .filter(Boolean);
  if (!parts.length || parts.length > 6)
    throw Error("Enter one to six guesses.");
  const explicit = parts.some((s) => s.includes(":"));
  const answer =
    solution.trim().toLowerCase() || (explicit ? "" : parts.at(-1)!);
  if (answer && !/^[a-z]{5}$/.test(answer))
    throw Error("Use a five-letter solution.");
  const moves: Move[] = parts.map((s) => {
    const [g, t, ...rest] = s.split(":");
    if (!/^[a-z]{5}$/.test(g) || rest.length)
      throw Error("Use five-letter words or WORD:BYGGB.");
    const marks = explicit ? normalize(t || "") : tiles(feedback(g, answer));
    if (answer && marks !== tiles(feedback(g, answer)))
      throw Error("Feedback disagrees with the solution.");
    return [g, marks];
  });
  return {
    moves,
    answer: answer || (moves.at(-1)![1] === "GGGGG" ? moves.at(-1)![0] : ""),
  };
}
export type RecordGame = {
  dictionary?: Dictionary;
  mode: Mode;
  text: string;
  answer: string;
  date: string;
  skill: number | null;
  luck: number | null;
  count: number;
  outcome: string;
};
export function review(
  d: Data,
  mode: Mode,
  text: string,
  solution: string,
  dictionary: Dictionary = "auto",
) {
  const { moves, answer } = parseInput(text, solution);
  if (answer) checkTarget(d, dictionary, answer);
  const rankings = new Map<string, ReturnType<typeof alternatives>>();
  function analyzeLine(played: Move[] | null) {
    const history: Move[] = [];
    let before = state(d, mode, [], dictionary);
    // Only the selected move gets evaluated against the actual feedback.
    const turn = (i: number) => {
      const pool = before.candidates;
      const n = pool.length;
      const last = i === 5 || n === 1;
      const key = JSON.stringify(history);
      let ranked = rankings.get(key);
      if (!ranked) {
        ranked = picks(d, dictionary, before, i);
        rankings.set(key, ranked);
      }
      const best = ranked[0];
      const g = played
        ? played[i][0]
        : before.node
          ? d.guesses[before.node.best_guess]
          : best.g;
      const t = played ? played[i][1] : tiles(feedback(g, answer));
      history.push([g, t]);
      const after = state(d, mode, history, dictionary);
      const actual = measure(
        g,
        pool,
        before.prior ? pool.map((a) => weight(a, before.prior)) : undefined,
      );
      const baseline = Math.log2(n + 1);
      const scoreChoice = (x: ReturnType<typeof measure>) => {
        const value = last
          ? (x.win * 100) / best.win
          : (100 * (baseline - x.cost)) / (baseline - best.cost);
        return Math.min(100, Math.max(0, Math.round(value * 100) / 100));
      };
      const choices = ranked.map((x) => ({ ...x, skill: scoreChoice(x) }));
      const skill = scoreChoice(actual);
      const answers = after.solved ? [] : [...after.candidates].sort();
      const remaining = answers.length;
      const changed = after.tier !== before.tier;
      const luck = changed
        ? null
        : (groups(g, pool).reduce((sum, [k, words]) => {
            const size = k === 242 ? 0 : words.length;
            return (
              sum +
              mass(words, before.prior) *
                (size > remaining ? 1 : size === remaining ? 0.5 : 0)
            );
          }, 0) *
            100) /
          before.totalMass;
      const tier = before.tier;
      before = after;
      return {
        g,
        t,
        n,
        tier,
        changed,
        remaining,
        answers,
        afterTier: after.tier,
        actual,
        best,
        choices,
        skill,
        luck,
      };
    };
    const result = [];
    for (let i = 0; i < (played?.length ?? 6); i++) {
      result.push(turn(i));
      if (before.solved) {
        if (played && i + 1 < played.length)
          throw Error("The puzzle was already solved.");
        break;
      }
    }
    return result;
  }
  const rows = analyzeLine(moves);
  const solver = answer ? analyzeLine(null) : [];
  const certified =
    (dictionary === "auto" || dictionary === "legacy") &&
    d.answers.includes(answer);
  if (certified && solver.at(-1)?.t !== "GGGGG")
    throw Error("The saved policy could not solve this answer.");
  function average(metric: "skill" | "luck") {
    const values = rows
      .filter(
        (r) =>
          r[metric] != null &&
          (r.n > 1 || (metric === "skill" && !r.actual.win)),
      )
      .map((r) => r[metric]!);
    return values.length
      ? values.reduce((a, b) => a + b, 0) / values.length
      : null;
  }
  const record: RecordGame = {
    mode,
    dictionary,
    text: moves.map((m) => m.join(":")).join(","),
    answer,
    date: new Date().toISOString().slice(0, 10),
    skill: average("skill"),
    luck: average("luck"),
    count: moves.length,
    outcome:
      rows.at(-1)?.t === "GGGGG"
        ? "solved"
        : moves.length === 6
          ? "lost"
          : "unfinished",
  };
  return { record, rows, solver, certified };
}

// Partition every eligible tier independently. Automatic shows the first
// nonempty tier for each pattern, including branches outside the saved tree.
export function feedbackBranches(
  d: Data,
  s: ReturnType<typeof state>,
  g: string,
) {
  const history = new Set(d.history);
  const current = new Map(groups(g, s.candidates));
  return groups(g, s.branchPool)
    .map(([code, words]) => {
      const active = current.get(code);
      const past = !active ? words.filter((w) => history.has(w)) : [];
      const tier = active ? s.tier : past.length ? "historical" : "accepted";
      const count = active?.length || past.length || words.length;
      const odds = active
        ? " · " + ((100 * mass(active, s.prior)) / s.totalMass).toFixed(2) + "%"
        : "";
      return {
        t: tiles(code),
        count,
        tier,
        label: (code === 242 ? "Solved" : count + " " + tier) + odds,
      };
    })
    .sort(
      (a, b) =>
        Number(b.tier === s.tier) - Number(a.tier === s.tier) ||
        b.count - a.count,
    );
}
