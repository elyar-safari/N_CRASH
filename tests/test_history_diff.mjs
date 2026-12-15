import assert from "node:assert/strict";
import {test} from "node:test";
import {historyChanges} from "../chrome_extension/history_diff.mjs";

const items = list => list.map(([id, value]) => ({id, value}));

test("retained nodes identify new rounds even when multipliers repeat", () => {
  const baseline = items([[1, 1.52], [2, 3], [3, 8]]);
  const visible = items([[4, 1.52], ...baseline.slice(0, 2).map(x => [x.id, x.value])]);
  assert.deepEqual(historyChanges(baseline, visible), [{id: 4, value: 1.52}]);
  assert.deepEqual(historyChanges(visible, visible), []);
});

test("rerendered histories require a reliable overlap and emit chronological order", () => {
  const previous = items([[1, 1], [2, 2], [3, 3], [4, 4]]);
  const head = items([[5, 7], [6, 6], [7, 1], [8, 2], [9, 3]]);
  assert.deepEqual(historyChanges(previous, head).map(x => x.value), [6, 7]);
  const tail = items([[10, 2], [11, 3], [12, 4], [13, 2]]);
  assert.deepEqual(historyChanges(previous, tail, "newest-last").map(x => x.value), [2]);
  assert.deepEqual(historyChanges(previous, items([[50, 5], [51, 4], [52, 10]])), []);
  assert.deepEqual(historyChanges([], head), []);
});
