/* Tiny SVG chart kit (no dependencies). Follows the dataviz method:
   - categorical hues in fixed order, max 4 series + "Other" (dashed neutral), colour follows the entity;
   - one y-axis, recessive grid, 2px lines, 4px rounded bar ends anchored to the baseline;
   - hover layer by default (crosshair + tooltip on lines, per-bar tooltip on bars);
   - legend for >= 2 series, a table view for every chart. */
const Charts = (() => {
  const SERIES = { light: ["#257de0", "#f47230", "#00b894", "#f2a600"], dark: ["#338ced", "#e76624", "#00a888", "#d28e05"] };
  const OTHER = "#8a949c";
  const NS = "http://www.w3.org/2000/svg";
  const mode = () => (document.body.classList.contains("night") ? "dark" : "light");
  const colorMap = new Map(); // entity -> slot (stable across refreshes)
  function colorFor(name) {
    if (name === "Other") return OTHER;
    if (!colorMap.has(name)) colorMap.set(name, colorMap.size % 4);
    return SERIES[mode()][colorMap.get(name)];
  }
  const el = (tag, attrs = {}, parent) => {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    if (parent) parent.appendChild(n);
    return n;
  };
  const fmt = (v, unit = "") => {
    v = v == null || v === "" ? null : Number(v);
    if (v == null || !Number.isFinite(v)) return "–";
    const a = Math.abs(v);
    const s = a >= 1e6 ? (v / 1e6).toFixed(1) + "M" : a >= 1e4 ? (v / 1e3).toFixed(1) + "k" : a >= 100 ? Math.round(v).toString() : a >= 10 ? v.toFixed(1) : (+v.toFixed(2)).toString();
    return s + unit;
  };
  const niceMax = (m) => {
    if (m <= 0) return 1;
    const p = Math.pow(10, Math.floor(Math.log10(m)));
    for (const k of [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (k * p >= m) return k * p;
    return 10 * p;
  };
  const hhmm = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

  function tableView(host, head, rows) {
    const wrap = document.createElement("div");
    wrap.className = "viz-table hidden scroll";
    wrap.innerHTML = `<table class="t"><thead><tr>${head.map((h, i) => `<th class="${i ? "num" : ""}">${h}</th>`).join("")}</tr></thead><tbody>${rows
      .map((r) => `<tr>${r.map((c, i) => `<td class="${i ? "num" : ""}">${c}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
    const btn = document.createElement("button");
    btn.className = "btn ghost sm tbl-toggle";
    btn.textContent = "Show table";
    btn.onclick = () => { wrap.classList.toggle("hidden"); btn.textContent = wrap.classList.contains("hidden") ? "Show table" : "Hide table"; };
    host.append(btn, wrap);
  }

  /* data: {start, bucket_s, series: {name: [values]}} */
  function line(host, data, { unit = "", height = 190, top = 4, title = "" } = {}) {
    if (!host) return; // view was replaced while data loaded
    host.innerHTML = "";
    host.classList.add("viz");
    let entries = Object.entries(data.series || {}).filter(([, v]) => v.some((x) => x));
    if (!entries.length) { host.innerHTML = `<div class="empty">No data in this window yet</div>`; return; }
    entries.sort((a, b) => b[1].reduce((s, x) => s + x, 0) - a[1].reduce((s, x) => s + x, 0));
    if (entries.length > top + 1) {
      const rest = entries.slice(top);
      const other = rest[0][1].map((_, i) => rest.reduce((s, [, v]) => s + (v[i] || 0), 0));
      entries = [...entries.slice(0, top), ["Other", other]];
    }
    const n = entries[0][1].length;
    const W = Math.max(320, host.clientWidth || 600), H = height, L = 40, R = 12, T = 10, B = 22;
    const max = niceMax(Math.max(...entries.flatMap(([, v]) => v)));
    const x = (i) => L + (i / Math.max(1, n - 1)) * (W - L - R);
    const y = (v) => T + (1 - v / max) * (H - T - B);
    if (entries.length > 1) {
      const lg = document.createElement("div");
      lg.className = "legend";
      lg.innerHTML = entries.map(([k]) => `<span><i class="sw ${k === "Other" ? "dash" : ""}" style="background:${colorFor(k)};color:${colorFor(k)}"></i>${k}</span>`).join("");
      host.appendChild(lg);
    }
    const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": title || "time series" }, host);
    for (let k = 0; k <= 4; k++) {
      const v = (max * k) / 4;
      el("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), class: "grid-l", "stroke-dasharray": k ? "2 4" : "" }, svg);
      el("text", { x: L - 6, y: y(v) + 3, "text-anchor": "end", class: "axis-t" }, svg).textContent = fmt(v, unit);
    }
    for (let k = 0; k < 5; k++) {
      const i = Math.round((k / 4) * (n - 1));
      el("text", { x: x(i), y: H - 6, "text-anchor": k === 0 ? "start" : k === 4 ? "end" : "middle", class: "axis-t" }, svg).textContent = hhmm(data.start + i * data.bucket_s);
    }
    if (entries.length === 1) { // one series: a soft area under the line (same hue, no extra encoding)
      const [k, v] = entries[0], gid = "g" + Math.random().toString(36).slice(2, 8);
      const g = el("linearGradient", { id: gid, x1: 0, x2: 0, y1: 0, y2: 1 }, el("defs", {}, svg));
      el("stop", { offset: "0%", "stop-color": colorFor(k), "stop-opacity": .22 }, g);
      el("stop", { offset: "100%", "stop-color": colorFor(k), "stop-opacity": 0 }, g);
      el("path", { d: v.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p).toFixed(1)}`).join("") + `L${x(n - 1)},${y(0)}L${x(0)},${y(0)}Z`, fill: `url(#${gid})` }, svg);
    }
    for (const [k, v] of entries) {
      el("path", { d: v.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p).toFixed(1)}`).join(""), fill: "none", stroke: colorFor(k), "stroke-width": 2,
        "stroke-linejoin": "round", "stroke-dasharray": k === "Other" ? "4 3" : "" }, svg);
    }
    const cross = el("line", { y1: T, y2: H - B, stroke: "currentColor", "stroke-opacity": .35, visibility: "hidden" }, svg);
    const dots = entries.map(([k]) => el("circle", { r: 4, fill: colorFor(k), stroke: "var(--card)", "stroke-width": 2, visibility: "hidden" }, svg));
    const tip = document.createElement("div");
    tip.className = "viz-tip hidden";
    host.appendChild(tip);
    const hit = el("rect", { x: L, y: T, width: W - L - R, height: H - T - B, fill: "transparent" }, svg);
    hit.addEventListener("mousemove", (ev) => {
      const r = svg.getBoundingClientRect();
      const px = ((ev.clientX - r.left) / r.width) * W;
      const i = Math.max(0, Math.min(n - 1, Math.round(((px - L) / (W - L - R)) * (n - 1))));
      cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
      entries.forEach(([, v], j) => { dots[j].setAttribute("cx", x(i)); dots[j].setAttribute("cy", y(v[i])); dots[j].setAttribute("visibility", "visible"); });
      tip.innerHTML = `<div class="h">${hhmm(data.start + i * data.bucket_s)}</div>` + entries.map(([k, v]) =>
        `<div class="r"><i class="sw" style="background:${colorFor(k)}"></i>${k}<b>${fmt(v[i], unit)}</b></div>`).join("");
      tip.classList.remove("hidden");
      const left = (x(i) / W) * r.width;
      tip.style.left = Math.min(left + 12, r.width - tip.offsetWidth - 4) + "px";
      tip.style.top = (entries.length > 1 ? 26 : 0) + 4 + "px";
    });
    hit.addEventListener("mouseleave", () => { tip.classList.add("hidden"); cross.setAttribute("visibility", "hidden"); dots.forEach((d) => d.setAttribute("visibility", "hidden")); });
    const rows = entries[0][1].map((_, i) => [hhmm(data.start + i * data.bucket_s), ...entries.map(([, v]) => fmt(v[i], unit))]).filter((r) => r.slice(1).some((c) => c !== "0"));
    tableView(host, ["time", ...entries.map(([k]) => k)], rows);
  }

  /* items: [{label, value, sub?, status?}] horizontal bars, single hue (magnitude) */
  function bars(host, items, { unit = "", max = null, color = null, title = "", target = null } = {}) {
    if (!host) return;
    items = items.map((d) => ({ ...d, value: Number(d.value) })).filter((d) => Number.isFinite(d.value));
    host.innerHTML = "";
    host.classList.add("viz");
    if (!items.length) { host.innerHTML = `<div class="empty">No data yet</div>`; return; }
    const W = Math.max(300, host.clientWidth || 500), rowH = 26, LBL = Math.min(170, W * 0.38), R = 56, H = items.length * rowH + 6;
    const mx = max ?? niceMax(Math.max(...items.map((d) => d.value), target || 0));
    const xs = (v) => (Math.max(0, v) / mx) * (W - LBL - R);
    const fill = color || SERIES[mode()][0];
    const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": title || "bar chart" }, host);
    const tip = document.createElement("div");
    tip.className = "viz-tip hidden";
    host.appendChild(tip);
    items.forEach((d, i) => {
      const yy = i * rowH + 4;
      el("text", { x: LBL - 8, y: yy + 13, "text-anchor": "end", class: "lbl-t" }, svg).textContent = d.label.length > 26 ? d.label.slice(0, 25) + "…" : d.label;
      el("rect", { x: LBL, y: yy + 3, width: W - LBL - R, height: 14, rx: 4, fill: "currentColor", "fill-opacity": .05 }, svg);
      const w = xs(d.value);
      if (w > 0) el("path", { d: `M${LBL},${yy + 3}h${Math.max(0, w - 4)}a4,4 0 0 1 4,4v6a4,4 0 0 1 -4,4h-${Math.max(0, w - 4)}z`, fill: d.color || fill }, svg);
      el("text", { x: LBL + w + 6, y: yy + 14, class: "val-t" }, svg).textContent = fmt(d.value, unit);
      const hit = el("rect", { x: 0, y: yy, width: W, height: rowH, fill: "transparent" }, svg);
      hit.addEventListener("mousemove", (ev) => {
        const r = svg.getBoundingClientRect();
        tip.innerHTML = `<div class="h">${d.label}</div><div class="r">value<b>${fmt(d.value, unit)}</b></div>${d.sub ? `<div class="r">${d.sub}</div>` : ""}`;
        tip.classList.remove("hidden");
        tip.style.left = Math.min(ev.clientX - r.left + 12, r.width - tip.offsetWidth - 4) + "px";
        tip.style.top = ((yy + rowH) / H) * r.height + "px";
      });
      hit.addEventListener("mouseleave", () => tip.classList.add("hidden"));
    });
    if (target != null) {
      const tx = LBL + xs(target);
      el("line", { x1: tx, x2: tx, y1: 0, y2: H, stroke: "currentColor", "stroke-opacity": .5, "stroke-dasharray": "3 3" }, svg);
    }
    tableView(host, [title || "item", "value"], items.map((d) => [d.label, fmt(d.value, unit)]));
  }

  return { line, bars, fmt, colorFor };
})();
