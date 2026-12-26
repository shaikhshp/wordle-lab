import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  weights,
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
