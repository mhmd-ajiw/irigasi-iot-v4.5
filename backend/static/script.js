"use strict";
const $ = s => document.querySelector(s);
const API = "";                         // kosong = backend yang sama. Contoh lain: "http://192.168.43.1:8000"
const COLORS = ["#1b7a4e", "#7c3aed", "#c85a32"];
const ZONE_BG = ["var(--pri-soft)", "var(--orchid-soft)", "var(--terra-soft)"];
const ZONE_SPECIES = ["Foliage Tropis", "Anggrek / Bunga", "Herba & Terakota"];
const STATUS = {
  ok:["Normal","ok"],
  dry:["Kering","warn"],
  watering:["Sedang disiram","ok"],
  waiting:["Menunggu resapan","warn"],
  locked:["Terkunci (anomali)","bad"]
};

let pulseSec = 4;
let lastHistory = [];
let lastEvents = [];
let eventFilter = "all";
let chatBusy = false;
const hiddenSeries = new Set();

// ---- Helper UI: Toast & Tema & Panduan ----
function toast(msg, kind = "ok") {
  const wrap = $("#toasts"), el = document.createElement("div");
  el.className = "toast " + kind;
  el.textContent = msg;
  wrap.append(el);
  setTimeout(() => el.remove(), 3500);
}

(function initTheme() {
  const saved = localStorage.getItem("kebun-theme");
  const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme:dark)").matches;
  const theme = saved || (prefersDark ? "dark" : "light");
  document.documentElement.setAttribute("data-theme", theme);
  const syncIcon = t => {
    $("#themeIcon").innerHTML = t === "dark"
      ? '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>'
      : '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>';
  };
  syncIcon(theme);
  $("#btnTheme").addEventListener("click", () => {
    const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("kebun-theme", next);
    syncIcon(next);
    renderChartSvg();
  });
})();

$("#btnGuide").addEventListener("click", () => $("#guideModal").classList.add("open"));
$("#closeGuide").addEventListener("click", () => $("#guideModal").classList.remove("open"));
$("#guideModal").addEventListener("click", e => { if (e.target === $("#guideModal")) $("#guideModal").classList.remove("open"); });

// Ilustrasi tanaman berbeda untuk setiap zona dalam pot terakota
function plantSvg(idx) {
  if (idx === 1) {
    // Zona 1: Daun Tropis Zamrud
    return `<svg width="38" height="38" viewBox="0 0 36 36" fill="none" aria-hidden="true">
      <path d="M11 26h14l-1.6 6H12.6L11 26Z" fill="#c86b47" stroke="#96492c" stroke-width="1.4"/>
      <rect x="9.5" y="24" width="17" height="2.4" rx="1.2" fill="#d97f5c" stroke="#96492c" stroke-width="1.3"/>
      <path d="M18 24V12" stroke="#1b7a4e" stroke-width="2.2" stroke-linecap="round"/>
      <path d="M18 19c-5.5 0-8.5-3.2-8.5-7.5 4.6 0 7.8 2.4 8.5 7.5Z" fill="#229963"/>
      <path d="M18 16c5.5 0 8.5-3.2 8.5-7.5-4.6 0-7.8 2.4-8.5 7.5Z" fill="#1b7a4e"/>
      <path d="M18 12.5c-2.5-3.5-1.5-6.5 0-8 1.5 1.5 2.5 4.5 0 8Z" fill="#34c77b"/>
    </svg>`;
  }
  if (idx === 2) {
    // Zona 2: Tanaman Berbunga Lavender / Anggrek
    return `<svg width="38" height="38" viewBox="0 0 36 36" fill="none" aria-hidden="true">
      <path d="M11 26h14l-1.6 6H12.6L11 26Z" fill="#c86b47" stroke="#96492c" stroke-width="1.4"/>
      <rect x="9.5" y="24" width="17" height="2.4" rx="1.2" fill="#d97f5c" stroke="#96492c" stroke-width="1.3"/>
      <path d="M18 24V13" stroke="#1b7a4e" stroke-width="2.1" stroke-linecap="round"/>
      <path d="M18 21c-4.5 0-7-2.2-7-5 3.6 0 6.2 1.7 7 5Z" fill="#1b7a4e"/>
      <path d="M18 21c4.5 0 7-2.2 7-5-3.6 0-6.2 1.7-7 5Z" fill="#229963"/>
      <circle cx="18" cy="10" r="3.2" fill="#8b5cf6"/>
      <circle cx="14" cy="12" r="2.6" fill="#a78bfa"/>
      <circle cx="22" cy="12" r="2.6" fill="#7c3aed"/>
      <circle cx="18" cy="11.5" r="1.5" fill="#fbbf24"/>
    </svg>`;
  }
  // Zona 3: Herba & Bunga Marigold / Terakota
  return `<svg width="38" height="38" viewBox="0 0 36 36" fill="none" aria-hidden="true">
    <path d="M11 26h14l-1.6 6H12.6L11 26Z" fill="#c86b47" stroke="#96492c" stroke-width="1.4"/>
    <rect x="9.5" y="24" width="17" height="2.4" rx="1.2" fill="#d97f5c" stroke="#96492c" stroke-width="1.3"/>
    <path d="M18 24V13" stroke="#1b7a4e" stroke-width="2.1" stroke-linecap="round"/>
    <path d="M18 20c-4.5 0-6.8-2-6.8-4.8 3.6 0 6 1.6 6.8 4.8Z" fill="#229963"/>
    <path d="M18 18.5c4.5 0 6.8-2 6.8-4.8-3.6 0-6 1.6-6.8 4.8Z" fill="#1b7a4e"/>
    <circle cx="18" cy="10" r="4" fill="#f59e0b"/>
    <circle cx="18" cy="10" r="2" fill="#c85a32"/>
  </svg>`;
}

// ---- 1. Fungsi pembantu: panggil backend ----
async function call(path, body) {
  const r = await fetch(API + path, body ? { method:"POST", headers:{ "Content-Type":"application/json" }, body:JSON.stringify(body) } : undefined);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Permintaan ditolak");
  return data;
}
const set = (id, v) => { $(id).textContent = (v === null || v === undefined) ? "-" : v; };

// ---- 2. Kartu tanaman (dibuat sekali) ----
for (let i = 1; i <= 3; i++) {
  const c = document.createElement("article");
  c.className = "card zone-card";
  c.id = "z" + i;
  c.innerHTML = `
    <div class="zone-accent" style="background:${COLORS[i - 1]}"></div>
    <div class="zone-top">
      <div>
        <span class="zone-kicker" style="background:${ZONE_BG[i - 1]};color:${COLORS[i - 1]}">Zona ${i} · ${ZONE_SPECIES[i - 1]}</span>
        <h2 class="card-title" data-k="name" style="font-size:16.5px;margin-top:2px">Tanaman ${i}</h2>
        <div class="big num" data-k="moist" style="margin-top:8px">-</div>
      </div>
      <div class="plant-avatar">
        ${plantSvg(i)}
        <svg class="water-drops" viewBox="0 0 62 62" fill="none">
          <path d="M18 10l-2 5M31 7l-2 5M44 11l-2 5" stroke="#0284c7" stroke-width="2" stroke-linecap="round"/>
        </svg>
      </div>
    </div>

    <div class="bar-wrap" title="Penanda terakota: batas mulai siram · Penanda biru: target kelembapan">
      <div class="bar"><i data-k="bar"></i></div>
      <span class="bar-marker" data-k="markLow" style="left:0%"></span>
      <span class="bar-marker target" data-k="markTarget" style="left:0%"></span>
    </div>
    <div class="bar-legend" data-k="limit">Mulai siram ≤ -% · Target -%</div>

    <div class="zone-tags">
      <span class="tag" data-k="status">-</span>
      <span class="tag" data-k="pump">Pompa mati</span>
    </div>

    <div class="zone-specs">
      <span>Sensor mentah</span>
      <b class="num" data-k="raw">-</b>
    </div>

    <div class="zone-msg warn" data-k="msg"></div>

    <div class="zone-actions">
      <button type="button" data-a="water" class="water-btn">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M12 2.69l5.66 5.66a8 8 0 1 1-11.31 0z"/></svg>
        <span data-k="waterLabel">Siram (4 dtk)</span>
      </button>
      <button type="button" data-a="stop">
        <span>Stop</span>
      </button>
      <button type="button" data-a="reset" class="warn-btn" style="display:none">
        <span>Buka kunci</span>
      </button>
    </div>`;

  c.addEventListener("click", async e => {
    const btn = e.target.closest("[data-a]");
    if (!btn || btn.dataset.busy === "1") return;
    const a = btn.dataset.a;
    btn.dataset.busy = "1";
    btn.disabled = true;
    try {
      if (a === "water") { await call("/api/pump", { zone:i, sec:pulseSec }); toast(`Menyiram Zona ${i} (${pulseSec} detik)...`); }
      if (a === "stop")  { await call("/api/pump", { zone:i, sec:0 }); toast(`Pompa Zona ${i} dihentikan.`); }
      if (a === "reset") { await call(`/api/zone/${i}/reset`, {}); toast(`Kunci anomali Zona ${i} dibuka.`); }
    } catch (err) {
      toast(err.message, "bad");
    } finally {
      delete btn.dataset.busy;
      btn.disabled = false;
      await refresh();
    }
  });
  $("#zones").append(c);
}

// ---- 3. Tampilkan data /api/state ke layar ----
function updateRssiBars(rssi) {
  const bars = $("#rssiBars").children;
  let lvl = 0;
  if (rssi !== null && rssi !== undefined) {
    if (rssi >= -60) lvl = 4;
    else if (rssi >= -72) lvl = 3;
    else if (rssi >= -82) lvl = 2;
    else lvl = 1;
  }
  for (let i = 0; i < 4; i++) bars[i].className = i < lvl ? "on" : "";
}

function renderEvents() {
  const tb = $("#events");
  tb.replaceChildren();
  const filtered = lastEvents.filter(e => {
    if (eventFilter === "all") return true;
    if (eventFilter === "sys") return !e.zone;
    return String(e.zone) === eventFilter;
  });
  if (!filtered.length) {
    const tr = document.createElement("tr"), td = document.createElement("td");
    td.colSpan = 2; td.className = "sub"; td.style.textAlign = "center"; td.style.padding = "20px";
    td.textContent = "Belum ada catatan kejadian pada filter ini.";
    tr.append(td); tb.append(tr); return;
  }
  filtered.forEach(e => {
    const tr = document.createElement("tr"), a = document.createElement("td"), b = document.createElement("td");
    a.className = "num sub";
    a.textContent = new Date(e.ts * 1000).toLocaleTimeString("id-ID");
    if (e.zone) {
      const badge = document.createElement("span");
      badge.className = "ev-zone";
      badge.style.background = COLORS[(e.zone - 1) % COLORS.length];
      badge.textContent = "Z" + e.zone;
      b.append(badge);
    }
    b.append(document.createTextNode(e.text));
    tr.append(a, b);
    tb.append(tr);
  });
}

function render(S) {
  if (S.pulse_sec) pulseSec = S.pulse_sec;

  // KPI Summary Strip (murni kalkulasi dari data S)
  const validMoist = (S.zones || []).map(z => z.moist).filter(v => v !== null && v !== undefined);
  const avgMoist = validMoist.length ? Math.round(validMoist.reduce((a, b) => a + b, 0) / validMoist.length) : null;
  set("#kpiMoist", avgMoist === null ? "-" : avgMoist + "%");
  const dryCount = (S.zones || []).filter(z => z.status === "dry").length;
  set("#kpiMoistSub", dryCount > 0 ? `${dryCount} zona butuh air` : `${validMoist.length} zona terpantau`);

  const activePumps = (S.zones || []).filter(z => z.pump).length;
  set("#kpiPump", activePumps > 0 ? `${activePumps} Aktif` : "Siaga");
  set("#kpiPumpSub", S.auto ? "Mode otomatis aktif" : "Mode kontrol manual");

  const lockedZones = (S.zones || []).filter(z => z.status === "locked").length;
  const issueCount = (!S.online ? 1 : 0) + lockedZones;
  set("#kpiHealth", issueCount === 0 ? "Optimal" : `${issueCount} Peringatan`);
  $("#kpiHealth").className = "kpi-val " + (issueCount === 0 ? "ok" : "bad");
  set("#kpiHealthSub", issueCount === 0 ? "Semua sistem berjalan normal" : "Perlu pemeriksaan segera");

  // Status Sistem
  set("#vEsp", S.online ? "Online" : "Offline");
  $("#vEsp").className = S.online ? "ok" : "bad";
  $("#connDot").className = "dot " + (S.online ? "ok" : "bad");
  $("#connText").textContent = S.online ? "ESP32 Terhubung" : "ESP32 Offline";

  set("#vRssi", S.rssi === null ? "-" : S.rssi + " dBm");
  updateRssiBars(S.rssi);
  set("#vAge", S.age === null ? "-" : S.age + " detik lalu");
  set("#vSim", S.simulate ? "Aktif (Simulasi)" : "Tidak (Hardware)");
  $("#vAuto").checked = S.auto;
  $("#autoDesc").textContent = S.auto
    ? "Aktif: pompa menyiram otomatis saat kelembapan di bawah batas."
    : "Nonaktif (Manual): pompa hanya menyala saat tombol Siram ditekan.";

  // Zona Tanaman
  S.zones.forEach((z, idx) => {
    const c = $("#z" + z.i), q = k => c.querySelector(`[data-k="${k}"]`), st = STATUS[z.status] || STATUS.ok;
    c.className = "card zone-card"
      + (z.pump || z.status === "watering" ? " is-watering" : "")
      + (z.status === "dry" ? " is-dry" : "")
      + (z.status === "locked" ? " is-locked" : "");

    q("name").textContent = z.name;
    const legName = $("#legName" + idx);
    if (legName) legName.textContent = z.name;

    q("moist").textContent = z.moist === null ? "-" : Math.round(z.moist) + "%";
    const barEl = q("bar");
    barEl.style.width = Math.max(0, Math.min(100, z.moist || 0)) + "%";
    barEl.style.background = z.status === "locked" ? "var(--bad)" : z.status === "dry" ? "var(--warn)" : z.pump ? "var(--water)" : COLORS[idx % COLORS.length];

    q("markLow").style.left = Math.max(0, Math.min(100, z.low || 0)) + "%";
    q("markTarget").style.left = Math.max(0, Math.min(100, z.target || 0)) + "%";

    q("status").textContent = st[0];
    q("status").className = "tag " + st[1];
    q("pump").textContent = z.pump ? "Pompa menyala" : "Pompa mati";
    q("pump").className = "tag " + (z.pump ? "pump-on" : "");
    q("limit").textContent = `Batas mulai siram ≤ ${z.low}% · Target ideal ${z.target}%`;
    q("raw").textContent = z.raw === null ? "-" : z.raw;
    q("msg").textContent = z.msg || "";
    q("waterLabel").textContent = `Siram (${pulseSec} dtk)`;

    const waterBtn = c.querySelector('[data-a="water"]');
    if (waterBtn.dataset.busy !== "1") {
      waterBtn.disabled = !S.online || z.pump === 1;
    }
    c.querySelector('[data-a="reset"]').style.display = z.status === "locked" ? "" : "none";
  });

  // Banner Peringatan
  const w = [];
  if (!S.online) w.push("ESP32 tidak mengirim data.");
  S.zones.filter(z => z.status === "locked").forEach(z => w.push(z.name + ": anomali, cek selang/pompa."));
  const banner = $("#banner");
  banner.style.display = w.length ? "flex" : "none";
  banner.className = S.zones.some(z => z.status === "locked") ? "danger" : "";
  banner.textContent = w.join(" • ");

  lastEvents = S.events || [];
  renderEvents();
}

$("#eventFilters").addEventListener("click", e => {
  const btn = e.target.closest("[data-f]");
  if (!btn) return;
  eventFilter = btn.dataset.f;
  $("#eventFilters").querySelectorAll(".filter-pill").forEach(b => b.classList.toggle("active", b === btn));
  renderEvents();
});

// ---- 4. Grafik dari /api/history (area fill lembut + legenda + tooltip) ----
function renderChartSvg() {
  const h = lastHistory, svg = $("#chart"), empty = $("#chartEmpty"), tip = $("#chartTip");
  svg.replaceChildren();
  tip.style.display = "none";
  if (!h || h.length < 2) {
    svg.style.display = "none";
    empty.style.display = "block";
    return;
  }
  svg.style.display = "block";
  empty.style.display = "none";

  const W = 640, H = 215, L = 36, R = 12, T = 10, B = 28;
  const t0 = h[0].ts, t1 = h[h.length - 1].ts;
  const X = t => L + (t - t0) / ((t1 - t0) || 1) * (W - L - R);
  const Y = v => H - B - Math.max(0, Math.min(100, v)) / 100 * (H - B - T);
  const NS = "http://www.w3.org/2000/svg";
  const mk = (n, a, parent = svg) => {
    const e = document.createElementNS(NS, n);
    for (const k in a) e.setAttribute(k, a[k]);
    parent.append(e);
    return e;
  };

  // Gradient definitions for smooth botanical area fills
  const defs = mk("defs", {});
  COLORS.forEach((col, i) => {
    const g = mk("linearGradient", { id:"gradZ" + i, x1:"0", y1:"0", x2:"0", y2:"1" }, defs);
    mk("stop", { offset:"0%", "stop-color":col, "stop-opacity":"0.18" }, g);
    mk("stop", { offset:"100%", "stop-color":col, "stop-opacity":"0.01" }, g);
  });

  [0, 25, 50, 75, 100].forEach(v => {
    mk("line", { x1:L, x2:W - R, y1:Y(v), y2:Y(v), stroke:"currentColor", "stroke-opacity":"0.12", "stroke-width":1 });
    mk("text", { x:2, y:Y(v) + 4 }).textContent = v + "%";
  });

  [0, 0.25, 0.5, 0.75, 1].forEach((frac, idx) => {
    const ts = t0 + (t1 - t0) * frac;
    const x = X(ts);
    const lbl = new Date(ts * 1000).toLocaleTimeString("id-ID", { hour:"2-digit", minute:"2-digit" });
    mk("text", { x:x, y:H - 6, "text-anchor": idx === 0 ? "start" : idx === 4 ? "end" : "middle" }).textContent = lbl;
  });

  const drawSeries = (get, color, dash, gradId) => {
    const valid = h.filter(p => get(p) !== null && get(p) !== undefined);
    if (!valid.length) return;
    const coords = valid.map(p => [X(p.ts), Y(get(p))]);
    if (gradId && coords.length > 1) {
      const areaPts = [
        `${coords[0][0].toFixed(1)},${(H - B).toFixed(1)}`,
        ...coords.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`),
        `${coords[coords.length - 1][0].toFixed(1)},${(H - B).toFixed(1)}`
      ].join(" ");
      mk("polygon", { points:areaPts, fill:`url(#${gradId})` });
    }
    const pts = coords.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
    mk("polyline", { points:pts, fill:"none", stroke:color, "stroke-width":2.3, "stroke-linecap":"round", "stroke-linejoin":"round", "stroke-dasharray":dash || "" });
  };

  [0, 1, 2].forEach(i => {
    if (!hiddenSeries.has(String(i))) drawSeries(p => p.m[i], COLORS[i], "", "gradZ" + i);
  });

  const cross = mk("line", { x1:0, x2:0, y1:T, y2:H - B, stroke:"currentColor", "stroke-opacity":"0.35", "stroke-dasharray":"3 3", style:"display:none" });
  const hit = mk("rect", { x:L, y:T, width:W - L - R, height:H - B - T, fill:"transparent", style:"cursor:crosshair" });

  const showAt = clientX => {
    const rect = svg.getBoundingClientRect();
    if (!rect.width) return;
    const vx = (clientX - rect.left) / rect.width * W;
    const targetTs = t0 + Math.max(0, Math.min(1, (vx - L) / (W - L - R))) * (t1 - t0);
    let best = h[0], bestDist = Math.abs(h[0].ts - targetTs);
    for (let i = 1; i < h.length; i++) {
      const d = Math.abs(h[i].ts - targetTs);
      if (d < bestDist) { bestDist = d; best = h[i]; }
    }
    const cx = X(best.ts);
    cross.setAttribute("x1", cx); cross.setAttribute("x2", cx); cross.style.display = "block";
    const fmt = v => (v === null || v === undefined) ? "-" : Math.round(v) + "%";
    const n0 = $("#legName0").textContent, n1 = $("#legName1").textContent, n2 = $("#legName2").textContent;
    const rows = [
      { label: n0, val: fmt(best.m[0]), color: COLORS[0] },
      { label: n1, val: fmt(best.m[1]), color: COLORS[1] },
      { label: n2, val: fmt(best.m[2]), color: COLORS[2] }
    ];
    tip.replaceChildren();
    const head = document.createElement("div");
    head.style.cssText = "font-weight:700;margin-bottom:4px";
    head.textContent = new Date(best.ts * 1000).toLocaleTimeString("id-ID");
    tip.append(head);
    rows.forEach(r => {
      const row = document.createElement("div");
      row.style.color = r.color;
      row.textContent = r.label + ": ";
      const b = document.createElement("b");
      b.textContent = r.val;
      row.append(b);
      tip.append(row);
    });
    tip.style.display = "block";
    const leftPct = (cx / W) * 100;
    tip.style.left = leftPct > 65 ? "auto" : `calc(${leftPct}% + 10px)`;
    tip.style.right = leftPct > 65 ? `calc(${100 - leftPct}% + 10px)` : "auto";
    tip.style.top = "12px";
  };

  hit.addEventListener("mousemove", e => showAt(e.clientX));
  hit.addEventListener("touchmove", e => { if (e.touches[0]) showAt(e.touches[0].clientX); }, { passive:true });
  hit.addEventListener("mouseleave", () => { cross.style.display = "none"; tip.style.display = "none"; });
}

$("#chartLegend").addEventListener("click", e => {
  const btn = e.target.closest("[data-series]");
  if (!btn) return;
  const key = btn.dataset.series;
  if (hiddenSeries.has(key)) hiddenSeries.delete(key);
  else hiddenSeries.add(key);
  btn.classList.toggle("off", hiddenSeries.has(key));
  renderChartSvg();
});

async function drawChart() {
  try {
    lastHistory = await call("/api/history?minutes=" + $("#range").value);
    renderChartSvg();
  } catch (e) { /* biarkan grafik terakhir tetap tampil bila gagal sesaat */ }
}

// ---- 5. Pilihan model AI ----
async function loadModels() {
  try {
    const d = await call("/api/ai/models"), sel = $("#model");
    sel.replaceChildren(...d.models.map(m => {
      const o = document.createElement("option");
      o.value = m.key;
      o.textContent = m.label + (m.installed ? "" : " (belum diunduh)");
      o.selected = m.key === d.active;
      return o;
    }));
    const a = d.models.find(m => m.key === d.active);
    set("#modelInfo", !d.reachable ? "Ollama tidak terjangkau" : a && a.loaded ? "Siap (dimuat)" : "Idle");
    $("#modelInfo").className = "tag " + (!d.reachable ? "bad" : a && a.loaded ? "ok" : "");
  } catch (e) {
    set("#modelInfo", "Gagal memuat");
    $("#modelInfo").className = "tag bad";
  }
}

$("#model").addEventListener("change", async e => {
  e.target.disabled = true;
  set("#modelInfo", "Memuat model...");
  try {
    await call("/api/ai/model", { key:e.target.value });
    toast("Model AI berhasil diganti.");
  } catch (err) {
    toast(err.message, "bad");
  }
  e.target.disabled = false;
  loadModels();
});

// ---- 6. Chat AI ----
function formatAction(a) {
  if (typeof a === "string") return a;
  if (!a || typeof a !== "object") return "";
  return `${a.zone ? "Zona " + a.zone : "Semua zona"} (${a.sec} dtk) — ${a.message || (a.executed ? "dijalankan" : "ditolak")}`;
}

function addLabel(box, label) {
  if (!label || !label.teks) return;
  const l = document.createElement("div");
  l.className = "msg-label lvl-" + String(label.level).replace(/[^a-z]/g, "");
  l.textContent = label.teks;                       // teks dari server: tampilkan sebagai teks, bukan HTML
  box.append(l);
}

function addMsg(text, me, action) {
  const welcome = $("#chatWelcome");
  if (welcome) welcome.remove();
  const d = document.createElement("div");
  d.className = "msg" + (me ? " me" : "");
  d.textContent = text;
  if (action) {
    const act = document.createElement("div");
    act.className = "msg-action";
    act.textContent = "Aksi: " + formatAction(action);
    d.append(document.createElement("br"), act);
  }
  $("#chat").append(d);
  $("#chat").scrollTop = 1e9;
  return d;
}

async function sendChat(q) {
  if (chatBusy) return;
  chatBusy = true;
  $("#chatSubmit").disabled = true;
  addMsg(q, true);
  const wait = addMsg("AI sedang menganalisis kebun...");
  try {
    const r = await call("/api/chat", { message:q });
    wait.textContent = r.answer;
    if (r.action) {
      const act = document.createElement("div");
      act.className = "msg-action";
      act.textContent = "Aksi: " + formatAction(r.action);
      wait.append(document.createElement("br"), act);
    }
    addLabel(wait, r.label);
  } catch (err) {
    wait.textContent = "Gagal: " + err.message;
  } finally {
    chatBusy = false;
    $("#chatSubmit").disabled = false;
    $("#chat").scrollTop = 1e9;
    refresh();
  }
}

$("#form").addEventListener("submit", async e => {
  e.preventDefault();
  const q = $("#q").value.trim();
  if (!q || chatBusy) return;
  $("#q").value = "";
  sendChat(q);
});

$("#quickPrompts").addEventListener("click", e => {
  const btn = e.target.closest("[data-q]");
  if (!btn || chatBusy) return;
  sendChat(btn.dataset.q);
});

// ---- 7. Sakelar otomatis ----
$("#vAuto").addEventListener("change", async e => {
  try {
    const c = await call("/api/config");
    c.auto = e.target.checked;
    await call("/api/config", c);
    toast(c.auto ? "Mode otomatis diaktifkan." : "Mode manual diaktifkan.");
  } catch (err) {
    e.target.checked = !e.target.checked;
    toast(err.message, "bad");
  }
});

// ---- 8. Pengulangan ----
async function refresh() {
  try {
    render(await call("/api/state"));
  } catch (e) {
    set("#vEsp", "server tidak terjangkau");
    $("#vEsp").className = "bad";
    $("#connDot").className = "dot bad";
    $("#connText").textContent = "Server Terputus";
  }
}

$("#range").addEventListener("change", drawChart);
refresh(); drawChart(); loadModels();
setInterval(refresh, 2000);
setInterval(drawChart, 15000);
setInterval(loadModels, 20000);
