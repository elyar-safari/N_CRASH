import {previewChart, sampleChart, selectChart} from "./chart.mjs";
import {armHistory, cancelPicker, sampleHistory, setHistoryOrder, testHistory} from "./history.mjs";
import {endpointOrigin, gameUrl, summarize} from "./telemetry.mjs";

import {accepted, enrollment, pairingKey, randomId, Relay, retryDelay, savedPairing} from "./relay.mjs";

import {acknowledge, DELIVERY_KEY, enqueueDelivery, nextDelivery, snapshotDelivery, validDelivery} from "./delivery.mjs";
const FRAME_LIMIT = 128;
const SOCKET_LIMIT = 1024;
const ALARM = "restore-paired-capture";
const TAB_KEY = "pairedCrashTab";
const FEED_QUIET_MS = 45000;
const SOCKET_OPEN_GRACE_MS = 5000;
const CHILD_TARGETS = ["iframe", "worker", "shared_worker"];
const SOCKET_EVENTS = new Set([
  "Network.webSocketCreated", "Network.webSocketClosed",
  "Network.webSocketFrameReceived", "Network.webSocketFrameSent"
]);
let capture = null;
let relay = null;
let chosen = null;
let maintaining = null;
let timer = null;
let attempt = 0;
let nextAttempt = 0;
let problem = null;
let starting = false;
let scopeAbort = new AbortController();
let connection = "unavailable";
const idles = randomId();
let savedDelivery = null;
let writing = Promise.resolve();

function persistDelivery(state) {
  savedDelivery = snapshotDelivery(state);
  if (state.writePending) return state.writePending;
  const pending = writing.catch(() => {}).then(() => {
    state.writePending = null;
    return chrome.storage.local.set({[DELIVERY_KEY]: savedDelivery});
  });
  state.writePending = writing = pending;
  void pending.catch(() => {});
  return pending;
}

async function clearDelivery(stream) {
  if (savedDelivery?.stream !== stream) return;
  await writing;
  await chrome.storage.local.remove(DELIVERY_KEY);
  savedDelivery = null;
}


function gameStatus(state) {
  if (!state.lastFeedAt) return "waiting";
  if (!Array.from(state.sockets.values()).some(socket => socket.gameFeed)) return "reconnecting";
  return Date.now() - state.lastFeedAt > FEED_QUIET_MS ? "quiet" : "receiving";
}

async function relayRequest(state, path, body, ending = false) {
  const options = {signal: ending ? undefined : state.abort.signal};
  if (path === "/events") {
    options.game = gameStatus(state);
    options.ack = state.controlAck ?? "";
  }
  const {status, id, command} = await state.relay.post(path, body, state.stream, options);
  if (path === "/events" && accepted(status) && /^[a-f0-9]{32}$/.test(id)) {
    void handleDesktopCommand(state, id, command);
  }
  if (path === "/start" && accepted(status)) state.versioned = command === "delivery-v2";
  if (path === "/events" && accepted(status) && !id) state.deliveryGaps = command === "delivery-incomplete";
  return status;
}

async function request(state, path, body) {
  if (state.retryStarted && (path === "/chart" || path === "/history")) {
    throw new Error("Waiting for the desktop relay to reconnect.");
  }
  return accepted(await relayRequest(state, path, body));
}

function enqueue(state, event) {
  enqueueDelivery(state, event);
  if (state.versioned) void persistDelivery(state);
}

function markOverflow(state) {
  state.generated += 1;
  state.overflow = true;
  if (state.versioned) void persistDelivery(state);
}

function countDeliveredRounds(state, events) {
  for (const event of events) {
    if (event.kind !== "message" || event.direction !== "incoming") continue;
    for (const message of event.summary) {
      const scores = message.target === "OnRegistration" ? (message.fs ?? [])
        : message.target === "OnCrash" && message.l && message.f ? [message] : [];
      for (const score of scores) {
        state.deliveredRounds.add(score.l);
        if (!state.latestRound || score.l >= state.latestRound.l) {
          state.latestRound = {l: score.l, f: score.f};
        }
      }
    }
  }
}

async function deliver(state) {
  if (state.reopening) {
    const opened = await relayRequest(state, "/start", {
      url: state.url, interrupted: true, deliveryVersion: 2, attempt: Math.min(state.attempt + 1, 10000)
    });
    if (!accepted(opened)) return opened;
    state.relayOwned = true;
    state.reopening = false;
    // For older executables, replay topology after the old desktop loses its session.
    if (!state.versioned) {
      const topology = [...state.frames.values()].map(frame => frame.event)
        .concat([...state.sockets.values()].map(socket => socket.open));
      state.legacyAnnouncements = topology;
    }
  }
  if (state.stopping) return 204;
  if (state.versioned) {
    const batch = nextDelivery(state);
    await persistDelivery(state);
    const status = await relayRequest(state, "/events", batch.body);
    if (accepted(status)) {
      acknowledge(state, batch);
      await persistDelivery(state);
      countDeliveredRounds(state, batch.body.events.map(item => item.event));
    } else if (status === 409) {
      state.reopening = true;
      state.relayOwned = false;
    }
    return status;
  }
  const replaying = state.legacyAnnouncements.length > 0;
  const batch = nextDelivery(state);
  const events = replaying ? state.legacyAnnouncements.slice(0, 100) : batch.body.events.map(item => item.event);
  if (state.overflow && !replaying) events.push({kind: "overflow"});
  const reportedThrough = state.generated;
  const status = await relayRequest(state, "/events", events);
  if (accepted(status)) {
    if (replaying) state.legacyAnnouncements.splice(0, events.length);
    else {
      acknowledge(state, batch);
      if (reportedThrough === state.generated) state.overflow = false;
    }
    countDeliveredRounds(state, events);
  } else if (status === 409) {
    state.reopening = true;
    state.relayOwned = false;
  }
  return status;
}

async function recoverDelivery(current, signal) {
  if (!savedDelivery) return 204;
  if (savedDelivery.client !== current.record.client || !gameUrl(savedDelivery.url)) {
    // Retain the spool on disk for its original paired relay. Do not send it under another identity.
    return 409;
  }
  const state = {...savedDelivery, relay: current};
  const opened = await current.post("/start",
    {url: state.url, interrupted: true, deliveryVersion: 2, recoveryOnly: true},
                                   state.stream, {signal});
  if (!accepted(opened.status)) return opened.status;
  if (opened.command !== "delivery-v2") {
    await current.post("/stop", {interrupted: true}, state.stream, {signal});
    return 409;
  }
  do {
    const batch = nextDelivery(state);
    const result = await current.post("/events", batch.body, state.stream, {signal});
    if (!accepted(result.status)) return result.status;
    acknowledge(state, batch);
    await persistDelivery(state);
  } while (state.queue.length);
  const confirmed = await current.post("/events", nextDelivery(state).body, state.stream, {signal});
  if (!accepted(confirmed.status)) return confirmed.status;
  const stopped = await current.post("/stop", {interrupted: true}, state.stream, {signal});
  if (accepted(stopped.status)) await clearDelivery(state.stream);
  return stopped.status;
}

function badge(state, text) {
  return chrome.action.setBadgeText({tabId: state.tab.tabId, text}).catch(() => {});
}

function setProblem(status) {
  problem = status === 410 ? "expired" : status === 403 ? "revoked" : null;
  connection = problem ?? (status === 498 ? "failed" : "reconnecting");
}

function flush(state) {
  if (capture !== state || state.stopping || state.inFlight || Date.now() < state.nextAttempt) return;
  state.inFlight = deliver(state).catch(() => 0).then(status => {
    state.inFlight = null;
    if (capture !== state || state.stopping) return;
    if (accepted(status)) {
      connection = state.deliveryGaps ? "incomplete" : gameStatus(state) === "waiting" ? "waiting_feed" : "connected";
      state.retryStarted = 0;
      state.attempt = 0;
      state.nextAttempt = 0;
      void badge(state, state.deliveryGaps ? "GAP" : connection === "waiting_feed" ? "WAIT" : "ON");
      return;
    }
    setProblem(status);
    state.retryStarted ||= Date.now();
    state.nextAttempt = Date.now() + retryDelay(state.attempt++);
    if (problem) void finish(state, false, true);
    else void badge(state, "WAIT");
  });
}

function finish(state, alreadyDetached = false, interrupted = false, reason = "interrupted") {
  if (capture !== state) return Promise.resolve();
  if (state.stopped) return state.stopped;
  state.stopping = true;
  state.abort.abort();
  clearInterval(state.timer);
  clearInterval(state.chartTimer);
  clearInterval(state.historyTimer);
  state.stopped = (async () => {
    await state.attaching?.catch(() => {});
    if (!alreadyDetached && state.attached) {
      await cancelPicker(state);
      await chrome.debugger.detach(state.tab).catch(() => {});
    }
    await state.inFlight;
    if (state.relayOwned) {
      const sequences = Array.from(state.sockets.values(), socket => ({
        connection: socket.open.connection, finalSequence: socket.seq
      }));
      const gap = interrupted || state.queue.length > 0 || state.overflow;
      if (state.versioned) await persistDelivery(state).catch(() => {});
      const delivery = state.versioned ? {version: 2, ack: state.acked, through: state.generated, events: []} : undefined;
      const stopped = await relayRequest(state, "/stop", {sequences, interrupted: gap, reason, delivery}, true)
        .catch(() => 0);
      if (state.versioned && accepted(stopped) && !state.queue.length && state.acked === state.generated) {
        await clearDelivery(state.stream).catch(() => {});
      }
    }
    await state.protecting;
    if (state.preventedDiscard) {
      await chrome.tabs.update(state.tab.tabId, {autoDiscardable: true}).catch(() => {});
    }
    await badge(state, "");
    if (capture === state) {
      capture = null;
      if (!problem) {
        connection = reason === "paused" ? "waiting_tab" :
          reason === "attach_failed" ? "failed" : "reconnecting";
      }
      schedule();
    }
  })();
  return state.stopped;
}

async function enable(session, root = false) {
  if (root) await chrome.debugger.sendCommand(session, "Page.enable");
  await chrome.debugger.sendCommand(session, "Network.enable");
  await chrome.debugger.sendCommand(session, "Target.setAutoAttach", {
    autoAttach: true, waitForDebuggerOnStart: false, flatten: true,
    filter: CHILD_TARGETS.map(type => ({type, exclude: false}))
  });
}

async function attach(selected, interrupted) {
  const tab = {tabId: selected.id};
  const state = {
    tab, url: gameUrl(selected.url), relay, stream: randomId(), abort: new AbortController(),
    queue: [], frames: new Map(), sockets: new Map(),
    historyPending: [], historyCount: 0, historyLast: null,
    deliveredRounds: new Set(), latestRound: null,
    legacyAnnouncements: [], generated: 0, acked: 0, nextAttempt: 0, attempt: 0, retryStarted: 0,
    overflow: false, stopping: false, attached: false, paired: false
  };
  capture = state;
  let reason = "interrupted";
  try {
    const opened = await relayRequest(state, "/start", {
      url: state.url, interrupted, deliveryVersion: 2, attempt: Math.min(attempt + 1, 10000)
    });
    if (!accepted(opened)) {
      if (capture === state && !state.stopping) setProblem(opened);
      return false;
    }
    state.relayOwned = state.paired = true;
    if (state.versioned) await persistDelivery(state);
    if (state.stopping) return false;
    state.attaching = chrome.debugger.attach(tab, "1.3").then(() => { state.attached = true; });
    await state.attaching;
    if (state.stopping) return false;
    const tree = await chrome.debugger.sendCommand(tab, "Page.getFrameTree");
    if (!gameUrl(tree.frameTree.frame.url)) {
      reason = "navigation";
      return false;
    }
    await enable(tab, true);
    if (state.stopping) return false;
    if (selected.autoDiscardable) {
      state.protecting = chrome.tabs.update(tab.tabId, {autoDiscardable: false})
        .then(() => { state.preventedDiscard = true; }, () => {});
      await state.protecting;
    }
    const saved = await chrome.storage.local.get(["chart", "history"]);
    if (state.stopping) return false;
    state.chart = saved.chart;
    state.history = saved.history;
    state.roundMode = "feed";
    state.historyStatus = "History capture is idle.";
    state.chartSegment = crypto.randomUUID();
    state.chartStatus = state.chart ? "Checking saved chart region." : "Select the multiplier chart once.";
    state.timer = setInterval(() => flush(state), 750);
    state.historyTimer = setInterval(() => void sampleHistory(state, request), 500);
    state.chartTimer = setInterval(() => void sampleChart(state, request), 250);
    flush(state);
    return true;
  } catch {
    if (state.relayOwned) reason = "attach_failed";
    return false;
  } finally {
    if (!state.timer) await finish(state, false, true, reason);
  }
}

function schedule(delay = 0) {
  clearTimeout(timer);
  if (!starting && relay && !problem) timer = setTimeout(() => void maintain(), delay);
}

async function chooseTab(tabId) {
  chosen = tabId;
  await chrome.storage.session.set({[TAB_KEY]: tabId});
}

async function restoreTab(signal) {
  if (chosen !== null) {
    const previous = await chrome.tabs.get(chosen).catch(() => null);
    if (signal.aborted) return null;
    if (gameUrl(previous?.url)) return {tab: previous, discovery: "eligible"};
  }
  const candidates = (await chrome.tabs.query({url: "https://ca.1xbet.com/*"}))
    .filter(tab => gameUrl(tab.url));
  if (signal.aborted) return null;
  if (candidates.length !== 1) {
    return {tab: null, discovery: candidates.length ? "multiple" : "missing"};
  }
  await chooseTab(candidates[0].id);
  return {tab: candidates[0], discovery: "eligible"};
}

async function maintain() {
  await ready;
  if (starting || !relay || problem || capture) return;
  if (maintaining) return maintaining;
  const current = relay;
  const signal = scopeAbort.signal;
  maintaining = (async () => {
    if (Date.now() < nextAttempt) {
      schedule(nextAttempt - Date.now());
      return;
    }
    const recovery = await recoverDelivery(current, signal);
    if (!accepted(recovery)) {
      if (!signal.aborted) {
        setProblem(recovery);
        nextAttempt = Date.now() + retryDelay(attempt++);
        schedule(nextAttempt - Date.now());
      }
      return;
    }
    const found = current.record.enabled ? await restoreTab(signal) : {tab: null, discovery: "paused"};
    if (relay !== current || signal.aborted) return;
    const {tab, discovery} = found;
    if (tab) {
      connection = "reconnecting";
      if (await attach(tab, true)) {
        if (!signal.aborted) attempt = nextAttempt = 0;
        return;
      }
    } else {
      const {status} = await current.post("/waiting", {
        tab: discovery, attempt: Math.min(attempt + 1, 10000)
      }, idles, {signal});
      if (signal.aborted) return;
      if (accepted(status)) {
        connection = "waiting_tab";
        attempt = nextAttempt = 0;
        schedule(5000);
        return;
      }
      setProblem(status);
    }
    if (signal.aborted) return;
    nextAttempt = Date.now() + retryDelay(attempt++);
    schedule(nextAttempt - Date.now());
  })().catch(() => {
    if (signal.aborted) return;
    connection = "failed";
    schedule(retryDelay(attempt++));
  }).finally(() => { maintaining = null; });
  return maintaining;
}

async function cancelMaintenance(interrupted = true) {
  clearTimeout(timer);
  scopeAbort.abort();
  scopeAbort = new AbortController();
  if (capture) await finish(capture, false, interrupted, interrupted ? "interrupted" : "paused");
  await maintaining;
}

async function start(tabId, code) {
  await ready;
  if (starting || capture) throw new Error("A Chrome capture is already running or starting.");
  const selected = await chrome.tabs.get(tabId);
  if (!gameUrl(selected.url)) throw new Error("Open the Canadian 1xBet Crash tab first.");
  if (starting || capture) throw new Error("A Chrome capture is already running or starting.");
  starting = true;
  try {
    await cancelMaintenance();
    if (code) {
      const {record, body} = await enrollment(code);
      const previous = relay;
      const candidate = new Relay(record);
      // Save only the derived key, so a lost enrollment response can be recovered.
      await chrome.storage.local.set({[pairingKey]: record});
      const status = await candidate.pair(body);
      if (!accepted(status) && !accepted(await candidate.hello())) {
        candidate.close();
        if (previous) await chrome.storage.local.set({[pairingKey]: previous.record});
        else await chrome.storage.local.remove(pairingKey);
        throw new Error("Pairing could not be verified. Generate a current code in N_CRASH and try again.");
      }
      if (previous) previous.close();
      relay = candidate;
      if (savedDelivery && savedDelivery.client !== candidate.record.client) {
        await writing;
        await chrome.storage.local.set({[DELIVERY_KEY + "-" + savedDelivery.stream]: savedDelivery});
        await clearDelivery(savedDelivery.stream);
      }
    } else {
      if (!relay || problem) throw new Error("This browser needs a current pairing code from N_CRASH.");
      relay.record.enabled = true;
      await chrome.storage.local.set({[pairingKey]: relay.record});
    }
    await chooseTab(tabId);
    problem = null;
    attempt = nextAttempt = 0;
    connection = "reconnecting";
    const recovered = await recoverDelivery(relay, scopeAbort.signal);
    if (!accepted(recovered)) {
      throw new Error("Pending capture delivery could not be reconciled with the desktop. Check its connection.");
    }
    if (!(await attach(selected, !code))) {
      if (problem) throw new Error(problem === "expired" ? "Authentication expired." : "Pairing revoked.");
      if (connection === "failed") throw new Error("Could not attach to the Crash tab. Close Chrome DevTools and retry.");
    }
  } finally {
    starting = false;
    schedule();
  }
}

async function pauseCapture() {
  if (!relay) return;
  relay.record.enabled = false;
  await chrome.storage.local.set({[pairingKey]: relay.record});
  await cancelMaintenance(false);
  schedule();
}

chrome.debugger.onEvent.addListener((source, method, params) => {
  const state = capture;
  if (!state || state.stopping || !state.paired || source.tabId !== state.tab.tabId) return;

  if (!source.sessionId) {
    let destination;
    if (method === "Page.frameNavigated" && !params.frame.parentId) destination = params.frame.url;
    if (method === "Page.navigatedWithinDocument") destination = params.url;
    if (destination !== undefined) {
      const url = gameUrl(destination);
      if (!url) {
        void finish(state, false, true, "navigation");
        return;
      }
      if (method === "Page.frameNavigated" && state.lastFeedAt) enqueue(state, {kind: "gap"});
      state.url = url;
      state.chartSegment = crypto.randomUUID();
      state.historyHandle = null;
      state.historyBaseline = null;
    }
  }

  if (method === "Target.attachedToTarget" && CHILD_TARGETS.includes(params.targetInfo.type)) {
    if (state.frames.size >= FRAME_LIMIT) {
      markOverflow(state);
      return;
    }
    const parent = state.frames.get(source.sessionId);
    if (source.sessionId && !parent) return;
    const event = {kind: "frame", frame: crypto.randomUUID(), parent: parent?.event.frame ?? "root",
      url: endpointOrigin(params.targetInfo.url, ["https:", "http:"]) || ""};
    const frame = {event, parent};
    state.frames.set(params.sessionId, frame);
    enqueue(state, event);
    void enable({...state.tab, sessionId: params.sessionId}).catch(() => {});
    return;
  }
  if (method === "Target.detachedFromTarget") {
    const frame = state.frames.get(params.sessionId);
    if (!frame) return;
    state.frames.delete(params.sessionId);
    for (const [key, socket] of state.sockets) {
      if (socket.frame === frame) {
        state.sockets.delete(key);
        enqueue(state, {kind: "close", connection: socket.open.connection, finalSequence: socket.seq});
      }
    }
    return;
  }
  if (!SOCKET_EVENTS.has(method)) return;
  const frame = state.frames.get(source.sessionId);
  if (source.sessionId && !frame) return;
  const frameId = frame?.event.frame ?? "root";
  const key = frameId + "/" + params.requestId;
  if (method === "Network.webSocketCreated") {
    const url = endpointOrigin(params.url, ["wss:", "ws:"]);
    if (!url || state.sockets.has(key)) return;
    state.lastSocketOpenAt = Date.now();
    if (state.sockets.size >= SOCKET_LIMIT) {
      markOverflow(state);
      return;
    }
    const open = {kind: "open", frame: frameId, connection: crypto.randomUUID(), url};
    const socket = {open, frame, seq: 0};
    state.sockets.set(key, socket);
    enqueue(state, open);
    return;
  }
  const incoming = method === "Network.webSocketFrameReceived";
  const summary = incoming && params.response.opcode === 1 ? summarize(params.response.payloadData) : [];
  const hasScores = summary.some(event => (event.target === "OnCrash" && event.l && event.f) ||
    (event.target === "OnRegistration" && event.fs?.length));
  let socket = state.sockets.get(key);
  const hasRoundPhase = summary.some(event => event.l && ["OnStage", "OnStart"].includes(event.target));
  if (!socket && (hasScores || hasRoundPhase) && state.sockets.size < SOCKET_LIMIT) {
    const open = {kind: "open", frame: frameId, connection: crypto.randomUUID(), alreadyOpen: true};
    socket = {open, frame, seq: 0};
    state.sockets.set(key, socket);
    enqueue(state, open);
  }
  if (!socket) return;
  if (method === "Network.webSocketClosed") {
    state.sockets.delete(key);
    enqueue(state, {kind: "close", connection: socket.open.connection, finalSequence: socket.seq});
    if (socket.gameFeed && !Array.from(state.sockets.values()).some(other => other.gameFeed)) {
      enqueue(state, {kind: "gap"});
    }
  } else {
    if (hasScores || hasRoundPhase) socket.gameFeed = true;
    if (incoming && socket.gameFeed) state.lastFeedAt = Date.now();
    if (hasScores) state.feedRounds = true;
    enqueue(state, {kind: "message", connection: socket.open.connection, seq: ++socket.seq,
      direction: incoming ? "incoming" : "outgoing", summary,
      opcode: params.response.opcode, payloadSize: new TextEncoder().encode(params.response.payloadData).length,
      browserNs: Math.round(performance.now() * 1000000), observedMs: Date.now()});
  }
});

chrome.tabs.onUpdated.addListener((tabId, changes) => {
  if (capture?.tab.tabId === tabId && changes.url && !gameUrl(changes.url)) {
    void finish(capture, false, true, "navigation");
  } else if (!capture && (changes.url || changes.status === "complete")) {
    schedule();
  }
});
chrome.tabs.onRemoved.addListener(tabId => {
  if (chosen === tabId) void chooseTab(null).then(() => schedule());
  if (capture?.tab.tabId === tabId) void finish(capture, true, true, "tab_closed");
});
chrome.debugger.onDetach.addListener(source => {
  if (capture?.tab.tabId === source.tabId && !capture.stopping) {
    void finish(capture, true, true, "debugger_detached");
  }
});
chrome.alarms.onAlarm.addListener(alarm => {
  if (alarm.name === ALARM) void maintain();
});
chrome.runtime.onStartup.addListener(() => void maintain());
chrome.runtime.onInstalled.addListener(() => void maintain());

async function usePairedTab(state, action) {
  const {tabId} = state.tab;
  const tab = await chrome.tabs.get(tabId);
  if (capture !== state || state.stopping || !gameUrl(tab.url)) {
    throw new Error("Open the paired Crash page.");
  }
  return action(tabId, tab);
}

function showCrashWindow(state) {
  return usePairedTab(state, async (tabId, tab) => {
    const existing = await chrome.windows.get(tab.windowId, {populate: true});
    if (capture !== state || state.stopping) throw new Error("Capture stopped.");
    if (existing.tabs.length > 1) {
      await chrome.windows.create({tabId, type: "normal", focused: true});
    } else {
      if (!tab.active) await chrome.tabs.update(tabId, {active: true});
      const window = existing.state === "minimized" ? {state: "normal", focused: true} : {focused: true};
      await chrome.windows.update(tab.windowId, window);
    }
  });
}

async function handleDesktopCommand(state, id, command) {
  if (capture !== state || state.stopping || state.lastCommand === id) return;
  if (!["show-window", "reload", "disconnect", "recover"].includes(command)) return;
  state.lastCommand = id;
  try {
    if (command === "show-window") await showCrashWindow(state);
    if (command === "reload") await usePairedTab(state, tabId => chrome.tabs.reload(tabId));
    if (command === "recover") {
      const result = await recoverGame(state);
      state.controlAck = id + (result ? ":ok" : ":skipped");
      return;
    }
    if (command === "disconnect") {
      await pauseCapture();
      return;
    }
    state.controlAck = id + ":ok";
  } catch {
    state.controlAck = id + ":failed";
  }
}

function recoverGame(state) {
  return usePairedTab(state, async (tabId, tab) => {
    const window = await chrome.windows.get(tab.windowId, {populate: true});
    if (!tab.active || window.state === "minimized" || window.tabs.length !== 1) return false;
    const visibility = await chrome.debugger.sendCommand(state.tab, "Runtime.evaluate", {
      expression: "document.visibilityState", returnByValue: true,
    });
    const recentlyOpened = state.lastSocketOpenAt && Date.now() - state.lastSocketOpenAt < SOCKET_OPEN_GRACE_MS;
    if (capture !== state || state.stopping || visibility.result.value !== "visible"
        || gameStatus(state) !== "reconnecting" || recentlyOpened) return false;
    await chrome.tabs.reload(tabId);
    return true;
  });
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id || sender.url !== chrome.runtime.getURL("popup.html")) {
    return false;
  }
  const state = capture?.tab.tabId === message.tabId ? capture : null;
  if (message.action === "status") {
    void ready.then(() => describe(message, reply), () => reply({connection: "failed"}));
    return true;
  }
  let action;
  if (message.action === "start") {
    action = start(message.tabId, message.code);
  } else if (message.action === "resume") {
    action = start(message.tabId);
  } else if (message.action === "stop") {
    action = ready.then(pauseCapture);
  } else if (state && !state.stopping) {
    if (message.action === "reload-tab") {
      action = usePairedTab(state, tabId => chrome.tabs.reload(tabId));
    }
    if (message.action === "separate-window") {
      action = usePairedTab(state, tabId => chrome.windows.create({tabId, type: "normal", focused: true}));
    }
    if (message.action === "history-pick") action = armHistory(state);
    if (message.action === "history-test") action = testHistory(state);
    if (message.action === "history-order") action = setHistoryOrder(state, message.order);
    if (message.action === "chart-preview") action = previewChart(state);
    if (message.action === "chart-select") action = selectChart(state, message.rectangle);
  }
  action ??= Promise.reject(new Error("No capture is running on this tab."));
  action.then(value => reply({ok: true, ...value}), error => reply({error: error.message}));
  return true;
});


function describe(message, reply) {
  const state = capture?.tab.tabId === message.tabId ? capture : null;
  const feed = state && gameStatus(state);
  reply({
    running: Boolean(state), chartStatus: state?.chartStatus, mode: state?.feedRounds ? "feed" : state?.roundMode, feedRounds: Boolean(state?.feedRounds),
    historyStatus: state?.historyStatus, order: state?.history?.order,
    count: state?.historyCount, last: state?.historyLast, pending: state?.historyPending.length,
    feedCount: state?.deliveredRounds.size, feedLast: state?.latestRound?.f,
    reconnecting: Boolean(state?.retryStarted),
    gameSocketClosed: feed === "reconnecting",
    feedQuiet: feed === "quiet",
    otherTab: Boolean(capture && !state),
    paired: Boolean(relay && !problem), connection, lastSeen: relay?.lastSeen,
    autoResume: relay?.record.enabled
  });
}

const ready = (async () => {
  await chrome.storage.local.setAccessLevel({accessLevel: "TRUSTED_CONTEXTS"});
  const local = await chrome.storage.local.get([pairingKey, DELIVERY_KEY]);
  if (validDelivery(local[DELIVERY_KEY])) savedDelivery = local[DELIVERY_KEY];
  const session = await chrome.storage.session.get(TAB_KEY);
  const saved = savedPairing(local[pairingKey]);
  if (saved) {
    relay = new Relay(saved);
    chosen = Number.isInteger(session[TAB_KEY]) ? session[TAB_KEY] : null;
    connection = "reconnecting";
  }
  if (!(await chrome.alarms.get(ALARM))) await chrome.alarms.create(ALARM, {periodInMinutes: 0.5});
})();
void ready.then(() => schedule(), () => { connection = "failed"; });
