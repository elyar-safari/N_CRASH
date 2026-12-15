import {historyChanges} from "./history_diff.mjs";
import {historyPage} from "./history_page.mjs";
import {gameUrl} from "./telemetry.mjs";

const ORDERS = new Set(["auto", "newest-first", "newest-last"]);

function frameKey(value) {
  try {
    const url = new URL(value);
    return url.protocol === "https:" ? url.origin + url.pathname : null;
  } catch {
    return null;
  }
}

async function targets(state, onlyKey) {
  const sessions = [state.tab, ...[...state.frames.keys()].map(sessionId => ({...state.tab, sessionId}))];
  const found = new Map();
  for (const target of sessions.slice(0, 32)) {
    const result = await chrome.debugger.sendCommand(target, "Page.getFrameTree").catch(() => null);
    if (!result) continue;
    const root = result.frameTree;
    if (target === state.tab && !gameUrl(root.frame.url)) throw new Error("Open the Crash page.");
    const waiting = [root];
    while (waiting.length && found.size < 40) {
      const entry = waiting.shift();
      if (entry.childFrames) waiting.push(...entry.childFrames);
      const key = frameKey(entry.frame.url);
      if (key && (!onlyKey || key === onlyKey)) {
        found.set(entry.frame.id, {target, frameId: entry.frame.id, key});
      }
    }
  }
  const handles = await Promise.all([...found.values()].map(async entry => {
    try {
      const {executionContextId} = await chrome.debugger.sendCommand(entry.target, "Page.createIsolatedWorld", {
        frameId: entry.frameId, worldName: "N_CRASH visible history"
      });
      return {...entry, executionContextId};
    } catch {
      return null;
    }
  }));
  return handles.filter(Boolean);
}

async function evaluate(handle, action, parameter = null) {
  const reply = await chrome.debugger.sendCommand(handle.target, "Runtime.evaluate", {
    expression: `(${historyPage.toString()})(${JSON.stringify(action)}, ${JSON.stringify(parameter)})`,
    contextId: handle.executionContextId,
    returnByValue: true
  });
  if (reply.exceptionDetails) throw new Error("The history area is unavailable.");
  return reply.result.value;
}

export async function armHistory(state) {
  const handles = await targets(state);
  if (!handles.length) throw new Error("The Crash page has no available frame.");
  await cancelPicker(state);
  const armed = await Promise.all(handles.map(async handle => {
    try {
      await evaluate(handle, "arm");
      return handle;
    } catch {
      return null;
    }
  }));
  state.historyPicker = armed.filter(Boolean);
  if (!state.historyPicker.length) throw new Error("Could not open the history picker.");
  if (state.stopping) {
    await cancelPicker(state);
    throw new Error("Capture stopped.");
  }
  state.pickingUntil = Date.now() + 23000;
  state.historyStatus = "Click the completed multiplier list on the page.";
}

export async function cancelPicker(state) {
  const handles = state.historyPicker ?? [];
  state.historyPicker = null;
  await Promise.all(handles.map(handle => evaluate(handle, "cancel").catch(() => {})));
}

async function collectSelection(state) {
  if (Date.now() >= state.pickingUntil) {
    await cancelPicker(state);
    state.historyStatus = "History selection timed out.";
    return;
  }
  for (const handle of state.historyPicker) {
    const selection = await evaluate(handle, "selection").catch(() => null);
    if (!selection) continue;
    if (selection.descend) {
      if (state.historyPicker.some(other => other !== handle && other.key === selection.descend)) {
        await evaluate(handle, "cancel").catch(() => {});
      }
      return;
    }
    await cancelPicker(state);
    if (selection.cancelled) {
      state.historyStatus = "History selection canceled.";
      return;
    }
    state.history = {key: handle.key, selector: selection.selector, order: state.history?.order ?? "auto"};
    state.historyHandle = handle;
    state.historyBaseline = selection.values;
    state.roundMode = "history";
    state.chartSegment = crypto.randomUUID();
    await chrome.storage.local.set({history: state.history});
    state.historyStatus = "Watching " + selection.values.length + " visible results.";
    return;
  }
}

async function visibleHistory(state) {
  if (state.historyHandle) {
    try {
      const current = await evaluate(state.historyHandle, "read", state.history.selector);
      if (current.length >= 3) return current;
    } catch {
      // Navigation can invalidate an isolated context.
    }
    state.historyHandle = null;
    state.historyBaseline = null;
  }

  const matches = [];
  for (const handle of await targets(state, state.history.key)) {
    const values = await evaluate(handle, "read", state.history.selector).catch(() => []);
    if (values.length >= 3) matches.push({handle, values});
  }
  if (matches.length !== 1) return [];
  state.historyHandle = matches[0].handle;
  return matches[0].values;
}

export async function testHistory(state) {
  if (!state.history) throw new Error("Pick the completed multiplier list first.");
  const values = await visibleHistory(state);
  if (!values.length) throw new Error("The saved list is missing. Select the completed list again.");
  return {values: values.slice(0, 8).map(item => item.value)};
}

export async function setHistoryOrder(state, order) {
  if (!state.history || !ORDERS.has(order)) throw new Error("Pick the completed list first.");
  state.history.order = order;
  state.historyBaseline = null;
  await chrome.storage.local.set({history: state.history});
}

export async function sampleHistory(state, request) {
  if (state.historyBusy || state.stopping) return;
  if (!state.historyPicker && state.roundMode !== "history" && !state.historyPending.length) return;
  state.historyBusy = true;
  try {
    if (state.historyPicker) {
      await collectSelection(state);
    } else if (!state.feedRounds && state.roundMode === "history" && state.history) {
      const values = await visibleHistory(state);
      if (state.stopping || state.feedRounds || state.roundMode !== "history") return;
      if (values.length) {
        const next = state.historyBaseline && historyChanges(state.historyBaseline, values, state.history.order);
        if (next?.length && next.length <= 32 && state.historyPending.length + next.length <= 128) {
          state.historyPending.push(...next.map(({value}) => ({id: crypto.randomUUID(), multiplier: value})));
        }
        state.historyBaseline = values;
        state.historyStatus = "Watching " + values.length + " visible results.";
      } else {
        state.historyStatus = "Waiting for the selected history list.";
      }
    }
    if (!state.stopping && state.historyPending.length) {
      const rounds = state.historyPending.slice(0, 32);
      const accepted = await request(state, "/history", rounds);
      if (accepted) {
        state.historyPending.splice(0, rounds.length);
        state.historyCount += rounds.length;
        state.historyLast = rounds.at(-1).multiplier;
      } else {
        state.historyStatus = "Desktop has not accepted the pending rounds. Check that N_CRASH is up to date.";
      }
    }
  } catch {
    state.historyStatus = "History capture is waiting for the page or desktop.";
  } finally {
    state.historyBusy = false;
  }
}
