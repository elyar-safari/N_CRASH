export function gameUrl(value) {
  try {
    const url = new URL(value);
    if (url.origin === "https://ca.1xbet.com" && !url.username && !url.password &&
        /^\/(?:tr|en|fr)\/games\/crash\/?$/.test(url.pathname)) {
      return url.origin + url.pathname.replace(/\/$/, "");
    }
  } catch {
    return null;
  }
  return null;
}

export function endpointOrigin(value, protocols) {
  try {
    const url = new URL(value);
    return protocols.includes(url.protocol) ? url.protocol + "//" + url.hostname : null;
  } catch {
    return null;
  }
}

function roundFields(record) {
  const fields = {};
  if (Number.isSafeInteger(record?.l) && record.l > 0) fields.l = record.l;
  if (Number.isFinite(record?.f) && record.f >= 1 && record.f < 1e7) fields.f = record.f;
  if (Number.isSafeInteger(record?.ts) && record.ts > 0) fields.ts = record.ts;
  return fields;
}

export function summarize(payload) {
  if (typeof payload !== "string" || payload.length > 128000) return [];
  const result = [];
  for (const record of payload.split("\x1e", 20)) {
    if (!record) continue;
    try {
      const value = JSON.parse(record);
      if (value?.type !== 1 || typeof value.target !== "string" ||
          !/^[A-Za-z][A-Za-z0-9_.-]{0,47}$/.test(value.target)) continue;
      const summary = {target: value.target};
      const first = Array.isArray(value.arguments) ? value.arguments[0] : null;
      if (value.target === "OnBets" && first) {
        for (const field of ["bid", "n"]) {
          if (typeof first[field] === "number" && first[field] >= 0 && first[field] <= 1e15) {
            summary[field] = first[field];
          }
        }
      }
      if (["OnStage", "OnStart", "OnCrash"].includes(value.target)) {
        const {l, f, ts} = roundFields(first);
        if (l !== undefined) summary.l = l;
        if (ts !== undefined) summary.ts = ts;
        if (value.target === "OnCrash" && f !== undefined) summary.f = f;
      }
      if (value.target === "OnRegistration" && Array.isArray(first?.fs)) {
        summary.fs = first.fs.slice(0, 32).flatMap(row => {
          const {l, f} = roundFields(row);
          return l !== undefined && f !== undefined ? [{l, f}] : [];
        });
      }
      result.push(summary);
    } catch {
      // Opaque and malformed records still contribute a frame count.
    }
  }
  return result;
}
