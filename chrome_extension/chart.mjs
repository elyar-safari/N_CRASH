import {gameUrl} from "./telemetry.mjs";

async function viewport(state) {
  const tree = await chrome.debugger.sendCommand(state.tab, "Page.getFrameTree");
  if (!gameUrl(tree.frameTree.frame.url)) throw new Error("Open the Crash page.");
  const {cssVisualViewport: size} = await chrome.debugger.sendCommand(state.tab, "Page.getLayoutMetrics");
  const {pageX, pageY, clientWidth, clientHeight, scale, zoom} = size;
  return {pageX, pageY, clientWidth, clientHeight, scale, zoom};
}

function sameViewport(current, saved) {
  return current && saved && Object.keys(current).every(key =>
    current[key] === saved[key] ||
    (Number.isFinite(current[key]) && Math.abs(current[key] - saved[key]) < 1)
  );
}

async function screenshot(state, clip, format) {
  const {data} = await chrome.debugger.sendCommand(state.tab, "Page.captureScreenshot", {
    format, clip, captureBeyondViewport: false
  });
  return data;
}

export async function previewChart(state) {
  const view = await viewport(state);
  const scale = Math.min(1, 640 / view.clientWidth, 410 / view.clientHeight);
  const data = await screenshot(state, {
    x: view.pageX, y: view.pageY, width: view.clientWidth, height: view.clientHeight, scale
  }, "jpeg");
  state.previewView = view;
  return {image: "data:image/jpeg;base64," + data};
}

export async function selectChart(state, rectangle) {
  const view = state.previewView;
  if (!rectangle || !sameViewport(await viewport(state), view)) {
    throw new Error("The page moved. Reopen the chart preview.");
  }
  const {x, y, width, height} = rectangle;
  if (![x, y, width, height].every(Number.isFinite) || x < 0 || y < 0 ||
      width <= 0 || height <= 0 || x + width > 1.001 || y + height > 1.001 ||
      width * view.clientWidth > 460 || height * view.clientHeight > 155 ||
      width * view.clientWidth < 45 || height * view.clientHeight < 23) {
    throw new Error("Drag a tight box around only the large multiplier. Leave room for more digits.");
  }
  const clip = {
    x: Math.floor(view.pageX + x * view.clientWidth),
    y: Math.floor(view.pageY + y * view.clientHeight),
    width: Math.floor(width * view.clientWidth),
    height: Math.floor(height * view.clientHeight),
    scale: 1
  };
  const chart = {view, clip};
  state.roundMode = "chart";
  await chrome.storage.local.set({chart});
  state.chart = chart;
  state.chartSegment = crypto.randomUUID();
  state.chartStatus = "Chart selected. Waiting for a completed round.";
  return {};
}

export async function sampleChart(state, request) {
  if (state.feedRounds || state.roundMode !== "chart" || state.historyPicker || !state.chart || state.chartBusy || state.stopping) return;
  const chart = state.chart;
  const segment = state.chartSegment;
  state.chartBusy = true;
  try {
    if (!sameViewport(await viewport(state), chart.view)) {
      state.chartStatus = "Chart paused. Restore the previous zoom and scroll position, or select it again.";
      return;
    }
    const png = await screenshot(state, chart.clip, "png");
    if (state.stopping || state.feedRounds || state.roundMode !== "chart" || state.chart !== chart || state.chartSegment !== segment) return;
    if (!await request(state, "/chart", {segment, png})) {
      state.chartStatus = "Desktop chart reader unavailable. Check the desktop status.";
      return;
    }
    state.chartStatus = "Chart sampling is active.";
  } catch {
    state.chartStatus = "Chart preview temporarily unavailable.";
  } finally {
    state.chartBusy = false;
  }
}
