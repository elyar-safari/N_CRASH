import assert from "node:assert/strict";
import {test} from "node:test";
import {acknowledge, enqueueDelivery, nextDelivery, snapshotDelivery, validDelivery} from "../chrome_extension/delivery.mjs";

function makeState() {
  return {relay: {record: {client: "a".repeat(32)}}, stream: "b".repeat(32),
    url: "https://example.test/game", queue: [], generated: 0, acked: 0};
}
test("a 517-event burst retains 512 payloads and accounts for the overflow", () => {
  const state = makeState();
  for (let i = 1; i <= 517; i++) enqueueDelivery(state, {kind: "test", i});
  assert.equal(state.queue.length, 512);
  assert.equal(state.generated, 517);
  const first = nextDelivery(state);
  assert.deepEqual(nextDelivery(state), first);
  const snapshot = JSON.parse(JSON.stringify(snapshotDelivery(state)));
  assert.ok(validDelivery(snapshot));
  assert.deepEqual(nextDelivery(snapshot), first);
  while (state.queue.length > 100) acknowledge(state, nextDelivery(state));
  const final = nextDelivery(state);
  assert.equal(final.body.through, 517);
  assert.equal(final.body.events.at(-1).seq, 512);
  acknowledge(state, final);
  assert.deepEqual(nextDelivery(state).body, {version: 2, ack: 517, through: 517, events: []});
});

test("browser spool uses stable identities and does not persist the pairing key", () => {
  const state = makeState();
  state.relay.record.key = "never save this here";
  enqueueDelivery(state, {kind: "frame", frame: "x"});
  const pending = nextDelivery(state);
  enqueueDelivery(state, {kind: "test"});
  const persisted = snapshotDelivery(state);
  assert.equal(persisted.key, undefined);
  assert.equal(persisted.relay, undefined);
  acknowledge(state, pending);
  assert.equal(nextDelivery(state).body.events[0].seq, 2);
  assert.equal(nextDelivery(persisted).body.events[0].seq, 1);
});
