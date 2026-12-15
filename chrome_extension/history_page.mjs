/* Serialized into an isolated world in the user-selected tab. */
export function historyPage(action, argument) {
  const key = "__nCrashHistory";
  if (!globalThis[key]) {
    let nextId = 0;
    const ids = new WeakMap();
    const visible = node => node.getClientRects().length && getComputedStyle(node).visibility === "visible";

    function items(node) {
      if (!node || node.closest("table, form, [role=table], [role=grid], [role=row]")) return [];
      const children = [...node.children].filter(visible);
      if (children.length < 3 || children.length > 120) return [];
      const values = [];
      for (const child of children) {
        const text = (child.innerText ?? child.textContent ?? "").trim();
        const match = /^(?:(\d{1,6}(?:[.,]\d{1,2})?)\s*[x×]|[x×]\s*(\d{1,6}(?:[.,]\d{1,2})?))$/i.exec(text);
        if (!match) return [];
        const value = Number((match[1] ?? match[2]).replace(",", "."));
        if (value < 1) return [];
        if (!ids.has(child)) ids.set(child, ++nextId);
        values.push({id: ids.get(child), value});
      }
      return values;
    }

    function find(node) {
      for (let i = 0; node && i < 7; ++i, node = node.parentElement) {
        const values = items(node);
        if (values.length) return {node, values};
      }
      return null;
    }

    function selector(node) {
      const parts = [];
      const unique = candidate => document.querySelectorAll(candidate).length === 1 &&
        document.querySelector(candidate) === node;
      for (let current = node; current && parts.length < 12; current = current.parentElement) {
        const name = CSS.escape(current.localName);
        if (/^[A-Za-z][\w-]{0,55}$/.test(current.id)) {
          const anchor = ["#" + CSS.escape(current.id), ...parts].join(" > ");
          if (unique(anchor)) return anchor;
        }
        const classes = [...current.classList].filter(value => /^[a-z][a-z_-]{2,39}$/i.test(value)).slice(0, 2);
        const hint = name + classes.map(value => "." + CSS.escape(value)).join("");
        const candidate = [hint, ...parts].join(" > ");
        if (unique(candidate)) return candidate;
        const siblings = current.parentElement
          ? [...current.parentElement.children].filter(child => child.localName === current.localName)
          : [current];
        parts.unshift(hint + ":nth-of-type(" + (siblings.indexOf(current) + 1) + ")");
        const exact = parts.join(" > ");
        if (unique(exact)) return exact;
      }
      return null;
    }

    const state = {items, selected: null, cancel: null};
    state.arm = () => {
      state.cancel?.();
      state.selected = null;
      const overlay = document.createElement("div");
      overlay.style.cssText =
        "position:fixed;inset:0;z-index:2147483647;cursor:crosshair;background:transparent";
      const text = document.createElement("div");
      text.style.cssText =
        "position:absolute;top:10px;left:50%;transform:translateX(-50%);color:white;background:#172333;" +
        "font:14px system-ui;padding:9px 14px;border:1px solid #62ead5;border-radius:6px;pointer-events:none;white-space:nowrap";
      text.textContent = "Select the completed multiplier list. Escape cancels.";
      const outline = document.createElement("div");
      outline.style.cssText =
        "position:fixed;pointer-events:none;display:none;border:2px solid #62ead5;background:#62ead522";
      overlay.append(outline, text);
      document.documentElement.append(overlay);

      const contain = event => {
        event.preventDefault();
        event.stopImmediatePropagation();
      };
      const under = event => {
        const elements = document.elementsFromPoint(event.clientX, event.clientY);
        const hit = elements.find(element => !overlay.contains(element));
        return find(hit);
      };
      overlay.addEventListener("pointermove", event => {
        const match = under(event);
        outline.style.display = match ? "block" : "none";
        if (!match) return;
        const rect = match.node.getBoundingClientRect();
        Object.assign(outline.style, {left: rect.left + "px", top: rect.top + "px",
          width: rect.width + "px", height: rect.height + "px"});
      });
      // Keep the selection click on the overlay, away from page controls.
      for (const name of ["pointerdown", "pointerup", "mousedown", "mouseup", "contextmenu", "dblclick"]) {
        overlay.addEventListener(name, contain);
      }
      overlay.addEventListener("click", event => {
        contain(event);
        const hit = document.elementsFromPoint(event.clientX, event.clientY)
          .find(element => !overlay.contains(element));
        const match = find(hit);
        const path = match && selector(match.node);
        if (!path) {
          if (hit?.localName === "iframe") {
            const url = new URL(hit.src, location.href);
            state.selected = {descend: url.origin + url.pathname};
            text.textContent = "Looking for the game frame…";
          } else {
            text.textContent = "Choose a list with at least three completed multipliers.";
          }
          return;
        }
        state.selected = {selector: path, values: match.values};
        state.cancel();
      });
      const escape = event => {
        if (event.key !== "Escape") return;
        contain(event);
        state.selected = {cancelled: true};
        state.cancel();
      };
      document.addEventListener("keydown", escape, true);
      const timeout = setTimeout(() => state.cancel(), 25000);
      state.cancel = () => {
        overlay.remove();
        document.removeEventListener("keydown", escape, true);
        clearTimeout(timeout);
        state.cancel = null;
      };
    };
    globalThis[key] = state;
  }

  const state = globalThis[key];
  if (action === "arm") state.arm();
  if (action === "cancel") state.cancel?.();
  if (action === "selection") {
    const result = state.selected;
    state.selected = null;
    return result;
  }
  if (action === "read") {
    const matches = document.querySelectorAll(argument);
    return matches.length === 1 ? state.items(matches[0]) : [];
  }
  return null;
}
