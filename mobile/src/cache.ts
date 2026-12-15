const DAY = 86400_000;
const MAX_ENTRIES = 20;
const MAX_BYTES = 192_000;
const TOTAL_BYTES = 1_000_000;
const VIEW_SCHEMA_VERSION = 1;

type Entry = { key: string; owner: string; saved: number; json: string; bytes?: number; schema?: number };
const encoder = new TextEncoder();
const open = () => new Promise<IDBDatabase>((resolve, reject) => {
  const request = indexedDB.open('n-crash-view-cache', 1);
  request.onupgradeneeded = () => request.result.createObjectStore('views', {keyPath: 'key'});
  request.onsuccess = () => resolve(request.result);
  request.onerror = () => reject(request.error);
});

async function transaction<T>(mode: IDBTransactionMode, run: (store: IDBObjectStore) => IDBRequest<T>) {
  const database = await open();
  try {
    return await new Promise<T>((resolve, reject) => {
      const tx = database.transaction('views', mode);
      const request = run(tx.objectStore('views'));
      tx.oncomplete = () => resolve(request.result);
      tx.onabort = () => reject(tx.error);
    });
  } finally {
    database.close();
  }
}

export function rememberedDevice() {
  try {
    const record = JSON.parse(localStorage.getItem('ncrash-device') || 'null');
    return record && typeof record.id === 'string' && record.expires * 1000 > Date.now() ? record.id as string : null;
  } catch {
    return null;
  }
}

export function rememberDevice(device: {id: string; expires: number}) {
  try { localStorage.setItem('ncrash-device', JSON.stringify(device)); } catch { /* optional storage */ }
}

export async function clearCache() {
  try { localStorage.removeItem('ncrash-device'); } catch { /* optional storage */ }
  await transaction('readwrite', store => store.clear()).catch(() => undefined);
}

function currentEntry(entry: Entry, owner: string, now: number) {
  const age = now - entry.saved;
  // Earlier builds wrote the same response schema without an explicit version.
  return (entry.schema ?? 1) === VIEW_SCHEMA_VERSION && entry.owner === owner
    && age >= 0 && age <= DAY;
}

export async function readView<T>(key: string, owner: string) {
  const entry: Entry | undefined = await transaction('readonly', store => store.get(key));
  if (!entry || !currentEntry(entry, owner, Date.now()) || encoder.encode(entry.json).byteLength > MAX_BYTES) return null;
  return {data: JSON.parse(entry.json) as T, saved: entry.saved};
}

export async function writeView(key: string, owner: string, value: unknown) {
  if (rememberedDevice() !== owner) return;
  const json = JSON.stringify(value);
  const bytes = encoder.encode(json).byteLength;
  if (bytes > MAX_BYTES) return;
  await transaction('readwrite', store => {
    const now = Date.now();
    const put = store.put({key, owner, json, bytes, saved: now, schema: VIEW_SCHEMA_VERSION} satisfies Entry);
    const all = store.getAll();
    all.onsuccess = () => {
      const rows = (all.result as Entry[]).sort((a, b) => b.saved - a.saved);
      let total = 0;
      let kept = 0;
      for (const row of rows) {
        const length = row.bytes ?? encoder.encode(row.json).byteLength;
        if (!currentEntry(row, owner, now) || length > MAX_BYTES || kept >= MAX_ENTRIES || total + length > TOTAL_BYTES) {
          store.delete(row.key);
        } else {
          total += length;
          kept += 1;
        }
      }
    };
    return put;
  });
}
