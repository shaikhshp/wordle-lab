import { review, picks, simulate, state, type Data } from "./engine.ts";
import { exact } from "./search.ts";
let data: Data;
self.onmessage = ({ data: msg }) => {
  try {
    if (msg.data) {
      data = msg.data;
      return;
    }
    const { type, mode, moves, seconds, text, answer, dictionary } = msg;
    if (type === "review") {
      self.postMessage({
        report: review(data, mode, text, answer, dictionary),
      });
      return;
    }
    if (type === "simulate") {
      self.postMessage({ path: simulate(data, mode, answer, dictionary) });
      return;
    }
    const s = state(data, mode, moves, dictionary);
    if (type === "exact")
      self.postMessage({
        proof: exact(
          s.candidates,
          s.legal,
          moves,
          mode,
          seconds * 1000,
          s.prior,
        ),
      });
    else
      self.postMessage({ choices: picks(data, dictionary, s, moves.length) });
  } catch (e) {
    self.postMessage({ error: (e as Error).message });
  }
};
