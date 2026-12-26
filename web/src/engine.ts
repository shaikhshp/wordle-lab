export type Mode = "normal" | "hard";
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
export function state(d: Data, mode: Mode, moves: Move[]) {
  if (moves.length > 6) throw Error("Only six turns are available.");
  const accepted = vocabulary(d);
  const pools = { legacy: d.answers, historical: d.history, accepted };
  let solved = false;
  for (const [i, [g, t]] of moves.entries()) {
    if (solved) throw Error("The puzzle was already solved.");
    if (!accepted.includes(g))
      throw Error("Unknown guess on turn " + (i + 1) + ".");
    if (mode === "hard" && !allowed(g, constraints(moves.slice(0, i))))
      throw Error("Turn " + (i + 1) + " breaks hard-mode clues.");
    normalize(t);
    const matches = (a: string) => tiles(feedback(g, a)) === t;
    for (const k of ["legacy", "historical", "accepted"] as const)
      pools[k] = pools[k].filter(matches);
    if (!pools.accepted.length)
      throw Error(
        "No words match turn " +
          (i + 1) +
          " and the earlier clues. Check the tiles.",
      );
    solved = t === "GGGGG";
  }
  const tier = pools.legacy.length
    ? "legacy"
    : pools.historical.length
      ? "historical"
      : "accepted";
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
function measure(g: string, pool: string[]) {
  const b = new Uint16Array(243);
  for (const a of pool) b[feedback(g, a)]++;
  let cost = 0,
    mean = 0,
    worst = 0;
  for (let i = 0; i < 242; i++) {
    const k = b[i];
    if (k) {
      cost += k * Math.log2(k + 1);
      mean += k * k;
      worst = Math.max(worst, k);
    }
  }
  return {
    g,
    cost: cost / pool.length,
    mean: mean / pool.length,
    worst,
    win: b[242],
  };
}
export function alternatives(
  candidates: string[],
  legal: string[],
  last: boolean,
) {
  if (last || candidates.length === 1) {
    // Every remaining answer has the same chance to win on the last try.
    return [...candidates]
      .sort()
      .slice(0, 5)
      .map((g) => measure(g, candidates));
  }
  return legal
    .map((g) => measure(g, candidates))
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
  mode: Mode;
  text: string;
  answer: string;
  date: string;
  skill: number | null;
  luck: number | null;
  count: number;
  outcome: string;
};
export function review(d: Data, mode: Mode, text: string, solution: string) {
  const { moves, answer } = parseInput(text, solution);
  if (answer && !vocabulary(d).includes(answer))
    throw Error("Unknown solution.");
  const rankings = new Map<string, ReturnType<typeof alternatives>>();
  function analyzeLine(played: Move[] | null) {
    const history: Move[] = [];
    let before = state(d, mode, []);
    // Only the selected move gets evaluated against the actual feedback.
    const turn = (i: number) => {
      const pool = before.candidates;
      const n = pool.length;
      const last = i === 5 || n === 1;
      const key = JSON.stringify(history);
      let ranked = rankings.get(key);
      if (!ranked) {
        const choices =
          i === 0 && d.openingPicks ? d.openingPicks : before.legal;
        ranked = alternatives(pool, choices, last);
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
      const after = state(d, mode, history);
      const actual = measure(g, pool);
      const baseline = Math.log2(n + 1);
      const scoreChoice = (x: ReturnType<typeof measure>) => {
        const value = last
          ? x.win * 100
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
              words.length *
                (size > remaining ? 1 : size === remaining ? 0.5 : 0)
            );
          }, 0) *
            100) /
          n;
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
  const certified = d.answers.includes(answer);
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
