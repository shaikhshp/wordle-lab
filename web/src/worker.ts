import { review, alternatives, state, type Data } from "./engine.ts";
import { exact } from "./search.ts";
let data: Data;
self.onmessage = ({ data: msg }) => {
  try {
    if (msg.data) {
      data = msg.data;
      return;
    }
    const { type, mode, moves, seconds, text, answer } = msg;
    if (type === "review") {
      self.postMessage({ report: review(data, mode, text, answer) });
      return;
    }
    const { candidates, legal } = state(data, mode, moves);
    if (type === "exact")
      self.postMessage({
        proof: exact(candidates, legal, moves, mode, seconds * 1000),
      });
    else
      self.postMessage({
        choices: alternatives(
          candidates,
          legal,
          moves.length === 5,
          !moves.length,
        ),
      });
  } catch (e) {
    self.postMessage({ error: (e as Error).message });
  }
};
