import assert from "node:assert/strict";
import {test} from "node:test";
import {createHmac} from "node:crypto";
import {enrollment, Relay, retryDelay, savedPairing} from "../chrome_extension/relay.mjs";

const sign = (key, ...fields) => createHmac("sha256", Buffer.from(key, "hex"))
  .update(fields.join("\n"), "ascii").digest("hex");

test("retry delays use bounded exponential backoff and jitter", () => {
  const delays = [0, 1, 2, 3, 4, 5, 100].map(attempt => retryDelay(attempt, () => 0));
  assert.deepEqual(delays, [750, 1500, 3000, 6000, 12000, 22500, 22500]);
  assert.equal(retryDelay(100, () => 1), 30000);
  assert.ok(retryDelay(3, () => .5) < retryDelay(3, () => .75));
});

test("only a signed relay acknowledgement advances the last contact time", async t => {
  const code = "12345:" + "A".repeat(32);
  const {record, body} = await enrollment(code);
  assert.ok(savedPairing(record));
  assert.ok(!JSON.stringify({record, body}).includes("A".repeat(32)));
  assert.equal(savedPairing({...record, port: 0}), null);
  const relay = new Relay(record);
  const epoch = "e".repeat(32);
  let authentic = false;
  let mode = "ok";
  t.mock.method(globalThis, "fetch", async (url, options) => {
    assert.equal(new URL(url).hostname, "127.0.0.1");
    assert.equal(options.redirect, "error");
    assert.ok(!options.body.includes(record.key));
    if (url.endsWith("/hello")) {
      const nonce = JSON.parse(options.body).nonce;
      const status = mode === "expired" ? 410 : mode === "revoked" ? 403 : 200;
      const key = status === 403 ? sign(record.key, "status-only") : record.key;
      return Response.json({
        epoch, proof: sign(key, "desktop", String(status), record.client, nonce, epoch),
      }, {status});
    }
    const nonce = options.headers.Authorization.split(".")[1];
    const proof = sign(record.key, "response", epoch, nonce, "204", "", "");
    return new Response(null, {status: 204, headers: authentic ? {"X-NCrash-Proof": proof} : {}});
  });
  const stream = "b".repeat(32);
  assert.equal((await relay.post("/events", [], stream)).status, 498);
  assert.equal(relay.lastSeen, null);
  authentic = true;
  assert.equal((await relay.post("/events", [], stream)).status, 204);
  assert.ok(relay.lastSeen);
  mode = "expired";
  assert.equal(await relay.hello(), 410);
  mode = "revoked";
  assert.equal(await relay.hello(), 403);
  relay.close();
  assert.ok(relay.abort.signal.aborted);
});

test("a canceled old relay request cannot invalidate a succeeding heartbeat", async t => {
  const record = {port: 12345, client: "a".repeat(32), key: "b".repeat(64), enabled: true};
  const relay = new Relay(record);
  relay.epoch = "c".repeat(32);
  const obsolete = new AbortController();
  const {promise: sent, resolve: sentOld} = Promise.withResolvers();
  const {promise: oldReply, resolve: resolveOld} = Promise.withResolvers();
  t.mock.method(globalThis, "fetch", async (url, options) => {
    if (url.endsWith("/waiting")) {
      sentOld();
      return oldReply;
    }
    assert.ok(url.endsWith("/events"));
    const nonce = options.headers.Authorization.split(".")[1];
    const proof = sign(record.key, "response", relay.epoch, nonce, "204", "", "");
    return new Response(null, {status: 204, headers: {"X-NCrash-Proof": proof}});
  });
  const stream = "d".repeat(32);
  const pending = relay.post("/waiting", {tab: "missing"}, stream, {signal: obsolete.signal});
  await sent;
  obsolete.abort();
  assert.equal((await relay.post("/events", [], stream)).status, 204);
  const verifiedAt = relay.lastSeen;
  resolveOld(new Response(null, {status: 401}));
  assert.equal((await pending).status, 0);
  assert.equal(relay.epoch, "c".repeat(32));
  assert.equal(relay.lastSeen, verifiedAt);
});
