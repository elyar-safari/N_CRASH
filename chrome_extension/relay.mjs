const TEXT = new TextEncoder();
const HEX = /^[0-9a-f]{32}$/;

export const pairingKey = "browserPairingV2";
export const randomId = () => crypto.randomUUID().replaceAll("-", "");
export const accepted = status => status >= 200 && status < 300;
const hex = bytes => Array.from(new Uint8Array(bytes), n => n.toString(16).padStart(2, "0")).join("");
const unhex = value => Uint8Array.from(value.match(/../g), n => parseInt(n, 16));

async function mac(key, ...fields) {
  const material = await crypto.subtle.importKey("raw", key, {name: "HMAC", hash: "SHA-256"}, false, ["sign"]);
  return hex(await crypto.subtle.sign("HMAC", material, TEXT.encode(fields.join("\n"))));
}

export function savedPairing(value) {
  return value && Number.isInteger(value.port) && value.port > 0 && value.port < 65536 &&
    HEX.test(value.client) && /^[0-9a-f]{64}$/.test(value.key) &&
    typeof value.enabled === "boolean" ? value : null;
}

export function retryDelay(attempt, random = Math.random) {
  return Math.round(Math.min(30000, 1000 * 2 ** Math.min(attempt, 5)) * (0.75 + 0.25 * random()));
}

export async function enrollment(code) {
  const match = /^(\d{1,5}):([A-Za-z0-9_-]{32})$/.exec(code.trim());
  const port = Number(match?.[1]);
  if (!(port > 0 && port < 65536)) throw new Error("Paste the current one-time code from N_CRASH.");
  const client = randomId();
  const nonce = randomId();
  const secret = TEXT.encode(match[2]);
  const key = await mac(secret, "credential", client, nonce);
  const proof = await mac(secret, "enroll", client, nonce);
  return {record: {port, client, key, enabled: true}, body: {client, nonce, proof}};
}

export class Relay {
  constructor(record) {
    this.record = record;
    this.key = unhex(record.key);
    this.abort = new AbortController();
    this.epoch = null;
    this.lastSeen = null;
  }

  close() {
    this.abort.abort();
  }

  async send(path, body, signal, headers = {}) {
    try {
      return await fetch("http://127.0.0.1:" + this.record.port + path, {
        method: "POST",
        headers: {"Content-Type": "application/json", "X-NCrash-Client": this.record.client, ...headers},
        body,
        cache: "no-store",
        credentials: "omit",
        redirect: "error",
        signal: AbortSignal.any([this.abort.signal, AbortSignal.timeout(8000), ...(signal ? [signal] : [])])
      });
    } catch {
      return null;
    }
  }

  async pair(body) {
    const reply = await this.send("/pair", JSON.stringify(body));
    if (!reply?.ok) return reply?.status ?? 0;
    const receipt = await reply.json().catch(() => null);
    return receipt?.proof === await mac(this.key, "paired", this.record.client, body.nonce) ? 200 : 498;
  }

  async hello(signal) {
    const nonce = randomId();
    const reply = await this.send("/hello", JSON.stringify({nonce}), signal);
    if (!reply || ![200, 403, 410].includes(reply.status)) return reply?.status ?? 0;
    const receipt = await reply.json().catch(() => null);
    const key = reply.status === 403 ? unhex(await mac(this.key, "status-only")) : this.key;
    if (!HEX.test(receipt?.epoch) ||
        receipt.proof !== await mac(key, "desktop", String(reply.status), this.record.client, nonce, receipt.epoch)) return 498;
    if (signal?.aborted || this.abort.signal.aborted) return 0;
    if (reply.ok) this.epoch = receipt.epoch;
    return reply.status;
  }

  async post(path, value, stream, {game = "", ack = "", signal} = {}) {
    if (!this.epoch) {
      const status = await this.hello(signal);
      if (!accepted(status)) return {status};
    }
    const epoch = this.epoch;
    const body = JSON.stringify(value);
    const stamp = String(Math.floor(Date.now() / 1000));
    const nonce = randomId();
    const digest = hex(await crypto.subtle.digest("SHA-256", TEXT.encode(body)));
    const macValue = await mac(this.key, "request", epoch, this.record.client, stream, stamp, nonce, path, digest, game, ack);
    const reply = await this.send(path, body, signal, {
      "Authorization": "NCrash " + [stamp, nonce, macValue].join("."),
      "X-NCrash-Stream": stream, "X-NCrash-Game": game, "X-NCrash-Ack": ack
    });
    if (signal?.aborted || this.abort.signal.aborted) return {status: 0};
    if (!reply || reply.status === 401) {
      if (this.epoch === epoch) this.epoch = null;
      return {status: 0};
    }
    if (reply.status === 403) {
      if (this.epoch === epoch) this.epoch = null;
      return {status: 498};
    }
    const id = reply.headers.get("X-NCrash-Command-Id") ?? "";
    const command = reply.headers.get("X-NCrash-Command") ?? "";
    const expected = await mac(this.key, "response", epoch, nonce, String(reply.status), id, command);
    if (signal?.aborted || this.abort.signal.aborted) return {status: 0};
    if (reply.headers.get("X-NCrash-Proof") !== expected) {
      if (this.epoch === epoch) this.epoch = null;
      return {status: 498};
    }
    if (reply.ok) this.lastSeen = Date.now();
    return {status: reply.status, id, command};
  }
}
