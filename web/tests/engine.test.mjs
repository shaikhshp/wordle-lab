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
} from "../src/engine.ts";
import { exact } from "../src/search.ts";
const d = JSON.parse(readFileSync("public/dataset.json"));
test("precomputed first-turn alternatives match exhaustive scoring", () => {
  assert.deepEqual(
    alternatives(d.answers, d.guesses, false, true),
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
