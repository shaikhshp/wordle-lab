import {
  allowed,
  mass,
  weight,
  type Prior,
  constraints,
  feedback,
  tiles,
  type Move,
  type Mode,
} from "./engine.ts";

// Only a completed proof may return a value. A deadline unwinds the whole
// call, leaving the separately computed one-turn suggestion intact.
export function exact(
  pool: string[],
  legal: string[],
  history: Move[],
  mode: Mode,
  ms: number,
  prior?: Prior,
) {
  const deadline = performance.now() + ms;
  type Result = { word: string; total: number; worst: number };
  const memo = new Map<string, Result | null>();
  const timeout = Symbol();
  function solve(
    words: string[],
    moves: Move[],
    choices: string[],
  ): Result | null {
    if (performance.now() >= deadline) throw timeout;
    const left = 6 - moves.length;
    if (!left) return null;
    if (words.length === 1)
      return { word: words[0], total: weight(words[0], prior), worst: 1 };
    if (left === 1 || (left === 2 && words.length > 243)) return null;
    const key =
      left +
      "|" +
      words.join("") +
      (mode === "hard" ? JSON.stringify(constraints(moves)) : "");
    if (memo.has(key)) return memo.get(key)!;
    let best: Result | null = null;
    const candidates = new Set(words);
    const totalMass = mass(words, prior);
    const bound = (bucket: string[]) =>
      prior
        ? 2 * mass(bucket, prior) -
          bucket.reduce((max, w) => Math.max(max, weight(w, prior)), 0)
        : 2 * bucket.length - 1;
    for (const word of [
      ...words,
      ...choices.filter((g) => !candidates.has(g)),
    ]) {
      if (performance.now() >= deadline) throw timeout;
      const branches = new Map<number, string[]>();
      let eliminated = false;
      for (const a of words) {
        const code = feedback(word, a);
        if (code === 242) continue;
        if (!branches.has(code)) branches.set(code, []);
        else if (left === 2) {
          eliminated = true;
          break;
        }
        branches.get(code)!.push(a);
      }
      if (eliminated) continue;
      const buckets = [...branches].sort((a, b) => b[1].length - a[1].length);
      if (buckets[0]?.[1].length === words.length) continue;
      // Each nonwinning bucket can solve at most one word on its next turn.
      // Even the most likely answer can save only its own mass.
      let total =
        totalMass + buckets.reduce((sum, [, bucket]) => sum + bound(bucket), 0);
      let worst = 2;
      if (best && total > best.total) continue;
      for (const [code, bucket] of buckets) {
        if (bucket.length === 1) continue;
        const next: Move[] = [...moves, [word, tiles(code)]];
        const c = constraints(next);
        const child = solve(
          bucket,
          next,
          mode === "hard" ? choices.filter((w) => allowed(w, c)) : choices,
        );
        if (!child) {
          eliminated = true;
          break;
        }
        total += child.total - bound(bucket);
        worst = Math.max(worst, child.worst + 1);
        if (best && total > best.total) {
          eliminated = true;
          break;
        }
      }
      if (
        !eliminated &&
        (!best ||
          total < best.total ||
          (total === best.total &&
            (worst < best.worst || (worst === best.worst && word < best.word))))
      )
        best = { word, total, worst };
    }
    if (memo.size < 30000) memo.set(key, best);
    return best;
  }
  try {
    return solve(pool, history, legal);
  } catch (e) {
    if (e === timeout) return "timeout";
    throw e;
  }
}
