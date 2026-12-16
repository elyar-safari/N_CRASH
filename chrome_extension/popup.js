import {gameUrl} from "./telemetry.mjs";

const form = document.querySelector("#pairing");
const code = document.querySelector("#code");
const start = document.querySelector("#start");
const resume = document.querySelector("#resume");
const stop = document.querySelector("#stop");
const status = document.querySelector("#status");
const chart = document.querySelector("#chart");
const roundPanel = document.querySelector("#rounds");
const order = document.querySelector("#history-order");
const reload = document.querySelector("#reload-tab");
const separateWindow = document.querySelector("#separate-window");
const historyStatus = document.querySelector("#history-status");
const testResult = document.querySelector("#history-test-result");
const feedTotals = document.querySelector("#feed-totals");
const feedCount = document.querySelector("#feed-count");
const feedLast = document.querySelector("#feed-last");
const historyCount = document.querySelector("#history-count");
const historyPending = document.querySelector("#history-pending");
const historyLast = document.querySelector("#history-last");
const picker = document.querySelector("#chart-picker");
const canvas = document.querySelector("#preview");
const cancel = document.querySelector("#cancel-chart");
const draw = canvas.getContext("2d");
const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
let preview;
let anchor;
function showState(current) {
  const eligible = Boolean(gameUrl(tab.url));
  form.hidden = (current.paired && !(current.connection === "failed" && !current.running)) || current.otherTab || !eligible;
  resume.hidden = !current.paired || current.running || current.otherTab || !eligible;
  stop.hidden = !current.running && !(current.paired && current.autoResume);
  roundPanel.hidden = !current.running;
  const states = {
    connected: "Connected. The desktop verified a capture heartbeat.",
    waiting_feed: "Waiting for feed. The desktop verified the Chrome relay.",
    incomplete: "Connected to the desktop. Capture has unresolved delivery gaps.",
    reconnecting: "Reconnecting. The saved browser credential will be retried automatically.",
    waiting_tab: current.autoResume ? "Waiting for browser tab. Select a Crash tab if more than one is open."
      : "Waiting for browser tab. Capture is paused.",
    unavailable: "Pairing required. Start the desktop relay to pair this browser.",
    expired: "Authentication expired. Generate a new code in N_CRASH.",
    revoked: "Pairing revoked or no longer recognized. Use a new code from N_CRASH.",
    failed: "Connection failed. Check the desktop relay and close DevTools if it is attached to this tab."
  };
  status.textContent = current.otherTab ? "Capture is assigned to another Crash tab."
    : (!eligible && !current.paired ? "Open the Canadian 1xBet Crash tab first."
      : states[current.connection] ?? "Waiting for N_CRASH.");
  if (current.lastSeen) status.textContent += " Last verified " + new Date(current.lastSeen).toLocaleTimeString() + ".";
  if (current.running) showRoundState(current);
}

function roundStatus(current) {
  if (current.mode === "chart") return current.chartStatus;
  if (current.mode !== "feed") return current.historyStatus;
  if (current.gameSocketClosed) return "The game connection closed. Waiting for 1xBet to reconnect.";
  if (current.feedQuiet) return "The game feed has gone quiet.";
  if (current.feedCount) return "Receiving completed rounds from the game feed.";
  if (current.feedRounds) return "Game feed detected. Sending results to N_CRASH.";
  return "Waiting for game feed results. Refresh the Crash tab after pairing.";
}

function showRoundState(current) {
  historyStatus.textContent = roundStatus(current);
  reload.hidden = current.reconnecting || current.mode !== "feed"
    || (current.feedRounds && !current.feedQuiet && !current.gameSocketClosed);
  feedTotals.hidden = current.mode !== "feed";
  feedCount.textContent = current.feedCount ?? 0;
  feedLast.textContent = current.feedLast == null ? "—" : current.feedLast.toFixed(2) + "x";
  order.disabled = !current.order;
  order.value = current.order ?? "auto";
  historyCount.textContent = current.count ?? 0;
  historyPending.textContent = current.pending ?? 0;
  historyLast.textContent = current.last == null ? "—" : current.last.toFixed(2) + "x";
}

async function send(action, parameters = {}) {
  const result = await chrome.runtime.sendMessage({action, tabId: tab.id, ...parameters});
  if (!result?.ok) throw new Error(result?.error ?? "Capture unavailable.");
  return result;
}

function closePicker() {
  picker.hidden = true;
  document.body.classList.remove("wide");
  preview = null;
  anchor = null;
  draw.clearRect(0, 0, canvas.width, canvas.height);
}

function coordinates(event) {
  const box = canvas.getBoundingClientRect();
  const clamp = value => Math.max(0, Math.min(1, value));
  return [clamp((event.clientX - box.left) / box.width), clamp((event.clientY - box.top) / box.height)];
}

function rectangle(from, to) {
  return {x: Math.min(from[0], to[0]), y: Math.min(from[1], to[1]),
    width: Math.abs(from[0] - to[0]), height: Math.abs(from[1] - to[1])};
}

if (tab?.id !== undefined) {
  let working = false;
  async function refresh() {
    try {
      const current = await chrome.runtime.sendMessage({action: "status", tabId: tab.id});
      if (current && !working) showState(current);
    } catch {
      status.textContent = "Extension unavailable. Reload N_CRASH Tab Capture in Chrome.";
    }
  }
  void refresh();
  setInterval(refresh, 750);
  resume.addEventListener("click", async () => {
    working = resume.disabled = true;
    try {
      await send("resume");
      working = false;
      await refresh();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      working = resume.disabled = false;
    }
  });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    working = start.disabled = true;
    status.textContent = "Connecting…";
    try {
      await send("start", {code: code.value});
      code.value = "";
      working = false;
      await refresh();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      working = start.disabled = false;
    }
  });
  start.disabled = false;
  document.querySelector("#history-pick").addEventListener("click", async event => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      await send("history-pick");
      window.close();
    } catch (error) {
      testResult.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
  document.querySelector("#history-test").addEventListener("click", async () => {
    try {
      const result = await send("history-test");
      testResult.textContent = "Visible: " + result.values.map(value => value.toFixed(2) + "x").join(" · ");
    } catch (error) {
      testResult.textContent = error.message;
    }
  });
  order.addEventListener("change", async () => {
    try {
      await send("history-order", {order: order.value});
      testResult.textContent = "";
    } catch (error) {
      testResult.textContent = error.message;
    }
  });
  chart.addEventListener("click", async () => {
    chart.disabled = true;
    try {
      const result = await send("chart-preview");
      const picture = new Image();
      picture.src = result.image;
      await picture.decode();
      preview = picture;
      canvas.width = picture.naturalWidth;
      canvas.height = picture.naturalHeight;
      draw.drawImage(picture, 0, 0);
      document.body.classList.add("wide");
      picker.hidden = false;
    } catch (error) {
      status.textContent = error.message;
    } finally {
      chart.disabled = false;
    }
  });
  canvas.addEventListener("pointerdown", event => {
    if (!preview) return;
    canvas.setPointerCapture(event.pointerId);
    anchor = coordinates(event);
  });
  canvas.addEventListener("pointermove", event => {
    if (!anchor || !preview) return;
    const rect = rectangle(anchor, coordinates(event));
    draw.drawImage(preview, 0, 0);
    draw.strokeStyle = "#62ead5";
    draw.lineWidth = 2;
    draw.strokeRect(rect.x * canvas.width, rect.y * canvas.height,
      rect.width * canvas.width, rect.height * canvas.height);
  });
  canvas.addEventListener("pointerup", async event => {
    if (!anchor || !preview) return;
    const selection = rectangle(anchor, coordinates(event));
    anchor = null;
    try {
      await send("chart-select", {rectangle: selection});
      closePicker();
      await refresh();
    } catch (error) {
      status.textContent = error.message;
    }
  });
  canvas.addEventListener("pointercancel", () => { anchor = null; });
  cancel.addEventListener("click", closePicker);
  separateWindow.addEventListener("click", async () => {
    separateWindow.disabled = true;
    try {
      await send("separate-window");
      window.close();
    } catch (error) {
      status.textContent = error.message;
      separateWindow.disabled = false;
    }
  });
  reload.addEventListener("click", async () => {
    reload.disabled = true;
    try {
      await send("reload-tab");
      status.textContent = "Crash tab reloaded. Watching for the game feed.";
    } catch (error) {
      status.textContent = error.message;
    } finally {
      reload.disabled = false;
    }
  });
  stop.addEventListener("click", async () => {
    stop.disabled = true;
    try {
      await send("stop");
      closePicker();
      await refresh();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      stop.disabled = false;
    }
  });
} else {
  form.hidden = true;
  status.textContent = "Open the Crash tab first.";
}
