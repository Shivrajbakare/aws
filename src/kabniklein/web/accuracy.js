// Prediction accuracy dashboard. Every number on this tab comes from /api/accuracy, which scores
// real forecasts against real airport METAR reports. Nothing here is computed from made-up data:
// when there is not enough, the tab says so.
(() => {
"use strict";
const API = window.KN_API || "";
const $ = id => document.getElementById(id);
const NS = "http://www.w3.org/2000/svg";
const S = (tag, attrs = {}, ...kids) => { const n = document.createElementNS(NS, tag); for (const k in attrs) n.setAttribute(k, attrs[k]); n.append(...kids); return n; };
const E = (tag, props = {}, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids.filter(k => k != null && k !== false)); return n; };
const T = text => document.createTextNode(text);

const acc = { source: null, station: "all", from: "", to: "", data: null, event: "fog", cmModel: "B", svEvent: "fog", chartStation: null, win: 7, winEnd: null, showAllFails: false, seq: 0 };
const SOURCES = [["live", "Live archive"], ["backtest", "Backtest: past winters"], ["replay", "23 Dec 2025 replay"]];
const CLASS_COLOR = { dense: "var(--dense)", fog: "var(--fog)", poor: "var(--patchy)", clear: "var(--lower)" };
const CLASS_LABEL = { dense: "Dense fog (under 200 m)", fog: "Fog (200 m – 1 km)", poor: "Poor (1–2 km)", clear: "Clear (2 km or more)" };
const KIND = {
  missed_dense: "Missed dense fog", missed_fog: "Missed fog",
  false_alarm_dense: "False alarm: said dense fog", false_alarm_fog: "False alarm: said fog",
};

// ---------- formatting
const fmtInt = n => n == null ? "–" : Number(n).toLocaleString("en-IN");
const pct = x => x == null ? "–" : `${Math.round(x * 100)}%`;
const ci = c => c ? `${Math.round(c[0] * 100)}–${Math.round(c[1] * 100)}%` : "";
const km = m => m == null ? "–" : m >= 1000 ? `${(m / 1000).toFixed(m >= 9950 ? 0 : 1).replace(/\.0$/, "")} km` : `${Math.round(m)} m`;
// Headline intervals: night-block bootstrap from the API (fog hours are not independent, so the
// per-rate Wilson interval in r.ci95 is too narrow; it is only used, labelled, in breakdowns).
const unc = (d, m, e, k) => d.uncertainty && d.uncertainty.available && d.uncertainty[m] && d.uncertainty[m][e] ? d.uncertainty[m][e][k] : null;
const bootCi = (d, m, e, k) => { const u = unc(d, m, e, k); return u && u.ci95 ? u.ci95 : null; };
const ciNote = (d, m, e, k) => { const c = bootCi(d, m, e, k); return c ? `95% CI ${ci(c)}` : d.uncertainty && d.uncertainty.available === false ? "no interval: too few nights" : ""; };
const diffPts = x => x == null ? "–" : `${x > 0 ? "+" : x < 0 ? "−" : "±"}${Math.abs(Math.round(x * 100))} pts`;
const utcMs = s => Date.parse(s.length === 17 ? s.replace("Z", ":00Z") : s);
const IST_MS = 5.5 * 3.6e6;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const istDate = ms => { const d = new Date(ms + IST_MS); return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}`; };
const istShort = ms => { const d = new Date(ms + IST_MS); return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`; };
const istTime = ms => { const d = new Date(ms + IST_MS); const h = d.getUTCHours(), m = d.getUTCMinutes(); return `${h % 12 || 12}:${String(m).padStart(2, "0")} ${h < 12 ? "am" : "pm"}`; };
const istStamp = s => { const ms = utcMs(s); return `${istDate(ms)}, ${istTime(ms)} IST`; };
const stationName = id => (acc.data && acc.data.stations_meta[id] ? acc.data.stations_meta[id].city : id);
// Thresholds come from the API (the same ones the scoring used), never re-typed here.
const obsClass = m => {
  if (m == null || !acc.data) return null;
  const hit = acc.data.thresholds.observed_classes.find(([, lo, hi]) => m >= lo && (hi == null || m < hi));
  return hit ? hit[0] : null;
};

// ---------- shell
function build() {
  const root = $("accuracy");
  root.replaceChildren(
    E("p", { className: "lede" }, T("How accurate is Kab Niklein? We compare what the model said with what the airport visibility sensors at Delhi and Lucknow actually reported, hour by hour.")),
    E("div", { className: "acc-controls", id: "acc-controls" }),
    E("div", { id: "acc-status", role: "status" }),
    E("div", { id: "acc-body" }),
  );
  const c = $("acc-controls");
  const src = E("div", { className: "row" }, ...SOURCES.map(([k, label]) => {
    const b = E("button", { className: "pill", type: "button", textContent: label });
    b.dataset.src = k;
    b.onclick = () => { acc.source = k; acc.from = acc.to = ""; acc.winEnd = null; fetchReport(); };
    return b;
  }));
  const st = E("select", { id: "acc-station", ariaLabel: "Station" },
    E("option", { value: "all", textContent: "Both airports" }), E("option", { value: "VIDP", textContent: "Delhi (VIDP)" }), E("option", { value: "VILK", textContent: "Lucknow (VILK)" }));
  st.onchange = () => { acc.station = st.value; fetchReport(); };
  const from = E("input", { type: "date", id: "acc-from", ariaLabel: "From (IST date)" });
  const to = E("input", { type: "date", id: "acc-to", ariaLabel: "To (IST date)" });
  from.onchange = to.onchange = () => { acc.from = from.value; acc.to = to.value; acc.winEnd = null; fetchReport(); };
  const presets = E("div", { className: "row", id: "acc-presets" });
  c.append(
    E("div", { className: "grp" }, E("span", { textContent: "Data" }), src),
    E("div", { className: "grp" }, E("span", { textContent: "Airport" }), st),
    E("div", { className: "grp" }, E("span", { textContent: "Period (IST)" }), E("div", { className: "row" }, from, T("to"), to)),
    E("div", { className: "grp" }, E("span", { textContent: "Quick periods" }), presets),
  );
}

function syncControls() {
  document.querySelectorAll("#acc-controls [data-src]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.src === acc.source)));
  $("acc-station").value = acc.station;
  const d = acc.data, av = d && d.available;
  const from = $("acc-from"), to = $("acc-to");
  from.value = (d && d.requested && d.requested.from) || (av && !acc.from ? av.from : acc.from) || "";
  to.value = (d && d.requested && d.requested.to) || (av && !acc.to ? av.to : acc.to) || "";
  if (av) { from.min = to.min = av.from; from.max = to.max = av.to; } else { from.removeAttribute("min"); to.removeAttribute("min"); }
  const presets = $("acc-presets");
  const items = [["All", "", ""]];
  if (d && d.periods) for (const [a, b] of d.periods) items.push([`${MONTHS[+a.slice(5, 7) - 1]} ${a.slice(0, 4)} – ${MONTHS[+b.slice(5, 7) - 1]} ${b.slice(0, 4)}`, a, b]);
  if (d && d.source === "live") items.push(["Last 7 days", "", ""]);
  presets.replaceChildren(...items.map(([label, a, b]) => {
    const btn = E("button", { className: "pill", type: "button", textContent: label });
    btn.setAttribute("aria-pressed", String(acc.from === a && acc.to === b && label !== "Last 7 days"));
    btn.onclick = () => {
      if (label === "Last 7 days") { const t = new Date(Date.now() + IST_MS); const f = new Date(t - 6 * 864e5); acc.from = f.toISOString().slice(0, 10); acc.to = t.toISOString().slice(0, 10); }
      else { acc.from = a; acc.to = b; }
      acc.winEnd = null; fetchReport();
    };
    return btn;
  }));
}

async function fetchReport() {
  const mine = ++acc.seq;
  const q = new URLSearchParams({ source: acc.source, station: acc.station });
  if (acc.from) q.set("from", acc.from);
  if (acc.to) q.set("to", acc.to);
  history.replaceState(null, "", `?mode=accuracy&${q}`);
  document.querySelectorAll("#acc-controls [data-src]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.src === acc.source)));
  $("acc-status").textContent = "Scoring forecasts against airport reports…";
  $("acc-status").className = "";
  try {
    const res = await fetch(`${API}/api/accuracy?${q}`);
    const body = await res.json().catch(() => ({}));
    if (mine !== acc.seq) return;
    if (!res.ok) throw new Error(body.error || "The server didn't answer. Try again in a minute.");
    acc.data = body;
    $("acc-status").textContent = "";
    syncControls();
    render();
  } catch (e) {
    if (mine !== acc.seq) return;
    acc.data = null;
    syncControls();
    $("acc-body").replaceChildren();
    $("acc-status").className = "err";
    $("acc-status").textContent = `Couldn't load the accuracy report: ${e.message}`;
  }
}

// ---------- sections
function section(id, title, hint, ...kids) {
  return E("section", { className: "block", id }, E("h2", { textContent: title }), hint ? E("p", { className: "hint", textContent: hint }) : null, ...kids);
}

function sourceNote(d) {
  const BADGE = { live: ["Archived when made", "Forecasts saved at the time they were issued, scored afterwards."],
    backtest: ["Reconstructed after the fact", "Short-lead forecasts rebuilt from a historical API, not forecasts anyone saw at the time."],
    replay: ["Single-episode replay", "One fog episode: an illustration, not a measure of accuracy."] }[d.source] || null;
  const box = E("div", { className: "acc-source" }, E("b", { className: "t", textContent: d.label }),
    BADGE ? E("span", { className: `src-badge src-${d.source}`, title: BADGE[1], textContent: BADGE[0] }) : null);
  if (d.forecast_source) box.append(E("div", { textContent: `Forecasts: ${d.forecast_source}. Observations: ${d.observation_source}.` }));
  box.append(E("ul", {}, ...(d.caveats || []).map(c => E("li", { textContent: c })), E("li", { textContent: d.proxy_note })));
  const cov = d.coverage || {};
  if (d.period) {
    box.append(E("div", { className: "cov", textContent:
      `${fmtInt(cov.scored)} station-hours scored · ${istDate(utcMs(d.period[0]))} – ${istDate(utcMs(d.period[1]))} · ` +
      `${fmtInt(cov.no_observation)} hours had no usable airport report and are not counted` }));
    const ie = d.independent_events;
    if (ie) box.append(E("div", { className: "cov", textContent:
      `Those hours hold ${fmtInt(ie.fog.events)} separate fog spells and ${fmtInt(ie.dense.events)} dense-fog spells (consecutive foggy hours at one airport count once). ` +
      `Hours within a spell are not independent, so the spells, not the hours, set how sure we can be.` }));
    if (cov.model_versions) box.append(E("div", { className: "cov", textContent: `Model version: ${cov.model_versions.join(", ")}` }));
  }
  if (d.archive) {
    box.append(E("div", { className: "cov", textContent: `Archive: ${fmtInt(d.archive.snapshots)} hourly forecast snapshots since ${d.archive.first_run ? istDate(utcMs(d.archive.first_run)) : "–"}; last run ${d.archive.last_run ? istStamp(d.archive.last_run.slice(0, 16) + "Z") : "never"}.` }));
  }
  for (const w of d.warnings || []) box.append(E("div", { className: "err", textContent: w }));
  return box;
}

function emptyState(d) {
  const box = E("div", { className: "acc-empty" }, E("h3", { textContent: "Not enough validated observations yet" }));
  if (d.status === "offline") box.append(E("p", { textContent: d.message }));
  else box.append(E("p", { textContent: `Only ${fmtInt(d.coverage.scored)} forecast hours in this selection have a matching airport report. We show accuracy only once there are at least ${d.thresholds.min_pairs}, so a handful of hours can't pass for a verdict.` }));
  if (d.source === "live") {
    box.append(
      E("p", { textContent: "Why we can't fill this in from the past: to test a forecast fairly you need what it said before the fog came. Open-Meteo's archive of earlier model runs has no visibility, and its historical forecast only keeps the first few hours of each run. So day-ahead forecasts can't be rebuilt after the fact. They must be saved when they're made, and that's what the hourly archive job does from the day it's deployed." }),
      E("p", { textContent: "Meanwhile, the backtest scores today's model on short-range forecasts for the past two winters, clearly labelled as such." }),
    );
    const b = E("button", { className: "btn primary", type: "button", textContent: "See the backtest" });
    b.onclick = () => { acc.source = "backtest"; acc.from = acc.to = ""; fetchReport(); };
    box.append(b);
  }
  return box;
}

function kpis(d) {
  const B = d.models.B, fog = B.fog, dense = B.dense, v = d.visibility;
  const tile = (k, v, s, cls = "") => E("div", { className: `kpi ${cls}` }, E("div", { className: "k", textContent: k }), E("div", { className: "v", textContent: v }), E("div", { className: "s", textContent: s }));
  const small = t => t.small_sample ? " · small sample" : "";
  const ie = d.independent_events || {};
  const spells = e => ie[e] ? ` in ${fmtInt(ie[e].events)} spells` : "";
  return E("div", { className: "kpis" },
    tile("Fog hours flagged (Model B)", pct(fog.recall.value), `${fmtInt(fog.tp)} of ${fmtInt(fog.events)} hours under 1 km${spells("fog")} · ${ciNote(d, "B", "fog", "recall")}${small(fog)}`),
    tile("Dense-fog hours flagged (Model B)", pct(dense.recall.value), `${fmtInt(dense.tp)} of ${fmtInt(dense.events)} hours under 200 m${spells("dense")} · ${ciNote(d, "B", "dense", "recall")}${small(dense)}`),
    tile("Dense fog missed", fmtInt(dense.fn), `hours under 200 m when the app showed less than "dense fog likely"`, "alarm"),
    tile("Fog warnings that verified (Model B)", pct(fog.precision.value), `${fmtInt(fog.tp)} of ${fmtInt(fog.tp + fog.fp)} warnings · ${ciNote(d, "B", "fog", "precision")}`),
    tile("Visibility forecast error", km(v.mae_m), `average miss; forecasts were ${km(Math.abs(v.bias_m))} too ${v.bias_m > 0 ? "clear" : "foggy"} on average (n = ${fmtInt(v.n)})`),
    tile("Hours scored", fmtInt(d.coverage.scored), `${d.coverage.stations.map(stationName).join(" + ")}, ${istShort(utcMs(d.period[0]))} – ${istShort(utcMs(d.period[1]))}`),
  );
}

// ---------- shared hover tooltip
function tooltip(chart) {
  const tip = E("div", { className: "tip", hidden: true });
  chart.append(tip);
  return {
    show(x, y, lines) {
      tip.replaceChildren(...lines.map((l, i) => E("div", {}, i === 0 ? E("b", { textContent: l }) : T(l))));
      tip.hidden = false;
      const w = chart.clientWidth, tw = tip.offsetWidth;
      tip.style.left = `${Math.max(4, Math.min(w - tw - 4, x + 14))}px`;
      tip.style.top = `${Math.max(4, y - 10)}px`;
    },
    hide() { tip.hidden = true; },
  };
}

// ---------- 2 + 3. timeline: forecast vs observed visibility, and both models' risk with misses marked
function seriesRows(d) {
  const f = d.series.fields, idx = Object.fromEntries(f.map((k, i) => [k, i]));
  return d.series.rows.map(r => ({ t: utcMs(r[idx.valid_utc]), s: r[idx.station], f: r[idx.forecast_m], o: r[idx.observed_m], a: r[idx.risk_a], b: r[idx.risk_b], u: r[idx.uncertain], w: r[idx.wx] }));
}

function timeline(d) {
  const all = seriesRows(d);
  const stations = d.coverage.stations.filter(s => all.some(r => r.s === s));
  if (!acc.chartStation || !stations.includes(acc.chartStation)) acc.chartStation = stations[0];
  const rows = all.filter(r => r.s === acc.chartStation);
  const first = rows[0].t, last = rows[rows.length - 1].t;
  if (acc.winEnd == null || acc.winEnd > last || acc.winEnd < first) acc.winEnd = last;
  const span = acc.win ? acc.win * 864e5 : last - first;
  const lo = acc.win ? Math.max(first, acc.winEnd - span) : first, hi = acc.win ? acc.winEnd : last;
  const view = rows.filter(r => r.t > lo - 1 && r.t <= hi + 1);

  const bar = E("div", { className: "chart-bar" });
  if (stations.length > 1) {
    bar.append(...stations.map(s => {
      const b = E("button", { className: "pill", type: "button", textContent: stationName(s) });
      b.setAttribute("aria-pressed", String(s === acc.chartStation));
      b.onclick = () => { acc.chartStation = s; acc.winEnd = null; renderTimeline(); };
      return b;
    }));
  }
  const win = E("select", { ariaLabel: "Window" }, ...[[3, "3 days"], [7, "7 days"], [30, "30 days"], [0, "Whole period"]].map(([v, l]) => E("option", { value: v, textContent: l, selected: acc.win === v })));
  win.onchange = () => { acc.win = +win.value; renderTimeline(); };
  const step = dir => { acc.winEnd = Math.min(last, Math.max(first + span, acc.winEnd + dir * span)); renderTimeline(); };
  const prev = E("button", { className: "pill", type: "button", textContent: "← Earlier", disabled: !acc.win || lo <= first });
  const next = E("button", { className: "pill", type: "button", textContent: "Later →", disabled: !acc.win || hi >= last });
  prev.onclick = () => step(-1); next.onclick = () => step(1);
  bar.append(win, prev, next, E("span", { className: "key", textContent: `${istDate(lo)} – ${istDate(hi)}` }));

  const keys = E("div", { className: "chart-bar" },
    E("span", { className: "key" }, E("i", { style: "background:var(--ink)" }), T("Observed (airport METAR)")),
    E("span", { className: "key" }, E("i", { style: "background:var(--s1)" }), T("Forecast visibility · Model A risk")),
    E("span", { className: "key" }, E("i", { style: "background:var(--s2)" }), T("Model B risk (what the app shows)")),
    E("span", { className: "key" }, T("▼ missed fog · ○ false alarm (Model B)")),
  );

  const chart = E("div", { className: "chart" });
  const tbl = details("Show the hours as a table", ["Time (IST)", "Observed", "Weather", "Forecast vis.", "Model A", "Model B"],
    view.map(r => [`${istDate(r.t)} ${istTime(r.t)}`, km(r.o), r.w || "–", km(r.f), r.a == null ? "–" : Math.round(r.a), r.b]));
  const wrap = E("div", {}, bar, keys, chart, tbl);
  requestAnimationFrame(() => drawTimeline(chart, view, lo, hi));
  return wrap;
}

function drawTimeline(chart, view, lo, hi) {
  chart.replaceChildren();
  const EV = acc.data.thresholds.events, FOG_M = EV.fog.below_m, FOG_R = EV.fog.risk_at_least, DENSE_M = EV.dense.below_m, DENSE_R = EV.dense.risk_at_least;
  if (!view.length) { chart.append(E("p", { className: "note", textContent: "No scored hours in this window." })); return; }
  const W = Math.max(300, chart.clientWidth - 12), L = 46, R = 10;
  const H1 = 190, G = 26, H2 = 120, SH = 12, MH = 14, top = 8;
  const y1o = top, y2o = top + H1 + G, ys = y2o + H2 + 8, ym = ys + SH + 2, H = ym + MH + 22;
  const x = t => L + (W - L - R) * (t - lo) / Math.max(1, hi - lo);
  const LOG_LO = Math.log10(50), LOG_HI = Math.log10(10000);
  const yv = v => y1o + H1 - H1 * (Math.log10(Math.min(10000, Math.max(50, v))) - LOG_LO) / (LOG_HI - LOG_LO);
  const yr = v => y2o + H2 - H2 * v / 100;
  const svg = S("svg", { viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": "Forecast and observed visibility, and the two models' risk scores, hour by hour" });
  const grid = S("g", { class: "grid" }), axis = S("g", { class: "axis" });
  for (const v of [50, 100, 200, 500, 1000, 2000, 5000, 10000]) {
    grid.append(S("line", { x1: L, x2: W - R, y1: yv(v), y2: yv(v) }));
    axis.append(S("text", { x: L - 6, y: yv(v) + 4, "text-anchor": "end" }, T(v >= 1000 ? `${v / 1000} km` : `${v} m`)));
  }
  for (const v of [0, 25, 50, 75, 100]) {
    grid.append(S("line", { x1: L, x2: W - R, y1: yr(v), y2: yr(v) }));
    axis.append(S("text", { x: L - 6, y: yr(v) + 4, "text-anchor": "end" }, T(String(v))));
  }
  // day ticks at IST midnight
  const day = 864e5, firstMid = Math.ceil((lo + IST_MS) / day) * day - IST_MS;
  const every = Math.max(1, Math.ceil((hi - lo) / day / Math.max(2, Math.floor((W - L) / 70))));
  for (let t = firstMid, i = 0; t <= hi; t += day, i++) {
    if (i % every) continue;
    grid.append(S("line", { x1: x(t), x2: x(t), y1: y1o, y2: ym + MH }));
    axis.append(S("text", { x: x(t) + 3, y: H - 6 }, T(istShort(t))));
  }
  svg.append(grid, axis);
  // reference thresholds
  const ref = (y, label) => { svg.append(S("line", { x1: L, x2: W - R, y1: y, y2: y, stroke: "var(--ink-2)", "stroke-width": 1, "stroke-dasharray": "4 3" }), S("text", { class: "ref", x: W - R - 4, y: y - 4, "text-anchor": "end" }, T(label))); };
  ref(yv(DENSE_M), `dense fog: under ${km(DENSE_M)}`); ref(yv(FOG_M), `fog: under ${km(FOG_M)}`);
  ref(yr(DENSE_R), `dense fog likely: ${DENSE_R}`); ref(yr(FOG_R), `fog likely: ${FOG_R}`);
  svg.append(S("text", { class: "lab", x: L, y: y2o - 8 }, T("Risk score (0–100). Not a probability.")));
  // lines, broken where hours are missing
  const path = (key, y) => {
    let dstr = "", prev = null;
    for (const r of view) {
      if (r[key] == null) { prev = null; continue; }
      dstr += `${prev && r.t - prev.t <= 1.6 * 3.6e6 ? "L" : "M"}${x(r.t).toFixed(1)},${y(r[key]).toFixed(1)}`;
      prev = r;
    }
    return dstr;
  };
  const line = (dstr, color, width = 2) => S("path", { d: dstr, fill: "none", stroke: color, "stroke-width": width, "stroke-linejoin": "round", "stroke-linecap": "round" });
  svg.append(line(path("f", yv), "var(--s1)"), line(path("o", yv), "var(--ink)"), line(path("a", yr), "var(--s1)"), line(path("b", yr), "var(--s2)"));
  // observed class strip and miss / false-alarm markers
  const cw = Math.max(1, (W - L - R) / Math.max(1, (hi - lo) / 3.6e6));
  const strip = S("g", {}), marks = S("g", {});
  for (const r of view) {
    const c = obsClass(r.o);
    strip.append(S("rect", { x: x(r.t) - cw / 2, y: ys, width: cw + 0.3, height: SH, fill: CLASS_COLOR[c] }));
    const missed = r.o < FOG_M && r.b < FOG_R, alarm = r.o >= FOG_M && r.b >= FOG_R;
    if (missed) marks.append(S("path", { d: `M${x(r.t) - 4},${ym + 2}h8l-4,7z`, fill: r.o < DENSE_M ? "var(--dense)" : "var(--ink)" }));
    else if (alarm && cw >= 3) marks.append(S("circle", { cx: x(r.t), cy: ym + 6, r: 3, fill: "none", stroke: "var(--ink-2)", "stroke-width": 1.2 }));
  }
  svg.append(S("text", { class: "lab", x: L - 6, y: ys + 10, "text-anchor": "end" }, T("seen")), strip, marks);
  const xh = S("line", { class: "xhair", y1: y1o, y2: ym + MH, visibility: "hidden" });
  const hit = S("rect", { x: L, y: 0, width: W - L - R, height: H, fill: "transparent" });
  svg.append(xh, hit);
  chart.append(svg);
  const tip = tooltip(chart);
  const move = ev => {
    const box = svg.getBoundingClientRect(), scale = W / box.width;
    const px = ((ev.touches ? ev.touches[0].clientX : ev.clientX) - box.left) * scale;
    const t = lo + (px - L) / (W - L - R) * (hi - lo);
    let best = view[0];
    for (const r of view) if (Math.abs(r.t - t) < Math.abs(best.t - t)) best = r;
    xh.setAttribute("x1", x(best.t)); xh.setAttribute("x2", x(best.t)); xh.setAttribute("visibility", "visible");
    const c = obsClass(best.o);
    const verdict = best.o < FOG_M && best.b < FOG_R ? "Model B missed this fog" : best.o >= FOG_M && best.b >= FOG_R ? "Model B false alarm" : best.o < FOG_M ? "Model B flagged this fog" : "Correctly not flagged";
    tip.show(x(best.t) / scale, (ev.touches ? ev.touches[0].clientY : ev.clientY) - box.top,
      [`${istDate(best.t)}, ${istTime(best.t)} IST · ${stationName(best.s)}`, `Observed: ${km(best.o)}${best.w ? ` (${best.w})` : ""} · ${CLASS_LABEL[c]}`,
       `Forecast visibility: ${km(best.f)}`, `Model A ${best.a == null ? "–" : Math.round(best.a)} · Model B ${best.b}${best.u ? " (signals disagreed)" : ""}`, verdict]);
  };
  hit.addEventListener("mousemove", move);
  hit.addEventListener("touchstart", move, { passive: true });
  hit.addEventListener("touchmove", move, { passive: true });
  hit.addEventListener("mouseleave", () => { tip.hide(); xh.setAttribute("visibility", "hidden"); });
}

function details(summary, head, rows) {
  const table = E("table", {}, E("thead", {}, E("tr", {}, ...head.map(h => E("th", { textContent: h })))),
    E("tbody", {}, ...rows.map(r => E("tr", {}, ...r.map((c, i) => E("td", { className: i ? "num" : "", textContent: String(c) }))))));
  return E("details", { className: "tv" }, E("summary", { textContent: summary }), E("div", { className: "scroll" }, table));
}

let timelineHost = null;
function renderTimeline() { if (timelineHost && acc.data) timelineHost.replaceChildren(timeline(acc.data)); }

// ---------- 4. confusion matrix
function confusionBlock(d) {
  const host = E("div");
  const draw = () => {
    const t = d.models[acc.cmModel][acc.event], ev = d.thresholds.events[acc.event];
    const what = acc.event === "dense" ? "dense fog" : "fog";
    const pills = (items, key) => E("div", { className: "row" }, ...items.map(([k, l]) => {
      const b = E("button", { className: "pill", type: "button", textContent: l });
      b.setAttribute("aria-pressed", String(acc[key] === k));
      b.onclick = () => { acc[key] = k; draw(); };
      return b;
    }));
    const cell = (n, label, bad) => E("div", { className: bad ? "bad" : "" }, E("b", { textContent: fmtInt(n) }), E("small", { textContent: label }));
    const boot = k => ciNote(d, acc.cmModel, acc.event, k);
    const m = (label, r, note) => E("div", {}, T(label), E("b", { textContent: r && r.value != null ? pct(r.value) : r == null ? "–" : String(r) }), E("span", { textContent: r && r.den != null ? `${fmtInt(r.num)}/${fmtInt(r.den)}${note ? ` · ${note}` : ""}` : note || "" }));
    host.replaceChildren(
      E("div", { className: "chart-bar" }, pills([["fog", "Fog (under 1 km)"], ["dense", "Dense fog (under 200 m)"]], "event"),
        pills([["B", "Model B: full"], ["A", "Model A: baseline"]], "cmModel")),
      E("p", { className: "note", textContent: `Observed ${what}: airport visibility under ${ev.below_m} m. Model warned: risk score ${ev.risk_at_least} or more.${t.small_sample ? ` Fewer than ${d.thresholds.min_events} observed events: treat these rates as rough.` : ""}` }),
      E("div", { className: "cm", role: "table", ariaLabel: `Confusion matrix, ${what}` },
        E("div", { className: "h" }), E("div", { className: "h", textContent: `Airport saw ${what}` }), E("div", { className: "h", textContent: `Airport saw no ${what}` }),
        E("div", { className: "h", textContent: "Model warned" }), cell(t.tp, "caught (true positive)"), cell(t.fp, "false alarm (false positive)"),
        E("div", { className: "h", textContent: "No warning" }), cell(t.fn, acc.event === "dense" ? "MISSED dense fog (false negative)" : "missed (false negative)", true), cell(t.tn, "correctly quiet (true negative)")),
      E("div", { className: "metrics" },
        m("Recall (caught)", t.recall, boot("recall")), m("Precision (warnings that verified)", t.precision, boot("precision")),
        m("F1", t.f1 == null ? null : t.f1.toFixed(2), boot("f1") || "harmonic mean of the two"),
        m("Warnings that did not verify", t.false_alarm_ratio, "1 − precision"),
        m("Clear hours flagged (false-positive rate)", t.false_alarm_rate, boot("fpr")), m("Miss rate", t.miss_rate),
        m("Specificity", t.specificity), m("Accuracy", t.accuracy, ""), ),
      E("p", { className: "note", textContent: "Two different “false alarm” numbers: warnings that did not verify is the share of the model’s warnings that were wrong; the false-positive rate is the share of fog-free hours it warned in. Intervals (95% CI) come from resampling whole nights: a night-block bootstrap." }),
      E("p", { className: "note", textContent: (t.fp + t.tn) / t.n > 0.5
        ? `Accuracy looks flattering because most hours had no ${what}: a model that never warned would score ${pct((t.fp + t.tn) / t.n)} here. Recall and precision are the honest numbers.`
        : `Most hours in this selection had ${what}, so there were few chances for false alarms. Don't read the false alarm rate here as typical.` }),
    );
  };
  draw();
  return host;
}

// ---------- 5. baseline vs adjusted
function comparison(d) {
  const A = d.models.A, B = d.models.B;
  const rows = [
    ["Fog hours caught (recall)", A.fog.recall, B.fog.recall, "higher catches more fog"],
    ["Fog warnings that verified (precision)", A.fog.precision, B.fog.precision, "higher means fewer false alarms"],
    ["Fog-free hours flagged (false-positive rate)", A.fog.false_alarm_rate, B.fog.false_alarm_rate, "lower is better"],
    ["Dense-fog hours caught", A.dense.recall, B.dense.recall, "higher catches more"],
    ["Dense-fog warnings that verified", A.dense.precision, B.dense.precision, "higher means fewer false alarms"],
  ].map(([l, a, b, sense], i) => {
    const [e, k] = [["fog", "recall"], ["fog", "precision"], ["fog", "fpr"], ["dense", "recall"], ["dense", "precision"]][i];
    return [l, { ...a, ci95: bootCi(d, "A", e, k) }, { ...b, ci95: bootCi(d, "B", e, k) }, sense];
  });
  const chart = E("div", { className: "chart" });
  const host = E("div", {},
    E("div", { className: "chart-bar" },
      E("span", { className: "key" }, E("i", { className: "dot", style: "background:var(--s1)" }), T("Model A: forecast visibility only (baseline)")),
      E("span", { className: "key" }, E("i", { className: "dot", style: "background:var(--s2)" }), T("Model B: + dew point, wind, time of day, persistence (what the app shows)"))),
    chart,
    details("Show as a table", ["Measure", "Model A", "95% CI", "Model B", "95% CI"],
      rows.map(([l, a, b]) => [l, pct(a.value), ci(a.ci95), pct(b.value), ci(b.ci95)]).concat([["F1 (fog)", A.fog.f1, ci(bootCi(d, "A", "fog", "f1")), B.fog.f1, ci(bootCi(d, "B", "fog", "f1"))], ["F1 (dense fog)", A.dense.f1, ci(bootCi(d, "A", "dense", "f1")), B.dense.f1, ci(bootCi(d, "B", "dense", "f1"))]])),
    differenceTable(d),
    verdictText(d),
  );
  requestAnimationFrame(() => {
    // Wide: labels left of the dots. Narrow (phones): each label on its own line above its dots.
    const W = Math.max(300, chart.clientWidth - 12), narrow = W < 560;
    const labelW = narrow ? 10 : Math.min(250, W * 0.42), R = 54, rowH = narrow ? 48 : 34, H = rows.length * rowH + 26;
    const dotOff = narrow ? 14 : 0, labelOff = narrow ? -13 : 4;
    const x = v => labelW + (W - labelW - R) * v;
    const svg = S("svg", { viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": "Model A and Model B compared on the same hours" });
    const g = S("g", { class: "grid" }), ax = S("g", { class: "axis" });
    for (const v of [0, 0.25, 0.5, 0.75, 1]) { g.append(S("line", { x1: x(v), x2: x(v), y1: 4, y2: H - 20 })); ax.append(S("text", { x: x(v), y: H - 6, "text-anchor": "middle" }, T(`${v * 100}%`))); }
    svg.append(g, ax);
    const tip = tooltip(chart);
    rows.forEach(([label, a, b, sense], i) => {
      const y = 18 + i * rowH + dotOff;
      svg.append(S("text", { class: "lab", x: 4, y: y + labelOff }, T(label)));
      for (const [r, color, dy, name] of [[a, "var(--s1)", -5, "Model A"], [b, "var(--s2)", 5, "Model B"]]) {
        if (r.value == null) continue;
        if (r.ci95) svg.append(S("line", { x1: x(r.ci95[0]), x2: x(r.ci95[1]), y1: y + dy, y2: y + dy, stroke: color, "stroke-width": 2, "stroke-linecap": "round", opacity: 0.55 }));
        const dot = S("circle", { cx: x(r.value), cy: y + dy, r: 5, fill: color, stroke: "var(--surface)", "stroke-width": 2 });
        const hitc = S("circle", { cx: x(r.value), cy: y + dy, r: 12, fill: "transparent" });
        hitc.addEventListener("mouseenter", () => tip.show(x(r.value) * chart.clientWidth / W, y, [`${name}: ${label}`, `${pct(r.value)} (${fmtInt(r.num)} of ${fmtInt(r.den)})`, r.ci95 ? `95% CI ${ci(r.ci95)} (night-block bootstrap)` : "no interval", sense]));
        hitc.addEventListener("mouseleave", () => tip.hide());
        svg.append(dot, hitc);
      }
      svg.append(S("text", { class: "lab", x: W - 4, y: narrow ? y + labelOff : y + 4, "text-anchor": "end" }, T(`A ${pct(a.value)} · B ${pct(b.value)}`)));
    });
    chart.append(svg);
  });
  return host;
}

function differenceTable(d) {
  const u = d.uncertainty;
  if (!u || !u.available) return E("p", { className: "note", textContent: (u && u.reason) || "No interval for the difference." });
  const word = { b_higher: "B higher", a_higher: "A higher", unclear: "no clear difference" };
  const rows = [];
  for (const [e, name] of [["fog", "Fog"], ["dense", "Dense fog"]])
    for (const [k, label] of [["recall", "caught (recall)"], ["precision", "warnings verified (precision)"], ["f1", "F1"], ["fpr", "fog-free hours flagged"]]) {
      const x = u.difference[e] && u.difference[e][k];
      if (x) rows.push(E("tr", {}, E("td", { textContent: `${name}: ${label}` }), E("td", { className: "num", textContent: k === "f1" ? (x.estimate > 0 ? "+" : "") + x.estimate.toFixed(2) : diffPts(x.estimate) }),
        E("td", { className: "num", textContent: x.ci95 ? (k === "f1" ? `${x.ci95[0].toFixed(2)} to ${x.ci95[1].toFixed(2)}` : `${diffPts(x.ci95[0]).replace(" pts", "")} to ${diffPts(x.ci95[1])}`) : "–" }),
        E("td", { textContent: word[x.verdict] || "–" })));
    }
  return E("div", { style: "overflow-x:auto" },
    E("table", { className: "diff" }, E("caption", { textContent: `Model B minus Model A, same hours. 95% CI from resampling whole nights in blocks of ${u.block_nights} (${fmtInt(u.replicates)} resamples).` }),
      E("thead", {}, E("tr", {}, ...["Measure", "B − A", "95% CI", "Reading"].map(h => E("th", { textContent: h })))), E("tbody", {}, ...rows)));
}

function verdictText(d) {
  const box = E("div", { className: "verdict" });
  const c = d.comparison.fog, u = d.uncertainty, dif = u && u.available ? u.difference : null;
  box.append(E("p", {}, E("b", { textContent: "What the comparison shows. " }),
    T(c.b_contains_a
      ? `Model B’s score is the larger of the visibility risk and the physics risk, so every hour Model A warns, Model B warns too (here: ${fmtInt(c.a_only_warnings)} warnings from A alone). Model B catching more fog is therefore built in, not a finding. The real question is whether the ${fmtInt(c.b_only_warnings)} extra warnings are worth their false alarms.`
      : `Model A warned alone in ${fmtInt(c.a_only_warnings)} hours and Model B alone in ${fmtInt(c.b_only_warnings)}.`)));
  let bottom = "Too few independent nights to say whether either model is better on this selection.";
  if (dif) {
    const f1 = dif.fog.f1, pr = dif.fog.precision, rc = dif.fog.recall, dn = dif.dense && dif.dense.f1;
    const parts = [];
    parts.push(rc.verdict === "b_higher" ? `Model B catches more fog (${diffPts(rc.estimate)})` : rc.verdict === "a_higher" ? `Model A catches more fog` : "Neither model clearly catches more fog");
    parts.push(pr.verdict === "a_higher" ? `but its warnings verify less often (${diffPts(pr.estimate)})` : pr.verdict === "b_higher" ? `and its warnings verify more often` : `with no clear difference in how often warnings verify`);
    let tail = f1.verdict === "unclear" ? "On F1, which weighs the two, the difference is within the uncertainty." : f1.verdict === "b_higher" ? "On F1 Model B comes out ahead." : "On F1 Model A comes out ahead.";
    if (dn && dn.verdict === "a_higher") tail += " For dense fog, Model B’s extra warnings cost more than they gain: its F1 is lower.";
    bottom = `${parts.join(" ")}. ${tail} Which trade-off is right depends on which mistake costs more; for a driver a missed fog bank is the dangerous one, but warnings that rarely verify get ignored.`;
  }
  box.append(E("p", {}, E("b", { textContent: bottom })));
  if (d.independent_events && d.independent_events.fog.small_sample) box.append(E("p", { className: "note", textContent: `Only ${d.independent_events.fog.events} separate fog spells: treat any difference as a first look.` }));
  const fo = d.false_alarm_observed && d.false_alarm_observed.B.fog;
  if (fo && B_fp(d)) box.append(E("p", { className: "note", textContent: `Of Model B’s ${fmtInt(B_fp(d))} fog warnings that did not verify, ${fmtInt(fo.poor || 0)} were hours the airport measured 1–2 km (haze or mist, a near miss) and ${fmtInt(fo.clear || 0)} were 2 km or clearer.` }));
  box.append(E("p", { className: "note", textContent: `The hour-by-hour McNemar test used before is not shown as evidence: it treats every hour as independent, and fog hours are not (one spell lasts hours, and foggy nights cluster). A Brier score is not shown either: the risk index is a 0–100 score, not a probability.` }));
  return box;
}

// ---------- threshold sensitivity: precision-recall curves for both models
function sensitivity(d) {
  const host = E("div");
  const draw = () => {
    const sv = d.sensitivity[acc.svEvent];
    const chart = E("div", { className: "chart" });
    const pills = E("div", { className: "row" }, ...[["fog", "Fog (under 1 km)"], ["dense", "Dense fog (under 200 m)"]].map(([k, l]) => {
      const b = E("button", { className: "pill", type: "button", textContent: l });
      b.setAttribute("aria-pressed", String(acc.svEvent === k));
      b.onclick = () => { acc.svEvent = k; draw(); };
      return b;
    }));
    const ap = m => sv.models[m].average_precision == null ? "–" : sv.models[m].average_precision.toFixed(2);
    host.replaceChildren(
      E("div", { className: "chart-bar" }, pills,
        E("span", { className: "key" }, E("i", { className: "dot", style: "background:var(--s1)" }), T(`Model A (area under curve ${ap("A")})`)),
        E("span", { className: "key" }, E("i", { className: "dot", style: "background:var(--s2)" }), T(`Model B (area under curve ${ap("B")})`)),
        E("span", { className: "key", textContent: `Ringed point: the threshold the app uses (${sv.current}). A model that warned at random would sit at precision ${pct(sv.base_rate)}.` })),
      chart,
      E("p", { className: "note", textContent: "Each point is one threshold from 5 to 95. Up and to the right is better. The area under each curve measures how well a score ranks foggy hours above clear ones whatever threshold is used. This view describes the data shown; picking a new threshold from it would be tuning on the same data, so the app’s thresholds are not changed from here." }),
      details("Show as a table", ["Threshold", "A recall", "A precision", "B recall", "B precision", "B fog-free hours flagged"],
        sv.models.A.rows.map((a, i) => { const b = sv.models.B.rows[i]; return [a.threshold + (a.threshold === sv.current ? " (current)" : ""), pct(a.recall), pct(a.precision), pct(b.recall), pct(b.precision), pct(b.fpr)]; })));
    requestAnimationFrame(() => {
      const W = Math.max(300, chart.clientWidth - 12), L = 44, R = 12, top = 10, PH = Math.min(260, W * 0.6), H = top + PH + 40;
      const PW = W - L - R, x = v => L + PW * v, y = v => top + PH - PH * v;
      const svg = S("svg", { viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": `Precision against recall at each threshold, ${acc.svEvent}` });
      const g = S("g", { class: "grid" }), ax = S("g", { class: "axis" });
      for (const v of [0, 0.25, 0.5, 0.75, 1]) {
        g.append(S("line", { x1: x(0), x2: x(1), y1: y(v), y2: y(v) }), S("line", { x1: x(v), x2: x(v), y1: y(0), y2: y(1) }));
        ax.append(S("text", { x: L - 6, y: y(v) + 4, "text-anchor": "end" }, T(`${v * 100}%`)), S("text", { x: x(v), y: top + PH + 16, "text-anchor": "middle" }, T(`${v * 100}%`)));
      }
      ax.append(S("text", { x: x(0.5), y: H - 4, "text-anchor": "middle" }, T("Recall: share of fog hours caught")));
      ax.append(S("text", { x: L + 4, y: top + 12 }, T("Precision: warnings that verified")));
      if (sv.base_rate != null) g.append(S("line", { x1: x(0), x2: x(1), y1: y(sv.base_rate), y2: y(sv.base_rate), "stroke-dasharray": "4 4" }));
      svg.append(g, ax);
      const tip = tooltip(chart);
      for (const [m, color] of [["A", "var(--s1)"], ["B", "var(--s2)"]]) {
        const pts = sv.models[m].rows.filter(r => r.recall != null && r.precision != null && r.tp + r.fp > 0);
        if (!pts.length) continue;
        svg.append(S("path", { d: pts.map((r, i) => `${i ? "L" : "M"}${x(r.recall)},${y(r.precision)}`).join(""), fill: "none", stroke: color, "stroke-width": 2, "stroke-linejoin": "round" }));
        for (const r of pts) {
          const cur = r.threshold === sv.current;
          const dot = S("circle", { cx: x(r.recall), cy: y(r.precision), r: cur ? 6 : 3.5, fill: color, stroke: cur ? "var(--ink)" : "var(--surface)", "stroke-width": cur ? 2.5 : 1.5 });
          const hit = S("circle", { cx: x(r.recall), cy: y(r.precision), r: 10, fill: "transparent" });
          hit.addEventListener("mouseenter", () => tip.show(x(r.recall) * chart.clientWidth / W, y(r.precision), [`Model ${m}, threshold ${r.threshold}${cur ? " (current)" : ""}`, `Caught ${pct(r.recall)} · verified ${pct(r.precision)}`, `${fmtInt(r.tp)} hits, ${fmtInt(r.fp)} false alarms`, `Fog-free hours flagged: ${pct(r.fpr)}`]));
          hit.addEventListener("mouseleave", () => tip.hide());
          svg.append(dot, hit);
        }
        const last = pts.find(r => r.threshold === sv.current) || pts[0];
        svg.append(S("text", { class: "lab", x: Math.min(x(last.recall) + 10, W - 60), y: y(last.precision) - 10 }, T(`Model ${m}`)));
      }
      chart.append(svg);
    });
  };
  draw();
  return host;
}

// ---------- what each component of Model B adds (exploratory)
function ablationTable(d) {
  const ab = d.ablation;
  if (!ab || !ab.available) return E("p", { className: "note", textContent: (ab && ab.reason) || "Not available for this data." });
  const head = ["Variant", "Fog caught", "Fog warnings verified", "Fog F1", "Fog false alarms", "Dense caught", "Dense verified", "Dense F1"];
  const rows = ab.variants.map(v => E("tr", { className: v.name === "B" ? "hl" : "" },
    E("td", { textContent: v.label }), ...[pct(v.fog.recall), pct(v.fog.precision), v.fog.f1 == null ? "–" : v.fog.f1.toFixed(2), fmtInt(v.fog.fp),
      pct(v.dense.recall), pct(v.dense.precision), v.dense.f1 == null ? "–" : v.dense.f1.toFixed(2)].map(t => E("td", { className: "num", textContent: t }))));
  return E("div", {},
    E("div", { style: "overflow-x:auto" }, E("table", {}, E("thead", {}, E("tr", {}, ...head.map(h => E("th", { textContent: h })))), E("tbody", {}, ...rows))),
    E("p", { className: "note", textContent: `${ab.note} Same thresholds (45 for fog, 70 for dense fog) throughout; production Model A and Model B are unchanged.` }));
}

const B_fp = d => d.models.B.fog.fp;

// ---------- 6. per-station table
function stationTable(d) {
  const head = ["Airport", "Distance to route", "Hours scored", "Fog / dense hours", "Fog caught A · B", "Fog warnings verified A · B", "Dense caught A · B", "Missed dense (B)", "Visibility error"];
  const rows = Object.entries(d.stations).map(([id, s]) => {
    if (!s.models) return E("tr", {}, E("td", { textContent: `${s.city} (${id})` }), E("td", { colSpan: head.length - 1, textContent: "Not enough scored hours." }));
    const A = s.models.A, B = s.models.B;
    const tr = E("tr", { className: "drill", tabIndex: 0, title: `Show only ${s.city}` },
      E("td", { textContent: `${s.city} (${id})` }), E("td", { className: "num", textContent: `${s.distance_to_route_km} km` }),
      E("td", { className: "num", textContent: fmtInt(s.n) }), E("td", { className: "num", textContent: `${fmtInt(s.fog_hours)} / ${fmtInt(s.dense_hours)}` }),
      E("td", { className: "num", textContent: `${pct(A.fog.recall.value)} · ${pct(B.fog.recall.value)}` }),
      E("td", { className: "num", textContent: `${pct(A.fog.precision.value)} · ${pct(B.fog.precision.value)}` }),
      E("td", { className: "num", textContent: `${pct(A.dense.recall.value)} · ${pct(B.dense.recall.value)}${B.dense.small_sample ? " (few)" : ""}` }),
      E("td", { className: "num", textContent: fmtInt(B.dense.fn) }),
      E("td", { className: "num", textContent: km(s.visibility.mae_m) }));
    const go = () => { if (acc.station !== id) { acc.station = id; fetchReport(); } };
    tr.onclick = go; tr.onkeydown = e => { if (e.key === "Enter") go(); };
    return tr;
  });
  const meta = Object.entries(d.stations_meta).filter(([id]) => d.stations[id]).map(([id, m]) =>
    E("li", { textContent: `${m.name} (${id}): ${m.distance_to_route_km} km from the Delhi–Lucknow route. Forecast taken at ${m.forecast_point}${m.forecast_point_km_from_airport ? `, ${m.forecast_point_km_from_airport} km from the airport` : ""}.` }));
  return E("div", {},
    E("div", { style: "overflow-x:auto" }, E("table", {}, E("thead", {}, E("tr", {}, ...head.map(h => E("th", { textContent: h })))), E("tbody", {}, ...rows))),
    E("ul", { className: "note" }, ...meta),
    acc.station !== "all" ? (() => { const b = E("button", { className: "pill", type: "button", textContent: "← Back to both airports" }); b.onclick = () => { acc.station = "all"; fetchReport(); }; return b; })() : null);
}

// ---------- 7 + 8. grouped bars: recall of A and B per time-of-day or lead-time bucket
function bucketChart(buckets, labelOf, aria, minEvents) {
  const chart = E("div", { className: "chart" });
  const host = E("div", {},
    E("div", { className: "chart-bar" },
      E("span", { className: "key" }, E("i", { className: "dot", style: "background:var(--s1)" }), T("Model A")),
      E("span", { className: "key" }, E("i", { className: "dot", style: "background:var(--s2)" }), T("Model B")),
      E("span", { className: "key", textContent: `Bar: share of fog hours (under 1 km) flagged. Pale bars: fewer than ${minEvents} fog hours.` })),
    chart,
    details("Show as a table", ["Hours", "Scored", "Fog hours", "Dense hours", "Fog caught A", "Fog caught B", "False alarms A", "False alarms B"],
      buckets.map(b => [labelOf(b), fmtInt(b.n), fmtInt(b.fog_hours), fmtInt(b.dense_hours),
        b.models ? pct(b.models.A.fog.recall.value) : "–", b.models ? pct(b.models.B.fog.recall.value) : "–",
        b.models ? fmtInt(b.models.A.fog.fp) : "–", b.models ? fmtInt(b.models.B.fog.fp) : "–"])));
  requestAnimationFrame(() => {
    const W = Math.max(300, chart.clientWidth - 12), L = 40, R = 8, top = 10, PH = 150, H = top + PH + 42;
    const n = buckets.length, gw = (W - L - R) / n, bw = Math.min(22, gw / 3);
    const y = v => top + PH - PH * v;
    const svg = S("svg", { viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": aria });
    const g = S("g", { class: "grid" }), ax = S("g", { class: "axis" });
    for (const v of [0, 0.5, 1]) { g.append(S("line", { x1: L, x2: W - R, y1: y(v), y2: y(v) })); ax.append(S("text", { x: L - 6, y: y(v) + 4, "text-anchor": "end" }, T(`${v * 100}%`))); }
    svg.append(g, ax);
    const tip = tooltip(chart);
    buckets.forEach((b, i) => {
      const cx = L + gw * i + gw / 2;
      ax.append(S("text", { x: cx, y: top + PH + 16, "text-anchor": "middle" }, T(labelOf(b))));
      ax.append(S("text", { x: cx, y: top + PH + 31, "text-anchor": "middle" }, T(`${fmtInt(b.fog_hours)} fog h`)));
      if (!b.models) return;
      const few = b.fog_hours < minEvents;
      [["A", "var(--s1)", -1], ["B", "var(--s2)", 1]].forEach(([m, color, side]) => {
        const r = b.models[m].fog.recall;
        if (r.value == null) return;
        const x0 = cx + (side < 0 ? -bw - 1 : 1), h = Math.max(1, PH * r.value), y0 = y(r.value), rr = Math.min(4, h / 2, bw / 2);
        const d = `M${x0},${top + PH}V${y0 + rr}a${rr},${rr} 0 0 1 ${rr},${-rr}h${bw - 2 * rr}a${rr},${rr} 0 0 1 ${rr},${rr}V${top + PH}Z`;
        const bar = S("path", { d, fill: color, opacity: few ? 0.35 : 1 });
        bar.addEventListener("mouseenter", () => tip.show((x0 + bw) * chart.clientWidth / W, y0, [`Model ${m}, ${labelOf(b)}`, `Caught ${fmtInt(r.num)} of ${fmtInt(r.den)} fog hours (${pct(r.value)})`, `95% CI ${ci(r.ci95)}, assuming independent hours (too narrow)`, `False alarms: ${fmtInt(b.models[m].fog.fp)}`, few ? "Few fog hours: rough" : ""]));
        bar.addEventListener("mouseleave", () => tip.hide());
        svg.append(bar);
      });
    });
    chart.append(svg);
  });
  return host;
}

// ---------- 9. where we get it wrong
function wrong(d) {
  const f = d.failures, B = d.models.B, v = d.visibility;
  const patterns = [];
  patterns.push(`Forecast visibility runs far too clear: the median forecast was ${km(v.median_forecast_m)} when the airports measured a median of ${km(v.median_observed_m)}. Only ${pct(v.within_factor_2.value)} of forecasts were within a factor of 2 of what was measured. Model A, which trusts forecast visibility alone, inherits that blind spot.`);
  if (d.literal_dense.dense_hours) patterns.push(`In the ${fmtInt(d.literal_dense.dense_hours)} dense-fog hours, the forecast itself went below 200 m only ${fmtInt(d.literal_dense.forecast_under_200m)} times.`);
  const wx = d.wx_under_1km || {}, smoke = (wx.smoke || 0) + (wx.haze || 0);
  if (smoke) patterns.push(`${fmtInt(smoke)} hours under 1 km were smoke or haze, not fog. A fog model can't be expected to see smog.`);
  const tod = d.time_of_day.filter(b => b.models && b.fog_hours >= d.thresholds.min_events);
  if (tod.length) {
    const worst = tod.reduce((a, b) => b.models.B.fog.recall.value < a.models.B.fog.recall.value ? b : a);
    patterns.push(`Fog is caught least often between ${String(worst.from_ist).padStart(2, "0")}:00 and ${String(worst.to_ist).padStart(2, "0")}:00 IST (${pct(worst.models.B.fog.recall.value)} of ${fmtInt(worst.fog_hours)} fog hours).`);
  }
  patterns.push(`${pct(B.fog.false_alarm_ratio.value)} of Model B’s fog warnings did not verify (${fmtInt(B.fog.fp)} of ${fmtInt(B.fog.tp + B.fog.fp)}).`);
  const list = E("ul", { className: "fails" });
  const items = acc.showAllFails ? f.items : f.items.slice(0, 8);
  list.append(...items.map(it => E("li", { className: it.kind === "missed_dense" ? "md" : "" },
    E("b", { textContent: `${KIND[it.kind]} · ${stationName(it.station)} · ${istStamp(it.valid_utc)}` }),
    E("div", { textContent: `Airport measured ${km(it.observed_m)}${it.wx.length ? ` (${it.wx.join(" ")})` : ""}; forecast visibility ${km(it.forecast_m)}; Model B ${it.risk}, Model A ${it.vis_risk == null ? "–" : Math.round(it.vis_risk)}${it.physics_risk == null ? "" : `, physics ${Math.round(it.physics_risk)}`}${it.uncertain ? "; signals disagreed" : ""}${it.lead_h != null ? `; forecast made ${it.lead_h.toFixed(1)} h ahead` : ""}.` }),
    it.metar ? E("code", { textContent: it.metar }) : null)));
  const total = Object.values(f.totals).reduce((a, b) => a + b, 0);
  const more = f.items.length > 8 ? E("button", { className: "pill", type: "button", textContent: acc.showAllFails ? "Show fewer" : `Show ${f.items.length} worst cases` }) : null;
  if (more) more.onclick = () => { acc.showAllFails = !acc.showAllFails; $("acc-wrong").replaceWith(section("acc-wrong", "Where we get it wrong", null, wrong(d))); };
  return E("div", {},
    E("div", { className: "kpis" },
      ...[["missed_dense", "alarm"], ["missed_fog", ""], ["false_alarm_dense", ""], ["false_alarm_fog", ""]].map(([k, cls]) =>
        E("div", { className: `kpi ${cls}` }, E("div", { className: "k", textContent: KIND[k] }), E("div", { className: "v", textContent: fmtInt(f.totals[k] || 0) }), E("div", { className: "s", textContent: "hours, Model B" })))),
    E("ul", {}, ...patterns.map(p => E("li", { textContent: p }))),
    E("p", { className: "note", textContent: `The ${Math.min(items.length, total)} worst of ${fmtInt(total)} wrong hours, missed dense fog first:` }),
    list, more);
}

// ---------- render
function render() {
  const d = acc.data, body = $("acc-body");
  timelineHost = null;
  if (!d) return;
  const parts = [sourceNote(d)];
  if (d.status !== "ok") { body.replaceChildren(...parts, emptyState(d)); return; }
  timelineHost = E("div");
  timelineHost.append(timeline(d));
  const labelHours = b => `${String(b.from_ist).padStart(2, "0")}–${String(b.to_ist).padStart(2, "0")}`;
  parts.push(
    kpis(d),
    section("acc-timeline", "Forecast against what the airport saw", "Top: forecast visibility (blue) and what the airport sensor measured (black), on a log scale. Below: both models' risk scores, the visibility class the airport actually saw, and the hours Model B got wrong. Hover or tap for the hour's details.", timelineHost),
    section("acc-confusion", "Hits, misses and false alarms", "Every scored hour falls in one of four boxes. A missed dense-fog hour is the costliest mistake for a driver.", confusionBlock(d)),
    section("acc-compare", "Baseline against the full model", "Model A uses only the forecast visibility. Model B is what the app shows: it also reads dew point, wind and time of day, and keeps morning fog from clearing too fast.", comparison(d)),
    section("acc-sensitivity", "If the warning threshold were different", "How catching more fog trades against warnings that don’t verify, for every threshold.", sensitivity(d)),
    section("acc-ablation", "What each part of Model B adds", "Model B re-scored with one component switched off, or added to the baseline alone.", ablationTable(d)),
    section("acc-stations", "Delhi and Lucknow separately", "Each airport is scored on its own, so a good result at one can't hide a poor one at the other. Click a row to see only that airport.", stationTable(d)),
    section("acc-tod", "By time of day (IST)", "Fog forms overnight and lifts in the morning; that's where the model earns its keep.", bucketChart(d.time_of_day, labelHours, "Share of fog hours caught by each model, by time of day", d.thresholds.min_events)),
    d.lead_time.length
      ? section("acc-lead", "By how far ahead the forecast was made", "Hours between fetching the forecast and the hour it is for. Only buckets with archived forecasts are shown.", bucketChart(d.lead_time, b => `${b.from_h}–${b.to_h} h`, "Share of fog hours caught by lead time", d.thresholds.min_events))
      : section("acc-lead", "By how far ahead the forecast was made", d.source === "live" ? "No archived forecasts fall in these lead-time buckets yet." : "Not available for this data. The backtest's forecasts are short-range forecasts stitched together after the fact, and the replay has a single forecast, so neither has a known lead time. Lead-time accuracy comes only from the live archive."),
    section("acc-wrong", "Where we get it wrong", null, wrong(d)),
  );
  body.replaceChildren(...parts);
}

// ---------- tab wiring
async function open() {
  ["live-intro", "replay-intro", "status", "app"].forEach(id => { $(id).hidden = true; });
  ["m-live", "m-replay"].forEach(id => $(id).setAttribute("aria-pressed", "false"));
  $("m-accuracy").setAttribute("aria-pressed", "true");
  const root = $("accuracy");
  root.hidden = false;
  if (!$("acc-controls")) build();
  const qs = new URLSearchParams(location.search);
  if (!acc.source) {
    acc.station = ["VIDP", "VILK"].includes(qs.get("station")) ? qs.get("station") : "all";
    acc.from = qs.get("from") || ""; acc.to = qs.get("to") || "";
    if (SOURCES.some(([k]) => k === qs.get("source"))) acc.source = qs.get("source");
    else {
      // Prefer the live archive once it has enough data; until then, open on the labelled backtest.
      acc.source = "live";
      try {
        const res = await fetch(`${API}/api/accuracy?source=live`);
        const live = res.ok ? await res.json() : null;
        if (!live || live.status !== "ok") acc.source = "backtest";
      } catch { acc.source = "backtest"; }
    }
  }
  fetchReport();
}
$("m-accuracy").onclick = open;
let resizeTimer;
window.addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(() => { if (!$("accuracy").hidden && acc.data) render(); }, 200); });
if (new URLSearchParams(location.search).get("mode") === "accuracy") open();
window.KN_ACCURACY = { acc, obsClass, pct, ci, km };
})();
