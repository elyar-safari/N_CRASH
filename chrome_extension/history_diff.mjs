export function historyChanges(before, after, order = "auto") {
  if (before.length < 3 || after.length < 3) return [];
  const prior = new Map(before.map(item => [item.id, item.value]));
  const fresh = after.filter(item => !prior.has(item.id));
  const retained = after.filter(item => prior.get(item.id) === item.value);
  const follows = (first, second) => first.every((item, i) => item === second[i]);
  if (fresh.length > 0 && retained.length >= 2 &&
      fresh.length + retained.length === after.length) {
    const prefix = follows(fresh, after);
    const suffix = follows(fresh, after.slice(-fresh.length));
    const oldOrder = before.filter(item => retained.some(keep => keep.id === item.id));
    if (oldOrder.every((item, i) => item.id === retained[i].id)) {
      if (prefix && order !== "newest-last") return [...fresh].reverse();
      if (suffix && order !== "newest-first") return fresh;
    }
  }

  const previous = before.map(item => item.value);
  const visible = after.map(item => item.value);
  const matches = [];
  for (const direction of ["newest-first", "newest-last"]) {
    if (order !== "auto" && order !== direction) continue;
    const maximum = Math.min(previous.length, visible.length);
    for (let overlap = maximum; overlap >= 3; overlap--) {
      const old = direction === "newest-first" ? previous.slice(0, overlap) : previous.slice(-overlap);
      const next = direction === "newest-first" ? visible.slice(-overlap) : visible.slice(0, overlap);
      if (!follows(old, next)) continue;
      const added = direction === "newest-first"
        ? after.slice(0, visible.length - overlap).reverse() : after.slice(overlap);
      matches.push({overlap, added});
    }
  }
  if (!matches.length) return [];
  const longest = Math.max(...matches.map(match => match.overlap));
  const best = matches.filter(match => match.overlap === longest);
  const unique = new Set(best.map(match => match.added.map(item => item.id).join(",")));
  return unique.size === 1 ? best[0].added : [];
}
