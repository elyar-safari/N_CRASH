// Only scoped telemetry is persisted. Pairing keys and debugger handles stay outside the delivery spool.
export const DELIVERY_KEY = "captureDeliveryV2";
export const LIMIT = 512;
const BYTE_LIMIT = 192 * 1024;
const SPOOL_LIMIT = 3 * 1024 * 1024;
const ENCODER = new TextEncoder();

export function enqueueDelivery(state, event) {
  const seq = ++state.generated;
  const bytes = ENCODER.encode(JSON.stringify({seq, event})).length + 1;
  state.queuedBytes ??= 0;
  if (state.queue.length >= LIMIT || bytes > BYTE_LIMIT || state.queuedBytes + bytes > SPOOL_LIMIT) {
    state.overflow = true;
    return false;
  }
  state.queue.push({seq, event, bytes});
  state.queuedBytes += bytes;
  return true;
}

export function nextDelivery(state) {
  let size = 0;
  const events = [];
  let consumed = 0;
  for (const item of state.queue.slice(0, 100)) {
    const length = item.bytes;
    if (size + length > BYTE_LIMIT && consumed) break;
    consumed += 1;
    if (length > BYTE_LIMIT) {
      state.overflow = true;
      continue;
    }
    size += length;
    events.push({seq: item.seq, event: item.event});
  }
  const through = consumed < state.queue.length ? state.queue[consumed - 1].seq : state.generated;
  return {consumed, body: {version: 2, ack: state.acked, through, events}};
}

export function acknowledge(state, {consumed, body}) {
  const removed = state.queue.splice(0, consumed);
  state.queuedBytes = (state.queuedBytes ?? 0) - removed.reduce((total, item) => total + item.bytes, 0);
  state.acked = body.through;
}

export function snapshotDelivery(state) {
  return {client: state.relay.record.client, stream: state.stream, url: state.url,
    generated: state.generated, acked: state.acked, queuedBytes: state.queuedBytes ?? 0,
    queue: state.queue.slice(), overflow: state.overflow};
}

export function validDelivery(value) {
  return value && /^[a-f0-9]{32}$/.test(value.client) && /^[a-f0-9]{32}$/.test(value.stream) &&
    Number.isSafeInteger(value.acked) && Number.isSafeInteger(value.generated) &&
    value.acked >= 0 && value.generated >= value.acked && Array.isArray(value.queue) &&
    value.queue.length <= LIMIT && value.queue.every((item, i) => item && item.event &&
      Number.isSafeInteger(item.seq) && item.seq > (value.queue[i - 1]?.seq ?? value.acked) &&
      item.seq <= value.generated && Number.isSafeInteger(item.bytes) &&
      item.bytes > 0 && item.bytes <= BYTE_LIMIT) &&
    value.queuedBytes === value.queue.reduce((total, item) => total + item.bytes, 0) &&
    value.queuedBytes <= SPOOL_LIMIT;
}
