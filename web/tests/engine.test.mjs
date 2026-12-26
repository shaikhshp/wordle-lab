import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  weights,
  simulate,
  feedbackBranches,
  score,
  feedback,
  tiles,
  replay,
  state,
  review,
  alternatives,
  allowed,
  constraints,
} from "../src/engine.ts";
import { exact } from "../src/search.ts";
const d = JSON.parse(readFileSync("public/dataset.json"));
test("precomputed first-turn alternatives match exhaustive scoring", () => {
  assert.deepEqual(
    alternatives(d.answers, d.openingPicks ?? d.guesses, false),
    alternatives(d.answers, d.guesses, false),
  );
});
test("ranking components match the Python export", () => {
  for (const r of d.ranks)
    assert.ok(Math.abs(r[1] - score(r, weights, d.answers.length)) < 1e-8);
});
test("all policy paths reproduce the certified totals", () => {
  for (const mode of ["normal", "hard"]) {
    let total = 0;
    for (const a of d.answers) total += replay(d, mode, a).length;
    assert.equal(total, mode === "normal" ? 7883 : 8097);
  }
});
test("duplicates, hard constraints, recovery and saved nodes", () => {
  assert.equal(tiles(feedback("allee", "apple")), "GYBBG");
  assert.equal(
    state(d, "normal", [
      ["crane", "BYYBY"],
      ["slate", "YBYYY"],
    ]).tier,
    "historical",
  );
  assert.equal(
    d.guesses[state(d, "hard", [["salet", "BYBBB"]]).node.best_guess],
    "adorn",
  );
  assert.throws(() =>
    state(d, "hard", [
      ["salet", "BYBBB"],
      ["bring", "BBBBB"],
    ]),
  );
});
test("review scores agree with Python", () => {
  const r = review(d, "normal", "tarse cigar", "");
  assert.equal(r.record.skill.toFixed(1), "89.0");
  assert.equal(r.record.luck.toFixed(1), "69.7");
  assert.equal(r.certified, true);
  assert.deepEqual(
    r.solver.map((x) => [x.g, x.t]),
    replay(d, "normal", "cigar"),
  );
  assert.deepEqual(
    r.solver.map((x) => x.remaining),
    [69, 10, 1, 0],
  );
  assert.deepEqual(
    r.rows.map((x) => x.remaining),
    [69, 0],
  );
  assert.deepEqual(r.solver[1].choices, r.rows[1].choices);
  assert.deepEqual(
    r.rows[1].choices.map((x) => x.g),
    ["brond", "blond", "droil", "drown", "bronc"],
  );
  assert.equal(r.rows[1].choices[0].skill, 100);
  assert.equal(r.solver[3].choices.length, 1);
  assert.deepEqual(r.solver.at(-1).answers, []);
  const partial = review(d, "normal", "tarse:BYYBB", "");
  assert.deepEqual(partial.rows, r.rows.slice(0, 1));
  assert.deepEqual(partial.solver, []);
});
test("review shows the whole matching pool after switching dictionaries", () => {
  const r = review(d, "normal", "crane slate aster", "");
  assert.equal(r.certified, false);
  assert.equal(r.rows[0].answers.length, 50);
  assert.deepEqual(r.rows[1].answers, ["aster"]);
  assert.equal(r.rows[1].afterTier, "historical");
  assert.equal(r.solver.at(-1).t, "GGGGG");
  assert.equal(r.solver.at(-1).g, "aster");
});
test("each hard-mode board uses only its own earlier clues", () => {
  const r = review(d, "hard", "sassy asset", "");
  for (const line of [r.rows, r.solver]) {
    const history = [];
    for (const turn of line) {
      assert.ok(turn.choices.every((x) => allowed(x.g, constraints(history))));
      assert.equal(turn.t, tiles(feedback(turn.g, "asset")));
      assert.equal(turn.choices[0].skill, 100);
      history.push([turn.g, turn.t]);
      assert.ok(
        turn.answers.every((a) =>
          history.every(([g, t]) => tiles(feedback(g, a)) === t),
        ),
      );
    }
  }
});
test("on the last turn all candidate guesses tie, even outside the top five", () => {
  const r = review(d, "normal", "tarse tarse tarse tarse tarse cigar", "");
  const last = r.rows.at(-1);
  assert.equal(last.skill, 100);
  assert.deepEqual(
    last.choices.map((x) => x.g),
    r.rows[4].answers.slice(0, 5),
  );
  assert.ok(last.choices.every((x) => x.skill === 100));
});
test("bounded recursion respects turn limit", () => {
  for (const mode of ["normal", "hard"]) {
    const a = ["cigar", "sissy", "rebut"];
    assert.equal(exact(a, a, [], mode, 500).total, 5);
    assert.equal(
      exact(a, a, Array(5).fill(["tarse", "BBBBB"]), mode, 500),
      null,
    );
    assert.equal(exact(a, a, [], mode, 0), "timeout");
  }
});

test("each answer pool keeps the same legal guesses and counts each word once", () => {
  const pool = (dictionary, moves = []) =>
    state(d, "normal", moves, dictionary);
  assert.ok(pool("auto").node);
  assert.ok(pool("legacy").node);
  assert.equal(
    pool("combined").candidates.length,
    new Set([...d.answers, ...d.history]).size,
  );
  const accepted = new Set([...d.guesses, ...d.history]);
  for (const key of ["combined", "all", "weighted"]) {
    const s = pool(key);
    assert.equal(s.node, undefined);
    assert.deepEqual(new Set(s.legal), accepted);
    if (key !== "combined") assert.deepEqual(new Set(s.candidates), accepted);
  }
  const clue = [["tarse", "YYYYY"]];
  assert.throws(() => pool("legacy", clue), /All accepted/);
  assert.ok(pool("combined", clue).candidates.includes("aster"));
  assert.deepEqual(pool("all", clue).candidates, [
    "arets",
    "aster",
    "resat",
    "stear",
  ]);
  assert.deepEqual(
    pool("weighted", clue).candidates,
    pool("all", clue).candidates,
  );
  assert.equal(pool("weighted").prior.get("cigar"), 4);
  const unused = d.answers.find((a) => !d.history.includes(a));
  assert.equal(pool("weighted").prior.get(unused), 100);
});

test("Solver branches include archive and accepted-only results, with strict replay validation", () => {
  const branches = feedbackBranches(d, state(d, "normal", []), "tarse");
  const noHistory = { ...d, history: d.history.filter((a) => a !== "tears") };
  assert.ok(branches.some((b) => b.t === "YYYYY" && b.tier === "historical"));
  assert.deepEqual(simulate(d, "normal", "aster"), [
    ["tarse", "YYYYY"],
    ["aster", "GGGGG"],
  ]);
  assert.deepEqual(simulate(noHistory, "normal", "tears"), [
    ["tarse", "GYYYY"],
    ["tears", "GGGGG"],
  ]);
  assert.throws(
    () => simulate(d, "normal", "aster", "legacy"),
    /outside Legacy/,
  );
  assert.throws(
    () => simulate(noHistory, "normal", "tears", "combined"),
    /outside Legacy/,
  );
  assert.throws(() => simulate(d, "normal", "zzzzz"), /Unknown solution/);
  assert.throws(() => state(d, "normal", [["tarse", "GGGGY"]]), /No words/);
  for (const key of ["auto", "combined", "all", "weighted"]) {
    const path = simulate(d, "hard", "aster", key);
    assert.ok(path.length <= 6);
    for (const [i, [guess, pattern]] of path.entries()) {
      assert.equal(tiles(feedback(guess, "aster")), pattern);
      assert.ok(allowed(guess, constraints(path.slice(0, i))));
    }
    const report = review(d, "hard", "aster", "", key);
    assert.equal(report.certified, false);
    assert.deepEqual(
      report.solver.map((r) => [r.g, r.t]),
      path,
    );
  }
});

test("weighted chances affect comparisons, final-turn odds and exact totals", () => {
  const words = ["cigar", "rebut", "sissy"],
    prior = new Map([
      ["sissy", 100],
      ["rebut", 4],
    ]);
  for (const mode of ["normal", "hard"]) {
    assert.deepEqual(exact(words, words, [], mode, 500, prior), {
      word: "sissy",
      total: 110,
      worst: 2,
    });
    assert.equal(
      exact(words, words, Array(5).fill(["tarse", "BBBBB"]), mode, 500, prior),
      null,
    );
  }
  assert.deepEqual(
    alternatives(words, words, true, prior).map((x) => x.g),
    ["sissy", "rebut", "cigar"],
  );
  const r = review(d, "normal", "tarse aster", "", "weighted");
  assert.equal(r.record.dictionary, "weighted");
  assert.equal(r.certified, false);
  assert.equal(r.rows[0].n, new Set([...d.guesses, ...d.history]).size);
  assert.equal(r.rows[0].answers.length, 4);
  const s = state(d, "normal", [["tarse", "YYYYY"]], "weighted");
  const solved = feedbackBranches(d, s, "aster").find((b) => b.t === "GGGGG");
  assert.ok(solved.label.includes((400 / s.totalMass).toFixed(2) + "%"));
  assert.equal(r.rows[1].actual.win, 4);
  assert.equal(r.rows[1].skill, 100);
});
