import assert from "node:assert/strict";
import {test} from "node:test";
import {endpointOrigin, gameUrl, summarize} from "../chrome_extension/telemetry.mjs";

test("limits capture to the Canadian Crash route and strips URL secrets", () => {
  assert.equal(gameUrl("https://ca.1xbet.com/tr/games/crash?token=private"), "https://ca.1xbet.com/tr/games/crash");
  for (const url of ["https://ca.1xbet.com/tr/account", "http://ca.1xbet.com/tr/games/crash",
    "https://ca.1xbet.com.example/tr/games/crash", "https://user:secret@ca.1xbet.com/tr/games/crash"]) {
    assert.equal(gameUrl(url), null);
  }
  assert.equal(endpointOrigin("wss://alice:secret@games.example/private?token=secret", ["wss:"]), "wss://games.example");
});

test("projects SignalR events without account fields or unknown bodies", () => {
  const values = [
    JSON.stringify({type: 1, target: "OnBets", arguments: [{n: 4, bid: 10, q: [{username: "private"}]}]}),
    "unparseable",
    JSON.stringify({type: 1, target: "UnknownEvent", arguments: [{account: "private"}]}),
    JSON.stringify({type: 3, result: "private"}),
  ];
  assert.deepEqual(summarize(values.join("\x1e")), [{target: "OnBets", n: 4, bid: 10}, {target: "UnknownEvent"}]);
});
