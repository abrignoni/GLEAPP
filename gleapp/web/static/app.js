"use strict";
/* GLEAPP review gallery client */

const $ = (s, r = document) => r.querySelector(s);
const api = (u, opt) => fetch(u, opt).then(r => r.json());
const cssEsc = (typeof CSS !== "undefined" && CSS.escape)
  ? s => CSS.escape(s) : s => String(s).replace(/[^\w-]/g, "\\$&");
const esc = s => String(s ?? "").replace(/[&<>"]/g, c =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

const state = {
  files: [], total: 0, page: 1, pageSize: 200,
  sel: new Set(), lastClick: null, focus: null,
  similarOf: null, vstack: null, stack: null, container: null, containerName: "", ctxIds: [],
  back: null,                     // where "Back to all" returns: {page, focus, top, left}
  cats: [],                     // [{code,name,color,notable,position,active}]
  keyframeCache: new Map(),
  metaOpen: false,
  sources: [],
  view: "grid",                   // "grid" | "list"
  listCols: null,                 // Set of visible column keys (list view)
  sortCol: "file_path", sortDir: "asc",
  colFilters: {},                 // { colKey: [{col,op,val}, …] }
  colWidths: {},                  // { colId: pixels } — list-view column widths
  tz: "UTC",                      // display timezone for epoch timestamps (not EXIF)
};

function toast(msg, ms, onClick) {
  const t = $("#toast");
  t.textContent = msg; t.style.display = "block";
  t.classList.toggle("clickable", !!onClick);
  t.onclick = onClick || null;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.style.display = "none", ms || 1800);
}

/* Ask the desktop/OS to open a folder in its file manager (best-effort - a
   plain browser tab with no native window has nowhere to send this). */
async function openFolder(path) {
  const r = await api("/api/open-folder", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path })
  });
  if (r.error) toast(r.message || "Could not open that folder");
}

/* Report exports also land in a 🔔 dropdown that stays until dismissed, since
   the toast confirming one is gone in a few seconds. */
let reportNotifications = [];
function addReportNotification(dir, label) {
  reportNotifications.unshift({
    id: Date.now() + Math.random(), dir, label, ts: new Date(),
  });
  reportNotifications = reportNotifications.slice(0, 8);
  renderNotifyMenu();
  $("#notifyDot").hidden = false;
}
function renderNotifyMenu() {
  const m = $("#notifyMenu");
  if (!reportNotifications.length) {
    m.innerHTML = "<div class='empty'>No report exports yet</div>";
    return;
  }
  m.innerHTML = reportNotifications.map(n => `
    <button type="button" class="nitem" data-id="${n.id}">
      <div class="nlbl"><span>${esc(n.label)}</span><span class="nts">${
        n.ts.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
      }</span></div>
      <div class="ndir">${esc(n.dir)}</div>
    </button>`).join("")
    + `<div class="nfoot"><button type="button" id="notifyClear">Clear</button></div>`;
}
/* Header dropdowns (the recent-exports bell and the grouped ☰ Menu) share this
   open/close/position plumbing - only one is open at a time, and either closes
   on an outside click. */
function toggleHdrMenu(btn, menu) {
  if (menu.style.display === "block") { menu.style.display = "none"; return; }
  document.querySelectorAll(".hdrmenu").forEach(m => m.style.display = "none");
  const b = btn.getBoundingClientRect();
  menu.style.display = "block";
  menu.style.top = (b.bottom + 4) + "px";
  menu.style.left = Math.max(4, b.right - menu.offsetWidth) + "px";
}
document.addEventListener("click", e => {
  if (e.target.closest(".hdrmenu") || e.target.closest("#btnNotify") || e.target.closest("#btnMenu")
      || e.target.closest("#btnRefMenuLauncher"))
    return;
  document.querySelectorAll(".hdrmenu").forEach(m => m.style.display = "none");
});

function toggleNotifyMenu() {
  if ($("#notifyMenu").style.display === "block") {
    $("#notifyMenu").style.display = "none";
    return;
  }
  renderNotifyMenu();
  toggleHdrMenu($("#btnNotify"), $("#notifyMenu"));
  $("#notifyDot").hidden = true;
}
$("#btnNotify").onclick = toggleNotifyMenu;
$("#notifyMenu").addEventListener("click", e => {
  if (e.target.id === "notifyClear") {
    reportNotifications = [];
    renderNotifyMenu();
    return;
  }
  const item = e.target.closest(".nitem");
  if (!item) return;
  const n = reportNotifications.find(x => x.id == item.dataset.id);
  if (n) openFolder(n.dir);
  $("#notifyMenu").style.display = "none";
});

/* Every source that flagged a file (Project VIC, the hash stash, other sets).
   A file matched before sources were kept has one, read from the old columns. */
function hashSources(f) {
  try {
    const v = f.hashset_sources ? JSON.parse(f.hashset_sources) : null;
    if (Array.isArray(v) && v.length) return v;
  } catch (e) { /* fall through to the single-source columns */ }
  if (!f.hashset_hit) return [];
  return [{
    src: f.hashset_hit === "Local Hash Stash" ? "stash"
      : f.hashset_kind === "known-good" ? "good" : "other",
    name: f.hashset_hit, kind: f.hashset_kind, category: f.hashset_cat,
  }];
}
/* For a property list with a file inside it, which of the two a hit is of; "" for any
   other file. Mirrors plistmedia.hit_is_of: a perceptual hash is of the picture inside. */
const hitInside = (f, s) => s.of === "inside"
  || (!!f.inside_desc && String(s.via || "").startsWith("phash"));
const hitIsOf = (f, s) => hitInside(f, s) ? "the file inside the property list"
  : f.inside_desc ? "the property list itself" : "";
function headlineIsOf(f) {
  return [...new Set(hashSources(f).filter(s => s.name === f.hashset_hit)
    .map(s => hitIsOf(f, s)).filter(Boolean))].join(" and ");
}
function hashBadges(f) {
  // one badge per kind of source, however many sets of that kind matched, and one of
  // its own for hits of the file inside a property list
  const groups = new Map();
  for (const s of hashSources(f)) {
    const k = s.src + (hitInside(f, s) ? "|inside" : "");
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(s);
  }
  const out = [];
  for (const list of groups.values()) {
    const src = list[0].src;
    const of = hitIsOf(f, list[0]);
    const tail = of ? ` — this hit is of ${of}` : "";
    const mark = hitInside(f, list[0]) ? " INSIDE" : "";
    const what = list.map(s => s.name + (hasCat(s.category) ? ` — category ${s.category}` : "")).join("; ");
    if (src === "vic")
      out.push(`<span class="b vic" title="${esc(`In Project VIC hash set: ${what}${tail}`)}">VIC${mark}</span>`);
    else if (src === "stash") {
      const cat = hasCat(list[0].category) ? ` — category ${list[0].category}` : "";
      out.push(`<span class="b stash" title="${esc(`In your local hash stash — you previously categorized ${of ? `a file with the same MD5 as ${of}` : "this file"}${cat}`)}">STASH${mark}</span>`);
    } else if (src === "good")
      out.push(`<span class="b good" title="${esc(what + tail)}">${
        esc(String(list[0].name).split(/[\s_-]/)[0].toUpperCase().slice(0, 6))}${mark}</span>`);
    else
      out.push(`<span class="b hit" title="${esc(what + tail)}">HASH${mark}</span>`);
  }
  return out.join("");
}
const SRC_LABEL = { vic: "Project VIC", stash: "Hash stash", other: "Hash set", good: "Known-good set" };
function matchedInText(f) {
  return hashSources(f).map(s => {
    const bits = [];
    if (s.src !== "stash" && s.name) bits.push(s.name);
    if (hasCat(s.category)) bits.push(`category ${s.category}`);
    const of = hitIsOf(f, s);
    return (SRC_LABEL[s.src] || "Hash set") + (bits.length ? ` (${bits.join(", ")})` : "")
      + (of ? `: ${of}` : "");
  }).join("; ");
}

const fmtDur = s => {
  if (!s && s !== 0) return "";
  s = Math.round(s); const m = Math.floor(s / 60);
  return `${m}:${String(s % 60).padStart(2, "0")}`;
};
const fmtSize = b => !b ? "" : b > 1e6 ? (b / 1048576).toFixed(1) + " MB"
  : (b / 1024).toFixed(0) + " KB";
function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }
const diskName = f => (f.rel_path || f.path || "").split(/[\\/]/).pop();
/* preferred display name: the original file name, else the on-disk name (an MD5 for VIC imports) */
const dispName = f => f.orig_name || diskName(f) || ("file #" + f.id);
// A file joined from an app's ExoPlayer cache pieces: its path names the cache folder
// and a name GLEAPP chose, and no such file exists on the device (gleapp/exocache.py
// DERIVED_NOTE carries the same words for the HTML report).
const DERIVED_NOTE = "Derived: not a file on the device";
const isDerived = f => !!f.cache_info && f.kind !== "archive";
// a file path, escaped; for a derived file the chevron takes the place of the last
// separator, between the folder and the name GLEAPP gave it, and an info mark whose
// tooltip is the note ends the path
const pathHtml = (f, p) => {
  if (!isDerived(f) || !p) return esc(p);
  const sep = Math.max(p.lastIndexOf("/"), p.lastIndexOf("\\"));
  return `${esc(p.slice(0, Math.max(sep, 0)))}<span class="dmark">»</span>${esc(p.slice(sep + 1))}`
    + `<span class="dinfo" title="${DERIVED_NOTE}">ⓘ</span>`;
};

/* ---------- categories ---------- */
// The case's regional scheme (regions.py, sent as context.scheme): which code
// is Uncategorized and which key each locked preset takes. In a US (Project
// VIC) case 5 is Uncategorized and 0 is Non-pertinent (a real category).
let UNCAT = 5;
let PRESET_KEYS = { 0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 5 };   // key -> code
let SCHEME_LABEL = "Project VIC";
function setScheme(s) {
  if (!s) return;
  UNCAT = s.uncategorized;
  PRESET_KEYS = s.keys || {};
  SCHEME_LABEL = s.label || "Regional";
}
const hasCat = c => c != null && c !== "" && +c !== UNCAT;
const catByCode = c => state.cats.find(x => x.code === +c);
const activeCats = () => state.cats
  .filter(c => c.code !== UNCAT && c.active)
  .sort((a, b) => a.position - b.position);
// Number keys are the ones the region's scheme gives its presets (in a US
// case the Project VIC codes: 0 Non-pertinent, 1-4, 5 clears to Uncategorized).
// The examiner's own categories take the digits the scheme leaves free, in
// display order (6-9 in a US case); any past those has no key, and so has a
// preset whose scheme key is a letter.
const presetCodes = () => new Set(Object.values(PRESET_KEYS));
const customCats = () => activeCats().filter(c => !presetCodes().has(c.code));
const freeDigits = () => "0123456789".split("").filter(k => !(k in PRESET_KEYS));
const catKey = code => {
  const own = Object.keys(PRESET_KEYS).find(k => PRESET_KEYS[k] === code && /^[0-9]$/.test(k));
  if (own != null) return own;
  const i = customCats().findIndex(c => c.code === code);
  const free = freeDigits();
  return i >= 0 && i < free.length ? free[i] : null;
};
const keyCat = k => {
  k = String(k);
  if (k in PRESET_KEYS) {
    const code = PRESET_KEYS[k];
    return code === UNCAT || catByCode(code) ? code : null;
  }
  const c = customCats()[freeDigits().indexOf(k)];
  return c ? c.code : null;
};
const uncatName = () => (catByCode(UNCAT) || {}).name || "Uncategorized";
const catName = c => (catByCode(c) || {}).name || (hasCat(c) ? "Category " + c : uncatName());
const catColor = c => (catByCode(c) || {}).color || (hasCat(c) ? "#888" : "#3a3f4b");

async function refreshCats() {
  state.cats = await api("/api/categories");
  // filter dropdown
  const sel = $("#fcat"), cur = sel.value;
  sel.innerHTML = '<option value="any">Any</option>';
  state.cats.sort((a, b) => a.position - b.position).forEach(c =>
    sel.insertAdjacentHTML("beforeend",
      `<option value="${c.code}">${esc(c.name)}${c.active ? "" : " (hidden)"}</option>`));
  sel.value = cur || "any";
  // selection bar buttons, labeled with the key the keydown handler maps
  $("#selCats").innerHTML = activeCats().map(c => {
    const k = catKey(c.code);
    return `<button class="btn sm" data-cat="${c.code}"${k != null ? ` title="key ${k}"` : ""}
      style="border-color:${c.color}">${esc(c.name || "Category " + c.code)}${
        k != null ? ` <span class="muted">${k}</span>` : ""}</button>`;
  }).join("");
  // Clear cat sends the case's own Uncategorized code (5 only in a US case)
  const clr = $("#selClear"), ck = catKey(UNCAT);
  clr.dataset.cat = UNCAT;
  clr.title = ck != null ? `key ${ck}` : "";
  clr.innerHTML = `Clear cat${ck != null ? ` <span class="muted">${ck}</span>` : ""}`;
}

/* ---------- flags ---------- */
async function refreshFlags() {
  state.flags = await api("/api/flags");
  const sel = $("#fflag"), cur = sel.value;
  sel.innerHTML = '<option value="any">Any</option>';
  state.flags.slice().sort((a, b) => a.position - b.position).forEach(fl =>
    sel.insertAdjacentHTML("beforeend", `<option value="${fl.code}">${esc(fl.name)}</option>`));
  sel.value = cur || "any";
}

/* ---------- filters ---------- */
function filterParams() {
  const p = new URLSearchParams();
  const q = $("#fq").value.trim(); if (q) p.set("q", q);
  if ($("#fkind").value) p.set("kind", $("#fkind").value);
  if ($("#fcat").value !== "any") p.set("category", $("#fcat").value);
  if ($("#fflag").value !== "any") p.set("flag", $("#fflag").value);
  if ($("#fsrc").value) p.set("source", $("#fsrc").value);
  if ($("#forigin").value) p.set("origin", $("#forigin").value);
  if ($("#fc2pa").value) p.set("c2pa", $("#fc2pa").value);
  if ($("#fc2paAi").value) p.set("c2pa_ai", $("#fc2paAi").value);
  if ($("#finarch").checked) p.set("in_archive", "1");
  if ($("#findoc").checked) p.set("in_document", "1");
  if ($("#fdup").value) p.set("hasdup", $("#fdup").value);
  if ($("#ffaces").checked) p.set("faces", "1");
  if ($("#fgps").checked) p.set("has_gps", "1");
  // Dates: a file any of whose dates is in the range. The filesystem times are
  // instants, so the bounds are worked out here in the display time zone, the
  // end as the start of the day after the last (see _any_date_clause)
  const dFrom = $("#fdfrom").value, dTo = $("#fdto").value;
  if (dFrom) { p.set("any_date_from", dFrom); p.set("any_date_from_ts", zonedDayEpoch(dFrom, false)); }
  if (dTo) { p.set("any_date_to", dTo); p.set("any_date_to_ts", zonedDayEpoch(dTo, true) + 1); }
  if ($("#fdnone").checked) p.set("any_date_none", "1");
  if ($("#fhit").checked) p.set("hashset", "1");
  if ($("#fhashset").value) p.set("hashset_name", $("#fhashset").value);
  if ($("#fhidegood").checked) p.set("hidegood", "1");
  if ($("#ferr").checked) p.set("error", "1");
  if (state.vstack) p.set("vstack", state.vstack);
  if (state.stack) p.set("stack", state.stack);
  if (state.container) p.set("container", state.container);
  if (+$("#fskin").value > 0) p.set("min_skin", (+$("#fskin").value / 100).toFixed(2));
  // the list view always shows every row, duplicates included - collapsing is a
  // grid-only convenience
  if ($("#fcollapse").checked && state.view !== "list") p.set("dupes", "collapse");
  // both views sort by the same state.sortCol / state.sortDir, so switching view
  // never re-sorts the results; the grid's Sort dropdown and the list's column
  // headers are two ways to set it
  p.set("sort", state.sortCol || "file_path");
  p.set("dir", state.sortDir || "asc");
  if (state.view === "list") {
    const cf = [];
    for (const v of Object.values(state.colFilters))
      if (v && v.clauses) cf.push(...v.clauses);
    if (cf.length) p.set("colfilters", JSON.stringify(cf));
  }
  p.set("limit", state.pageSize);
  p.set("offset", (state.page - 1) * state.pageSize);
  return p;
}

/* load the current page (call reload() to also reset to page 1).
   opts.keepScroll: keep the current scroll position (used by the live refresh
   while a processing job is running). */
// Every load() is numbered, and only the newest one may draw: on a large case a
// request takes seconds, so a slower earlier reply (a sort or filter the examiner
// has already changed) must not land last and overwrite the one they asked for.
let loadSeq = 0;
async function load(opts = {}) {
  const seq = ++loadSeq;
  state.similarOf = null;
  if (!state.vstack && !state.stack && !state.container) $("#simBanner").style.display = "none";
  const scroll = { mainT: $("#main").scrollTop, mainL: $("#main").scrollLeft,
                   gridT: $("#grid").scrollTop, gridL: $("#grid").scrollLeft };
  const t0 = performance.now();
  const d = await api("/api/files?" + filterParams());
  if (seq !== loadSeq) return;                 // a newer load() has superseded this one
  const tGot = performance.now();
  state.total = d.total;
  const pages = Math.max(1, Math.ceil(d.total / state.pageSize));
  if (state.page > pages) { state.page = pages; return load(opts); }
  state.files = d.files;
  renderFiles(d.files);
  renderPager();
  noteTiming(seq, t0, tGot, d);
  updateStat();
  refreshSections();
  if (opts.keepScroll) {
    $("#main").scrollTop = scroll.mainT; $("#main").scrollLeft = scroll.mainL;
    $("#grid").scrollTop = scroll.gridT; $("#grid").scrollLeft = scroll.gridL;
  } else if (opts.place) {
    // returning from a search / group view: land where the examiner was
    $("#main").scrollTop = opts.place.top; $("#main").scrollLeft = opts.place.left;
    if (opts.place.focus != null && state.files.some(f => f.id === opts.place.focus)) {
      setFocus(opts.place.focus);
      revealFile(opts.place.focus);
    }
  } else {
    $("#main").scrollTop = 0;
    // list view scrolls horizontally - a new sort/filter shouldn't fling it sideways
    if (state.view === "list") $("#main").scrollLeft = scroll.mainL;
  }
}
function reload() {
  state.page = 1; state.vstack = null; state.stack = null; state.container = null;
  state.back = null;
  state.sel.clear(); load();
}

/* A search (find similar, find matching faces) or a group view replaces the
   gallery; remember where the examiner was so "Back to all" returns there rather
   than to the top of page 1. Only the first hop is kept: a search launched from
   inside another one still returns to the original spot. */
function rememberPlace(fileId) {
  if (state.similarOf || state.vstack || state.stack || state.container) return;
  state.back = { page: state.page, focus: fileId != null ? fileId : state.focus,
                 top: $("#main").scrollTop, left: $("#main").scrollLeft };
}
function backToPlace() {
  const b = state.back;
  state.back = null; state.vstack = null; state.stack = null; state.container = null;
  if (b) state.page = b.page;
  return load(b ? { place: b } : {});
}

function renderPager() {
  const pages = Math.max(1, Math.ceil(state.total / state.pageSize));
  const p = state.page;
  const from = state.total ? (p - 1) * state.pageSize + 1 : 0;
  const to = Math.min(p * state.pageSize, state.total);
  const hide = !!state.similarOf || pages <= 1;
  const html = hide ? "" : `
    <button data-p="1" ${p <= 1 ? "disabled" : ""}>&laquo; First</button>
    <button data-p="${p - 1}" ${p <= 1 ? "disabled" : ""}>&lsaquo; Prev</button>
    <span>Page <input id="pageIn" type="number" min="1" max="${pages}" value="${p}"> of <b>${pages}</b></span>
    <button data-p="${p + 1}" ${p >= pages ? "disabled" : ""}>Next &rsaquo;</button>
    <button data-p="${pages}" ${p >= pages ? "disabled" : ""}>Last &raquo;</button>
    <span style="margin-left:8px"><b>${from.toLocaleString()}–${to.toLocaleString()}</b> of <b>${state.total.toLocaleString()}</b></span>`;
  for (const el of [$("#pagerTop"), $("#pagerBot")]) {
    el.innerHTML = html;
    el.classList.toggle("hidden", hide);
    el.querySelectorAll("[data-p]").forEach(b =>
      b.onclick = () => gotoPage(+b.dataset.p));
    const inp = el.querySelector("#pageIn");
    if (inp) {
      inp.id = "";                       // avoid dup ids across the two pagers
      inp.addEventListener("change", () => gotoPage(+inp.value));
      inp.addEventListener("keydown", e => {
        if (e.key === "Enter") gotoPage(+inp.value);
      });
    }
  }
}
function gotoPage(n) {
  const pages = Math.max(1, Math.ceil(state.total / state.pageSize));
  n = Math.min(pages, Math.max(1, n || 1));
  if (n === state.page) return;
  state.page = n;
  load();
}

let similarOfId = null;
async function showSimilar(id) {
  const seq = ++loadSeq;
  const q = `/api/similar/${id}?threshold=14&min=${+$("#simMin").value || 70}`;
  // a search that takes more than a moment (a long video) marks the file it was
  // started from, so the click visibly did something
  const busy = setTimeout(() => { if (seq === loadSeq) markSimBusy(id); }, 250);
  // a video comes back in two steps: its thumbnail's results at once, then the full
  // answer with every key frame; a picture comes back in one
  const d = await api(q + "&quick=1").catch(() => ({ error: true }));
  clearTimeout(busy);
  clearSimBusy();
  if (seq !== loadSeq) return;
  if (d.error) { updateStat(); return toast(d.message || "Find similar failed"); }
  rememberPlace(id);
  similarOfId = id;
  showSimilarResult(id, d);
  if (!d.more) return;
  const full = await api(q);
  if (seq !== loadSeq || full.error) return;      // the examiner moved on, or it failed
  const keep = { t: $("#grid").scrollTop, m: $("#main").scrollTop };
  showSimilarResult(id, full);
  $("#grid").scrollTop = keep.t; $("#main").scrollTop = keep.m;
}
function markSimBusy(id) {
  const at = document.querySelector(`#grid .tile[data-id="${id}"] .thumb, #grid .lvrow[data-id="${id}"] td`);
  if (at) at.insertAdjacentHTML("beforeend", '<div class="simbusy"><i></i>Finding similar…</div>');
  $("#statLine").textContent = `Finding files similar to #${id}…`;
}
function clearSimBusy() {
  document.querySelectorAll("#grid .simbusy").forEach(el => el.remove());
}
function showSimilarResult(id, d) {
  state.similarOf = id;
  state.files = d.files;
  renderFiles(d.files);
  renderPager();
  $("#simBanner").style.display = "flex";
  const idx = state.simIndexing;
  $("#simId").textContent = `#${id}: ${d.copies} ${d.copies === 1 ? "match" : "matches"}`
    + (d.quick ? `, ${d.quick} unconfirmed` : "")
    + (d.content_on ? `, ${d.content} similar` : "")
    + (d.engine === "hash" ? " (not indexed: see Find similar in the left pane)"
       : idx ? " (still indexing)" : "");
  if (d.more) $("#simId").textContent += " (checking key frames…)";
  $("#simCtl").style.display = d.content_on ? "inline-flex" : "none";
  updateStat();
}

function updateStat() {
  const t = !state.similarOf && state.lastTiming;
  $("#statLine").innerHTML = (state.similarOf
    ? `<b>${state.files.length}</b> similar files`
    : `<b>${state.total}</b> files · <b>${state.sel.size}</b> selected`)
    + (t ? ` <span class="muted" style="font-size:11px">· ${(t.total / 1000).toFixed(2)} s</span>` : "");
  $("#statLine").title = t
    ? `Last gallery update: ${(t.total / 1000).toFixed(2)} s for ${t.rows} rows
`
      + `server ${(t.server / 1000).toFixed(2)} s · transfer ${(t.transfer / 1000).toFixed(2)} s · `
      + `drawing ${(t.draw / 1000).toFixed(2)} s`
    : "";
}
// How long the last gallery update took, split into the server's own time (the
// database query), getting the reply to the page, and drawing it, so a slow
// click on a big case can be pinned on one of them. Drawing is measured to the
// next painted frame.
function noteTiming(seq, t0, tGot, d) {
  const server = d.server_ms || 0, net = tGot - t0;
  const set = draw => {
    if (seq !== loadSeq) return;
    state.lastTiming = { total: net + draw, server, transfer: Math.max(0, net - server),
                         draw, rows: (d.files || []).length };
    updateStat();
  };
  set(performance.now() - tGot);
  requestAnimationFrame(() => requestAnimationFrame(() => set(performance.now() - tGot)));
}

/* ---------- rendering ---------- */
function tileEl(f) {
  const el = document.createElement("div");
  el.className = "tile"
    + (state.sel.has(f.id) ? " sel" : "")
    + (state.focus === f.id ? " focus" : "");
  el.dataset.id = f.id;
  el.style.borderColor = hasCat(f.category) ? catColor(f.category) : "";
  const nExact = f.stack_count || 1;
  const nVis = f.vstack_count || 0;
  // face-match results carry similarity with no "distance" (that's a pHash-only concept)
  // index matches say how they were confirmed: aligned points, or the whole-picture fingerprint
  const dist = f.match === "query" ? `<span class="b">searched</span>`
    : f.match === "copy"
    ? `<span class="b" title="${f.exact ? "an identical file" : f.points ? f.points + " points line up with the searched picture" : "matched by its whole-picture fingerprint"}">${f.exact ? "identical" : f.points ? "match · " + f.points + " pts" : "match"}</span>`
    : f.match === "hash"
    ? `<span class="b" title="the old quick check (whole-picture hash): not confirmed, often wrong; build the indexes (Find similar, left pane) for real matching">quick match?</span>`
    : f.match === "content"
    ? `<span class="b" title="similar content: how alike the two pictures are in what they show">≈ ${f.similarity}%</span>`
    : (f.distance != null || f.similarity != null) ? `<span class="b">${f.similarity}%</span>` : "";
  const faces = f.faces ? `<span class="b face">${f.faces}\u{1F464}</span>` : "";
  const hit = hashBadges(f);
  const gps = f.gps_lat != null ? `<span class="b">\u{1F4CD}</span>` : "";
  const err = f.error && !f.thumb ? `<span class="b err">ERR</span>` : "";
  // Content Credentials, as the read pass kept them: a declaration, never a finding
  const c2paB = (f.c2pa_ai === "yes"
      ? `<span class="b ai" title="AI declared: a digital source type this file states names generative AI (in a C2PA manifest, an ingredient's manifest or XMP). A declaration, not a finding, and not verified.">AI</span>` : "")
    + (f.c2pa_credentials === "c2pa"
      ? `<span class="b cr" title="Content Credentials: the file holds a C2PA manifest store. Not verified: a signer is as stated.">CR</span>` : "");
  const flagB = f.flags && f.flags.length
    ? `<span class="b" title="${esc(f.flags.map(x => x.name).join(", "))}">⚑ ${f.flags.length}</span>`
    : "";
  // A file can have both kinds of copy, so show both badges (the tile's offset
  // shadow can only show one; visual wins).
  const stackBits = [];
  if (nVis > 1) {
    el.classList.add("vstacked");
    stackBits.push(`<span class="stackn vis" title="${nVis} visually similar files">≈ ${nVis}</span>`);
  }
  if (nExact > 1) {
    if (nVis <= 1) el.classList.add("stacked");
    stackBits.push(`<span class="stackn" title="${nExact} identical copies">⬚ ${nExact}</span>`);
  }
  const stack = stackBits.length ? `<div class="stacks">${stackBits.join("")}</div>` : "";
  const catbar = hasCat(f.category)
    ? `<div class="catbar" style="background:${catColor(f.category)}">${esc(catName(f.category))}</div>`
    : `<div class="catbar none">${esc(uncatName())}</div>`;
  const media = f.thumb
    ? `<img loading="lazy" src="/thumb/${f.thumb}" alt=""
         onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'noimg',textContent:'no preview'}))">`
    : `<div class="noimg">${esc((f.ext || "").replace(".", "").toUpperCase() || "?")}${
         f.error ? "<br><small>not decoded</small>" : ""}</div>`;
  const nm = dispName(f);
  el.title = nm;
  el.innerHTML = `
    <div class="thumb">
      ${media}
      ${f.kind === "video" ? `<div class="scrub"><i></i></div>
        <span class="vid">▶ ${fmtDur(f.duration)}</span>` : ""}
      <div class="badges">${hit}${err}${dist}${faces}${gps}${flagB}${c2paB}</div>
      ${stack}
      <span class="selcheck">✓</span>
    </div>
    <div class="fname">${esc(nm)}</div>
    ${catbar}`;
  if (f.kind === "video" && f.has_keyframes) enableScrub(el, f);
  return el;
}

function render(files) {
  const frag = document.createDocumentFragment();
  files.forEach(f => frag.appendChild(tileEl(f)));
  $("#grid").appendChild(frag);
}

function refreshTiles(ids) {
  const defs = state.view === "list" ? visibleDefs() : null;
  ids.forEach(id => {
    const t = document.querySelector(`.tile[data-id="${id}"], .lvrow[data-id="${id}"]`);
    const f = state.files.find(x => x.id === id);
    if (t && f) t.replaceWith(state.view === "list" ? lvRowEl(f, defs) : tileEl(f));
  });
  syncSel();
}
function refreshAllTiles() {
  if (state.view === "list") return renderList(state.files);
  document.querySelectorAll(".tile").forEach(t => {
    const f = state.files.find(x => x.id === +t.dataset.id);
    if (f) t.replaceWith(tileEl(f));
  });
}

/* pick grid vs. details-list rendering. The list view keeps its header/filter
   row across reloads (renderList reuses it), so it clears #grid itself only when
   the column set changes — don't wipe #grid here for the list. */
function renderFiles(files) {
  const g = $("#grid");
  g.classList.toggle("aslist", state.view === "list");
  if (state.view === "list") { renderList(files); }
  else { g.innerHTML = ""; render(files); }
}

/* =========================================================================
   Details list view — every column, sortable + filterable
   ===================================================================== */
/* an epoch (UTC) rendered in the chosen display timezone, with DST — never
   applied to Captured/EXIF, which is camera-local wall time shown as-is */
let _tzFmt = null, _tzFmtFor = null;
// The times a filesystem stored with no zone on them, exactly as stored. FAT and
// exFAT keep a wall-clock reading and no zone at all, so no instant can be built
// from one and the FS written / created / accessed columns stay empty for those
// volumes. Shown as plain text on purpose: a date here would be given a zone by
// whatever renders it, and that zone would be invented. exFAT's per-time UTC
// offset is shown as stored rather than applied, for the same reason.
function fmtRecorded(f) {
  if (!f || !f.recorded_times) return "";
  let got;
  try { got = JSON.parse(f.recorded_times); } catch (e) { return ""; }
  if (!got || typeof got !== "object" || Array.isArray(got)) return "";
  return Object.entries(got).filter(([, v]) => v).map(([k, v]) => `${k} ${v}`).join("; ");
}

function fmtEpoch(e) {
  if (!e) return "";
  const d = new Date(e * 1000);
  if (isNaN(d)) return "";
  const tz = state.tz && state.tz !== "UTC" ? state.tz : "UTC";
  try {
    if (_tzFmtFor !== tz) {
      _tzFmt = new Intl.DateTimeFormat("en-CA", {
        timeZone: tz, hourCycle: "h23",
        year: "numeric", month: "2-digit", day: "2-digit",
        hour: "2-digit", minute: "2-digit", second: "2-digit",
        timeZoneName: "short",
      });
      _tzFmtFor = tz;
    }
    const p = {};
    _tzFmt.formatToParts(d).forEach(x => { p[x.type] = x.value; });
    return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}:${p.second} ${p.timeZoneName || ""}`.trim();
  } catch (_) {
    return d.toISOString().slice(0, 19).replace("T", " ") + " UTC";
  }
}
const shortHash = h => !h ? "" : h.length > 12 ? h.slice(0, 12) + "…" : h;

// key:      files column (server-side sort/filter target); "" = not sortable
// label:    header text
// type:     text | num | enum | date  (drives the filter widget)
// get(f):   display string
// mono:     render in monospace
// options:  for enum filters — array or () => array of {value,label}
// The three ways a file reaches a case. The keys are the stored files.origin
// values (gleapp/db.py ORIGINS).
//
// Two wordings, because the two places this appears have very different room.
// The "How recovered" filter is a sidebar select that can explain itself. A
// list-view column defaults to 130px for an enum, and the long phrases measure
// 185px and 202px, so every row of a case of deleted recoveries would render as
// "Recovered from a ..." and have to be hovered to be read. The column is headed
// "How recovered", which supplies the context the short form drops.
const ORIGIN_LABEL = {
  walk: "Walked, still listed",
  deleted: "Recovered from a deleted record",
  carve: "Carved from unclaimed space",
};
const ORIGIN_SHORT = {
  walk: "Walked",
  deleted: "Deleted record",
  carve: "Carved",
};

const LIST_DEFS = [
  { key: "", label: "", type: "", get: () => "", thumb: true },
  { key: "id", label: "ID", type: "num", get: f => f.id },
  // filterKey: filter/sort on this virtual column server-side, so it matches the
  // fallback chain shown (a folder-ingest file has no orig_name/orig_path).
  { key: "orig_name", filterKey: "name", label: "Name", type: "text", alt: "name",
    get: f => dispName(f) },
  { key: "rel_path", label: "Stored name", type: "text", alt: "diskname",
    get: f => diskName(f) },
  // "File path" = the device path from the Project VIC JSON; for a folder
  // ingest (no VIC data) it's the source path. Not the local unpack folder.
  { key: "orig_path", filterKey: "file_path", label: "File path", type: "text",
    mark: true, get: f => f.orig_path || (f.media_id ? "" : (f.path || f.rel_path)) || "" },
  { key: "path", label: "File path (working copy)", type: "text", get: f => f.path || "" },
  { key: "rel_path", label: "Relative path", type: "text", alt: "relpath",
    get: f => f.rel_path || "" },
  { key: "orig_name", label: "Original name", type: "text", get: f => f.orig_name || "" },
  { key: "source", label: "Source", type: "enum", get: f => f.source || "",
    options: () => state.sources.map(s => ({ value: s, label: s })) },
  // How the row was recovered. Only an acquisition has more than one answer, so
  // this is off by default and turned on from the column picker.
  { key: "origin", label: "How recovered", type: "enum",
    get: f => (ORIGIN_SHORT[f.origin] || "") + (f.content_unverified ? ", unverified" : ""),
    options: () => Object.entries(ORIGIN_SHORT).map(([value, label]) => ({ value, label })) },
  { key: "kind", label: "Type", type: "enum", get: f => f.kind || "",
    options: [{ value: "image", label: "image" }, { value: "video", label: "video" },
              { value: "other", label: "other" }] },
  { key: "ext", label: "Ext", type: "text", get: f => f.ext || "" },
  { key: "mime", label: "MIME", type: "text", get: f => f.mime || "" },
  { key: "size", label: "Size", type: "num", get: f => fmtSize(f.size), sortRaw: true,
    filterBareOp: "min", filterPh: "≥ KB · >1mb · 100kb-2mb" },
  { key: "width", label: "Width", type: "num", get: f => f.width || "" },
  { key: "height", label: "Height", type: "num", get: f => f.height || "" },
  { key: "duration", label: "Duration", type: "num", get: f => fmtDur(f.duration),
    sortRaw: true, filterBareOp: "min", filterPh: "≥ sec · >0:30 · 1:00-5:00" },
  { key: "created_dt", label: "Captured (EXIF)", type: "text", get: f => f.created_dt || "",
    filterPh: "2024-06" },
  { key: "ctime", label: "FS created", type: "epoch", get: f => fmtEpoch(f.ctime) },
  { key: "mtime", label: "FS written", type: "epoch", get: f => fmtEpoch(f.mtime) },
  { key: "atime", label: "FS accessed", type: "epoch", get: f => fmtEpoch(f.atime) },
  { key: "recorded_times", label: "Recorded (as stored)", type: "text",
    get: f => fmtRecorded(f), filterPh: "2024-06" },
  { key: "ingested_at", label: "Ingested", type: "epoch", get: f => fmtEpoch(f.ingested_at) },
  { key: "md5", label: "MD5", type: "text", mono: true, get: f => f.md5 || "" },
  { key: "sha1", label: "SHA-1", type: "text", mono: true, get: f => shortHash(f.sha1) },
  { key: "sha256", label: "SHA-256", type: "text", mono: true, get: f => shortHash(f.sha256) },
  { key: "phash", label: "pHash", type: "text", mono: true, get: f => f.phash || "" },
  { key: "camera", label: "Camera", type: "text", get: f => f.camera || "" },
  { key: "gps_lat", label: "GPS lat", type: "num", get: f => f.gps_lat ?? "",
    filterContains: true, filterPh: "45.4 · >40 · set" },
  { key: "gps_lon", label: "GPS lon", type: "num", get: f => f.gps_lon ?? "",
    filterContains: true, filterPh: "-1.9 · <10 · set" },
  { key: "faces", label: "Faces", type: "num", get: f => f.faces || 0, filterPh: ">0 · 1-3 · none" },
  { key: "skin_ratio", label: "Skin ratio", type: "num",
    get: f => f.skin_ratio == null ? "" : (f.skin_ratio * 100).toFixed(0) + "%", sortRaw: true,
    filterScale: 0.01, filterBareOp: "min", filterPh: "≥ % · >30 · 10-50" },
  { key: "category", label: "Category", type: "enum", cat: true,
    get: f => catName(f.category),
    options: () => state.cats.slice().sort((a, b) => a.position - b.position)
      .map(c => ({ value: c.code, label: c.name })) },
  { key: "triage", label: "Triage", type: "text", get: f => f.triage || "" },
  { key: "notes", label: "Notes", type: "text", get: f => f.notes || "" },
  { key: "flags", label: "Flags", type: "text", get: f => (f.flags || []).map(x => x.name).join(", ") },
  { key: "hashset_hit", label: "Hash set", type: "text",
    get: f => [f.hashset_hit, headlineIsOf(f)].filter(Boolean).join(": ") },
  { key: "hashset_kind", label: "Hash kind", type: "enum", get: f => f.hashset_kind || "",
    options: [{ value: "known", label: "known" }, { value: "known-good", label: "known-good" },
              { value: "other", label: "other" }] },
  { key: "hashset_cat", label: "Hash cat", type: "num", get: f => f.hashset_cat ?? "" },
  { key: "stack_id", label: "Exact stack", type: "num", get: f => f.stack_id ?? "" },
  { key: "vstack_id", label: "Visual stack", type: "num", get: f => f.vstack_id ?? "" },
  { key: "cluster_id", label: "Cluster", type: "num", get: f => f.cluster_id ?? "" },
  { key: "media_id", label: "VIC MediaID", type: "num", get: f => f.media_id ?? "" },
  { key: "error", label: "Error", type: "text", get: f => f.error || "" },
];
const colId = d => d.alt || d.key || "thumb";
const DEFAULT_LIST_COLS = ["thumb", "name", "diskname", "orig_path", "kind", "ext", "size",
  "created_dt", "ctime", "mtime", "atime", "camera", "faces", "skin_ratio", "gps_lat", "gps_lon",
  "category", "md5", "hashset_hit", "flags", "notes", "error"];

function visibleDefs() {
  const on = state.listCols || new Set(DEFAULT_LIST_COLS);
  return LIST_DEFS.filter(d => on.has(colId(d)));
}
const LIST_PREFS_V = 6;   // bump when DEFAULT_LIST_COLS gains a column
function persistListPrefs() {
  try {
    localStorage.setItem("gleapp.list", JSON.stringify({
      v: LIST_PREFS_V,
      view: state.view,
      cols: [...(state.listCols || new Set(DEFAULT_LIST_COLS))],
      sortCol: state.sortCol, sortDir: state.sortDir,
      colFilters: state.colFilters,
      colWidths: state.colWidths,
    }));
  } catch (e) {}
}
function restoreListPrefs() {
  try {
    const s = JSON.parse(localStorage.getItem("gleapp.list") || "{}");
    if (s.view === "list") state.view = "list";
    state.listCols = new Set(s.cols && s.cols.length ? s.cols : DEFAULT_LIST_COLS);
    if (state.listCols.has("rel_path")) {          // migrate pre-"Name" prefs
      state.listCols.delete("rel_path");
      ["name", "diskname", "path"].forEach(k => state.listCols.add(k));
    }
    if ((s.v || 0) < LIST_PREFS_V) {               // one-time: refresh to new defaults
      state.listCols.delete("relpath");            // "Relative path" -> "File path"
      if ((s.v || 0) < 4) {                        // "File path" now = the VIC JSON path
        state.listCols.delete("path");
        state.listCols.add("orig_path");
      }
      if ((s.v || 0) < 6) state.listCols.delete("tags");  // "Tags" -> "Flags"
      DEFAULT_LIST_COLS.forEach(k => state.listCols.add(k));
      persistListPrefs();
    }
    if (["rel_path", "orig_name"].includes(s.sortCol)) state.sortCol = "name";
    else if (["path", "orig_path"].includes(s.sortCol)) state.sortCol = "file_path";
    else if (s.sortCol) { state.sortCol = s.sortCol; state.sortDir = s.sortDir || "asc"; }
    // v5: column-filter storage shape changed (date columns now hold {from,to})
    if (s.colFilters && (s.v || 0) >= 5) state.colFilters = s.colFilters;
    if (s.colWidths) state.colWidths = s.colWidths;
  } catch (e) { state.listCols = new Set(DEFAULT_LIST_COLS); }
  syncViewControls(state.view);
  updateClearFiltersBtn();
}

/* Controls whose relevance depends on grid vs. list. */
function syncViewControls(v) {
  const list = v === "list";
  $("#vGrid").classList.toggle("on", !list);
  $("#vList").classList.toggle("on", list);
  $("#btnCols").style.display = list ? "" : "none";
  $("#btnClearColFilters").style.display = list ? "" : "none";
  $("#sortWrap").style.display = list ? "none" : "";
  // the list view never collapses duplicates
  const fc = $("#fcollapse");
  fc.disabled = list;
  fc.closest("label").title = list
    ? "The list view always shows every row, duplicates included."
    : "one row per distinct image: exact copies + visual matches";
}

/* string -> number for a numeric column's filter box. Size understands
   b/kb/mb/gb (bare number = KB, since the column never shows raw bytes);
   a column with filterScale (e.g. Skin ratio, shown as %) is scaled. */
function numConv(def) {
  if (def.key === "size") return s => {
    const m = String(s).trim().match(/^(-?\d+(?:\.\d+)?)\s*(b|k|kb|m|mb|g|gb)?$/i);
    if (!m) return null;
    const u = (m[2] || "kb").toLowerCase().replace(/^([kmg])$/, "$1b");
    return Math.round(parseFloat(m[1]) * ({ b: 1, kb: 1024, mb: 1048576, gb: 1073741824 }[u]));
  };
  if (def.key === "duration") return s => {           // "1:30" or bare seconds
    s = String(s).trim();
    const m = s.match(/^(\d+):([0-5]?\d(?:\.\d+)?)$/);
    if (m) return parseInt(m[1], 10) * 60 + parseFloat(m[2]);
    const n = parseFloat(s);
    return isNaN(n) ? null : n;
  };
  const scale = def.filterScale || 1;
  return s => { const n = parseFloat(String(s).trim()); return isNaN(n) ? null : n * scale; };
}

/* epoch (seconds, UTC) for a wall-clock "YYYY-MM-DD" start/end of day in the
   chosen display timezone — so a date range matches what the column shows.
   FS/ingest times are stored UTC; the columns render them in state.tz. */
function zonedDayEpoch(dateStr, endOfDay) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(dateStr || "");
  if (!m) return null;
  const [Y, Mo, D] = [+m[1], +m[2], +m[3]];
  const hh = endOfDay ? 23 : 0, mm = endOfDay ? 59 : 0, ss = endOfDay ? 59 : 0;
  const tz = state.tz && state.tz !== "UTC" ? state.tz : "UTC";
  let guess = Date.UTC(Y, Mo - 1, D, hh, mm, ss);
  if (tz === "UTC") return Math.floor(guess / 1000);
  try {
    // correct the guess by the tz's offset at that instant (1 pass is exact
    // except inside a DST transition hour, which is fine for range filtering)
    const dtf = new Intl.DateTimeFormat("en-US", {
      timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit",
      day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit",
    });
    const p = {};
    dtf.formatToParts(new Date(guess)).forEach(x => { p[x.type] = x.value; });
    const asUTC = Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second);
    return Math.floor((guess - (asUTC - guess)) / 1000);
  } catch (_) {
    return Math.floor(guess / 1000);
  }
}

/* [{col,op,val}] clauses for a date column, from the two calendar inputs */
function epochClauses(key, from, to) {
  const cl = [];
  if (from) { const v = zonedDayEpoch(from, false); if (v != null) cl.push({ col: key, op: "min", val: v }); }
  if (to)   { const v = zonedDayEpoch(to, true);    if (v != null) cl.push({ col: key, op: "max", val: v }); }
  return cl;
}

/* build the [{col,op,val}] clause list for one text/num column's raw string
   (enum uses op:eq directly; epoch uses epochClauses) */
function parseColFilter(def, raw) {
  raw = (raw || "").trim();
  if (!raw) return [];
  const key = def.filterKey || def.key;
  if (def.type === "enum") return [{ col: key, op: "eq", val: raw }];
  if (/^(set|any|\*)$/i.test(raw)) return [{ col: key, op: "set" }];
  if (/^(none|empty|null)$/i.test(raw)) return [{ col: key, op: "notset" }];
  if (def.type === "num") {
    const conv = numConv(def);
    // range: "a .. b" / "a to b" / "a-b"
    let m = raw.match(/^(.+?)\s*(?:\.\.|—|–|\bto\b|-)\s*(.+)$/i);
    if (m) {
      const a = conv(m[1]), b = conv(m[2]);
      if (a != null && b != null)
        return [{ col: key, op: "min", val: Math.min(a, b) },
                { col: key, op: "max", val: Math.max(a, b) }];
    }
    // explicit comparator
    m = raw.match(/^(>=|<=|>|<|=)\s*(.+)$/);
    if (m && conv(m[2]) != null) {
      const op = { ">": "gt", ">=": "min", "<": "lt", "<=": "max", "=": "eq" }[m[1]];
      return [{ col: key, op, val: conv(m[2]) }];
    }
    // a partial number in a decimal column (GPS) -> substring match
    if (def.filterContains) return [{ col: key, op: "contains", val: raw }];
    // bare number
    const n = conv(raw);
    if (n != null) return [{ col: key, op: def.filterBareOp || "eq", val: n }];
    return [];
  }
  // text
  return [{ col: key, op: "contains", val: raw }];
}

const COL_DEFAULT_W = { thumb: 46, num: 90, epoch: 155, enum: 130, text: 200 };
const colWidth = d => state.colWidths[colId(d)]
  || (d.thumb ? COL_DEFAULT_W.thumb : COL_DEFAULT_W[d.type] || 160);

function lvFilterCell(d) {
  if (d.thumb || !d.key) return "<th></th>";
  const cid = colId(d);
  const st = state.colFilters[cid] || {};
  if (d.type === "enum") {
    const opts = (typeof d.options === "function" ? d.options() : d.options) || [];
    const cur = st.raw || "";
    return `<th><select data-cid="${cid}"><option value="">–</option>` +
      opts.map(o => `<option value="${esc(o.value)}" ${String(o.value) === String(cur) ? "selected" : ""}>${esc(o.label)}</option>`).join("") +
      `</select></th>`;
  }
  if (d.type === "epoch") {
    const r = (st.raw && typeof st.raw === "object") ? st.raw : {};
    return `<th class="lvdate">` +
      `<input type="date" data-cid="${cid}" data-part="from" value="${esc(r.from || "")}" title="from">` +
      `<input type="date" data-cid="${cid}" data-part="to" value="${esc(r.to || "")}" title="to">` +
      `</th>`;
  }
  const ph = d.filterPh || (d.type === "num" ? ">100 · 5-9 · none" : "contains…");
  const cur = (typeof st.raw === "string") ? st.raw : "";
  return `<th><input data-cid="${cid}" class="${cur ? "on" : ""}" value="${esc(cur)}" placeholder="${esc(ph)}"></th>`;
}

// keep the header/filter row alive across data reloads (rebuilding it on every
// keystroke is what made typing jump / reverse characters) — only the <tbody>
// is replaced unless the visible column set actually changes.
function renderList(files) {
  const g = $("#grid");
  const defs = visibleDefs();
  const sig = defs.map(colId).join("|");
  let tbl = g.querySelector("table.lv");

  if (!tbl || g.dataset.lvsig !== sig) {
    g.innerHTML = "";
    tbl = document.createElement("table");
    tbl.className = "lv";
    let total = 0;
    const cols = defs.map(d => {
      const w = colWidth(d); total += w;
      return `<col data-cid="${colId(d)}" style="width:${w}px">`;
    }).join("");
    tbl.style.width = total + "px";
    const head = defs.map(d => {
      const sortable = d.key && !d.thumb;
      const sk = d.filterKey || d.key;
      return `<th class="${sortable ? "sortable" : ""}" data-k="${sk}" data-cid="${colId(d)}">` +
        `<span class="lbl">${esc(d.label)}<span class="ar" data-k="${sk}"></span></span>` +
        `<span class="rz" data-cid="${colId(d)}" title="Drag to resize · double-click to reset"></span></th>`;
    }).join("");
    const filt = defs.map(lvFilterCell).join("");
    tbl.innerHTML = `<colgroup>${cols}</colgroup><thead>` +
      `<tr class="lvhead">${head}</tr><tr class="lvfilt">${filt}</tr></thead><tbody></tbody>`;
    g.appendChild(tbl);
    g.dataset.lvsig = sig;
    wireListHeader();
  }
  updateSortArrows();

  LV.files = files; LV.defs = defs; LV.start = LV.end = -1;
  renderListWindow(true);

  let cnt = g.querySelector(".lvcount");
  if (!files.length) {
    if (!cnt) { cnt = document.createElement("div"); cnt.className = "lvcount"; g.appendChild(cnt); }
    cnt.textContent = "No files match.";
  } else if (cnt) { cnt.remove(); }
}

/* The list draws only the rows near the screen, with spacer rows standing in for
   the rest, and swaps them as #main scrolls. Laying out every row of a 1,500-row
   page (22 columns, about 33,000 cells) took over a second; the rows on screen
   take a tenth of that. Every row is the same height (a 40 px thumbnail), so a
   row's position is its index times that height. Selection, focus and keyboard
   navigation all work from state.files, so a row that is not drawn loses
   nothing; a newly drawn row takes its sel / focus classes from state. */
const LV = { files: [], defs: [], start: -1, end: -1, rowH: 43, raf: 0 };
const LV_BUFFER = 30;                   // rows drawn above and below the screen
function listRowsTop() {
  const m = $("#main"), head = $("#grid").querySelector("table.lv thead");
  if (!head) return 0;
  return head.getBoundingClientRect().bottom - m.getBoundingClientRect().top + m.scrollTop;
}
function renderListWindow(force) {
  const tbl = $("#grid").querySelector("table.lv");
  if (state.view !== "list" || !tbl) return;
  const m = $("#main"), n = LV.files.length, h = LV.rowH;
  const first = Math.min(n, Math.max(0, Math.floor((m.scrollTop - listRowsTop()) / h)));
  const shown = Math.ceil(m.clientHeight / h) + 1;
  if (!force && LV.start <= Math.max(0, first - 10) && LV.end >= Math.min(n, first + shown + 10)) return;
  const start = Math.max(0, first - LV_BUFFER), end = Math.min(n, first + shown + LV_BUFFER);
  const span = LV.defs.length || 1;
  const spacer = px => px > 0
    ? `<tr class="lvspacer" aria-hidden="true" style="cursor:default"><td colspan="${span}" `
      + `style="height:${px}px;padding:0;border:0;background:none"></td></tr>` : "";
  const tb = tbl.querySelector("tbody");
  tb.innerHTML = spacer(start * h)
    + LV.files.slice(start, end).map(f => lvRowEl(f, LV.defs).outerHTML).join("")
    + spacer((n - end) * h);
  LV.start = start; LV.end = end;
  // rows are one fixed height; if the stylesheet ever changes it, measure and redraw
  const row = tb.querySelector("tr.lvrow");
  const real = row ? Math.round(row.getBoundingClientRect().height) : h;
  if (real > 0 && real !== h) { LV.rowH = real; renderListWindow(true); }
}
$("#main").addEventListener("scroll", () => {
  if (state.view !== "list" || LV.raf) return;
  LV.raf = requestAnimationFrame(() => { LV.raf = 0; renderListWindow(false); });
}, { passive: true });
window.addEventListener("resize", () => { if (state.view === "list") renderListWindow(false); });
// Bring a file's tile or row into view. A list row may not be drawn yet, so the
// list first scrolls to where it sits and draws that stretch.
function revealFile(id) {
  if (state.view === "list") {
    const i = LV.files.findIndex(f => f.id === id);
    if (i >= 0 && !$("#grid").querySelector(`.lvrow[data-id="${id}"]`)) {
      const m = $("#main");
      m.scrollTop = Math.max(0, listRowsTop() + i * LV.rowH - m.clientHeight / 2);
      renderListWindow(true);
    }
  }
  document.querySelector(`.tile[data-id="${id}"], .lvrow[data-id="${id}"]`)
    ?.scrollIntoView({ block: "nearest", inline: "nearest" });
}

function updateSortArrows() {
  $("#grid").querySelectorAll("tr.lvhead th .ar").forEach(ar => {
    const k = ar.dataset.k;
    ar.textContent = (k && state.sortCol === k)
      ? (state.sortDir === "desc" ? " ▼" : " ▲") : "";
  });
}

function lvRowEl(f, defs) {
  defs = defs || visibleDefs();
  const tr = document.createElement("tr");
  tr.className = "lvrow" + (state.sel.has(f.id) ? " sel" : "") + (state.focus === f.id ? " focus" : "");
  tr.dataset.id = f.id;
  tr.innerHTML = defs.map(d => {
    if (d.thumb) {
      return f.thumb
        ? `<td class="lvthumb"><img loading="lazy" src="/thumb/${f.thumb}" alt=""></td>`
        : `<td class="lvthumb"><div class="nt">${esc((f.ext || "?").replace(".", "").toUpperCase())}</div></td>`;
    }
    let v = d.get(f);
    v = v == null ? "" : String(v);
    let cls = d.mono ? "mono" : "";
    let style = "";
    if (d.cat) {
      cls += " catcell";
      style = ` style="border-left-color:${catColor(f.category)}"`;
    }
    return `<td class="${cls.trim()}"${style} title="${esc(v)}">${d.mark ? pathHtml(f, v) : esc(v)}</td>`;
  }).join("");
  return tr;
}

let listHeaderWired = false;
function wireListHeader() {
  const g = $("#grid");
  g.querySelectorAll("tr.lvhead th.sortable").forEach(th => {
    th.onclick = e => {
      if (e.target.classList.contains("rz")) return;   // ignore the resize handle
      const k = th.dataset.k;
      if (state.sortCol === k) state.sortDir = state.sortDir === "asc" ? "desc" : "asc";
      else { state.sortCol = k; state.sortDir = "asc"; }
      persistListPrefs();
      reload();
    };
  });

  // drag a column border to widen/narrow it; double-click resets to default
  const tbl = g.querySelector("table.lv");
  g.querySelectorAll("tr.lvhead th .rz").forEach(rz => {
    const cid = rz.dataset.cid;
    const col = g.querySelector(`col[data-cid="${cssEsc(cid)}"]`);
    rz.addEventListener("click", e => e.stopPropagation());
    rz.addEventListener("dblclick", e => {
      e.stopPropagation();
      delete state.colWidths[cid];
      const def = LIST_DEFS.find(d => colId(d) === cid);
      const old = col.getBoundingClientRect().width;
      const w = colWidth(def);
      col.style.width = w + "px";
      tbl.style.width = Math.round(tbl.getBoundingClientRect().width + (w - old)) + "px";
      persistListPrefs();
    });
    rz.addEventListener("mousedown", e => {
      e.preventDefault(); e.stopPropagation();
      const startX = e.clientX;
      const startW = col.getBoundingClientRect().width;
      const startTblW = tbl.getBoundingClientRect().width;
      rz.classList.add("drag");
      document.body.classList.add("colresize");
      const move = ev => {
        const w = Math.max(40, Math.round(startW + ev.clientX - startX));
        col.style.width = w + "px";
        // keep the fixed-layout table wide enough for the new column width
        tbl.style.width = Math.round(startTblW + (w - startW)) + "px";
      };
      const up = () => {
        document.removeEventListener("mousemove", move);
        document.removeEventListener("mouseup", up);
        rz.classList.remove("drag");
        document.body.classList.remove("colresize");
        const w = parseInt(col.style.width, 10);
        if (w) state.colWidths[cid] = w;
        persistListPrefs();
      };
      document.addEventListener("mousemove", move);
      document.addEventListener("mouseup", up);
    });
  });
  // the header row survives data reloads now, so a filter edit only swaps <tbody>
  const apply = debounce(() => {
    persistListPrefs();
    state.page = 1;
    load({ keepScroll: true });
  }, 300);
  // date-range (calendar) filters — read both from/to inputs on any edit
  g.querySelectorAll("tr.lvfilt input[type=date]").forEach(inp => {
    const cid = inp.dataset.cid;
    const def = LIST_DEFS.find(d => colId(d) === cid);
    if (!def) return;
    const update = () => {
      const parts = inp.closest("th").querySelectorAll("input[type=date]");
      const from = parts[0] ? parts[0].value : "";
      const to = parts[1] ? parts[1].value : "";
      const clauses = epochClauses(def.key, from, to);
      if (clauses.length) state.colFilters[cid] = { raw: { from, to }, clauses };
      else delete state.colFilters[cid];
      updateClearFiltersBtn();
      apply();
    };
    inp.addEventListener("change", update);
    inp.addEventListener("input", update);
  });
  // text / number / enum filters
  g.querySelectorAll("tr.lvfilt input:not([type=date]), tr.lvfilt select").forEach(inp => {
    const cid = inp.dataset.cid;
    const def = LIST_DEFS.find(d => colId(d) === cid);
    if (!def) return;
    const ev = inp.tagName === "SELECT" ? "change" : "input";
    inp.addEventListener(ev, () => {
      const raw = inp.value.trim();
      const clauses = parseColFilter(def, raw);
      if (raw && clauses.length) state.colFilters[cid] = { raw, clauses };
      else delete state.colFilters[cid];
      if (inp.tagName === "INPUT") inp.classList.toggle("on", !!raw);
      updateClearFiltersBtn();
      apply();
    });
  });
}

/* Columns ▾ menu */
function toggleColMenu() {
  const m = $("#colMenu");
  if (m.style.display === "block") { m.style.display = "none"; return; }
  const on = state.listCols || new Set(DEFAULT_LIST_COLS);
  m.innerHTML =
    `<div class="mrow"><button data-all="1">All</button>` +
    `<button data-all="0">Defaults</button>` +
    `<button data-rzw="1" title="Reset all column widths">Reset widths</button></div>` +
    LIST_DEFS.filter(d => !d.thumb).map(d => {
      const cid = colId(d);
      return `<label><input type="checkbox" data-cid="${cid}" ${on.has(cid) ? "checked" : ""}> ${esc(d.label)}</label>`;
    }).join("");
  const b = $("#btnCols").getBoundingClientRect();
  m.style.left = b.left + "px";
  m.style.top = (b.bottom + 4) + "px";
  m.style.display = "block";
  m.querySelectorAll("input[data-cid]").forEach(cb => cb.onchange = () => {
    const s = state.listCols || new Set(DEFAULT_LIST_COLS);
    cb.checked ? s.add(cb.dataset.cid) : s.delete(cb.dataset.cid);
    s.add("thumb");
    state.listCols = s;
    persistListPrefs();
    renderList(state.files);
  });
  m.querySelectorAll("button[data-all]").forEach(btn => btn.onclick = () => {
    state.listCols = new Set(btn.dataset.all === "1"
      ? LIST_DEFS.map(colId) : DEFAULT_LIST_COLS);
    persistListPrefs();
    toggleColMenu(); toggleColMenu();      // rebuild
    renderList(state.files);
  });
  m.querySelector("button[data-rzw]").onclick = () => {
    state.colWidths = {};
    persistListPrefs();
    renderList(state.files);
  };
}

// The grid's Sort dropdown and the list's clickable column headers are two ways
// to set one sort (state.sortCol / state.sortDir), so switching view never
// re-sorts. The dropdown offers the six sorts it can name; picking one sets the
// state, and any list sort is reflected back onto the dropdown (a list-only sort
// like Camera or MD5 shows as a transient "— column —" entry).
const GRID_SORT_TO_LIST = {
  path: ["file_path", "asc"], size: ["size", "desc"],
  skin: ["skin_ratio", "desc"], faces: ["faces", "desc"],
};
const LIST_SORT_TO_GRID = {
  file_path: "path", size: "size", skin_ratio: "skin", faces: "faces",
};

// Show state.sortCol/Dir on the grid's Sort dropdown.
function reflectGridSort() {
  const sel = $("#fsort");
  if (!sel) return;
  sel.querySelector("option.tmpsort")?.remove();
  const gv = LIST_SORT_TO_GRID[state.sortCol];
  if (gv) { sel.value = gv; return; }
  const def = LIST_DEFS.find(d => (d.filterKey || d.key) === state.sortCol);
  const o = document.createElement("option");
  o.className = "tmpsort";
  o.value = "__list__";
  o.textContent = (def ? def.label : state.sortCol)
    + (state.sortDir === "desc" ? " ↓" : " ↑");
  sel.appendChild(o);
  sel.value = "__list__";
}

$("#fsort").addEventListener("change", () => {
  const g = GRID_SORT_TO_LIST[$("#fsort").value];
  if (!g) return;                          // the transient "__list__" entry
  state.sortCol = g[0];
  state.sortDir = g[1];
  reflectGridSort();                       // clears the transient entry, if any
  persistListPrefs();
  reload();
});

function setView(v) {
  if (state.view === v) return;
  state.view = v;
  if (v === "grid") reflectGridSort();
  syncViewControls(v);
  $("#colMenu").style.display = "none";
  updateClearFiltersBtn();
  persistListPrefs();
  reload();
}

function updateClearFiltersBtn() {
  const n = Object.keys(state.colFilters || {}).length;
  const b = $("#btnClearColFilters");
  if (!b) return;
  b.disabled = !n;
  b.textContent = n ? `Clear column filters (${n})` : "Clear column filters";
}

function clearListFilters() {
  if (!Object.keys(state.colFilters || {}).length) return;
  state.colFilters = {};
  // wipe the filter-row widgets in place
  $("#grid").querySelectorAll("tr.lvfilt input, tr.lvfilt select").forEach(el => {
    el.value = "";
    el.classList.remove("on");
  });
  updateClearFiltersBtn();
  persistListPrefs();
  state.page = 1;
  load({ keepScroll: true });
  toast("Column filters cleared");
}

$("#vGrid").onclick = () => setView("grid");
$("#vList").onclick = () => setView("list");
$("#btnCols").onclick = toggleColMenu;
$("#btnClearColFilters").onclick = clearListFilters;
document.addEventListener("click", e => {
  if (!e.target.closest("#colMenu") && !e.target.closest("#btnCols"))
    $("#colMenu").style.display = "none";
});

/* ---------- video scrubbing ---------- */
// Hovering a video tile seeks a real <video> across the whole file (/media/<id>
// is sent with conditional=True, so Flask answers byte-range requests and a
// seek only pulls the bytes near that timestamp) rather than stepping through
// the handful of extracted key frames. Falls back to the sparse key-frame
// thumbnails if the browser can't decode this file at all (codec it doesn't
// support, or the source archive is unavailable) so scrubbing still shows
// something rather than nothing.
function enableScrub(el, f) {
  const img = el.querySelector("img");
  const bar = el.querySelector(".scrub i");
  const base = img.getAttribute("src");
  let vid = null, vidReady = false, vidFailed = false;
  let frames = null, framesLoading = false;
  function ensureVideo() {
    if (vid || vidFailed) return;
    vid = document.createElement("video");
    vid.muted = true; vid.preload = "metadata"; vid.playsInline = true;
    vid.addEventListener("loadedmetadata", () => { vidReady = isFinite(vid.duration) && vid.duration > 0; });
    vid.addEventListener("error", () => { vidFailed = true; vid.remove(); vid = null; ensureFrames(); });
    vid.src = `/media/${f.id}`;
    img.after(vid);
  }
  async function ensureFrames() {
    if (frames || framesLoading) return;
    if (state.keyframeCache.has(f.id)) { frames = state.keyframeCache.get(f.id); return; }
    framesLoading = true;
    frames = await api(`/api/file/${f.id}/keyframes`);
    state.keyframeCache.set(f.id, frames); framesLoading = false;
  }
  el.addEventListener("mouseenter", () => { ensureVideo(); ensureFrames(); });
  el.addEventListener("mousemove", e => {
    const r = el.getBoundingClientRect();
    const x = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
    bar.style.width = (x * 100) + "%";
    if (vid && vidReady) {
      if (!vid.seeking) vid.currentTime = x * vid.duration;
      img.style.visibility = "hidden";
      vid.style.display = "block";
      return;
    }
    if (frames && frames.length) {
      const i = Math.min(frames.length - 1, Math.floor(x * frames.length));
      img.src = frames[i].thumb;
    }
  });
  el.addEventListener("mouseleave", () => {
    bar.style.width = "0";
    if (vid) vid.style.display = "none";
    img.style.visibility = "";
    img.src = base;
  });
}

/* ---------- selection / focus ---------- */
function toggleSel(id, additive, range) {
  const ids = state.files.map(f => f.id);
  if (range && (state.lastClick != null || state.focus != null)) {
    // shift-click: (re)select the contiguous range from the anchor to here.
    // Replaces the selection unless ctrl is also held; the anchor stays put
    // so you can keep adjusting the range.
    const anchor = state.lastClick != null ? state.lastClick : state.focus;
    let a = ids.indexOf(anchor), b = ids.indexOf(id);
    if (a < 0) a = b;
    if (a > b) [a, b] = [b, a];
    if (!additive) state.sel.clear();
    for (let i = a; i <= b; i++) state.sel.add(ids[i]);
    setFocus(id);
    syncSel();
    return;
  }
  if (additive) {                       // ctrl/⌘-click: toggle this one
    state.sel.has(id) ? state.sel.delete(id) : state.sel.add(id);
  } else {                              // plain click: select only this one
    const only = state.sel.size === 1 && state.sel.has(id);
    state.sel.clear();
    if (!only) state.sel.add(id);
  }
  state.lastClick = id;
  setFocus(id);
  syncSel();
}
function setFocus(id) {
  state.focus = id;
  document.querySelectorAll(".tile.focus, .lvrow.focus").forEach(t => t.classList.remove("focus"));
  const t = document.querySelector(`.tile[data-id="${id}"], .lvrow[data-id="${id}"]`);
  if (t) t.classList.add("focus");
  if (state.metaOpen) showMeta(id);
}
function syncSel() {
  document.querySelectorAll(".tile, .lvrow").forEach(t =>
    t.classList.toggle("sel", state.sel.has(+t.dataset.id)));
  $("#selCount").textContent = state.sel.size;
  $("#selbar").style.display = state.sel.size ? "flex" : "none";
  updateStat();
}
const selIds = () => state.sel.size ? [...state.sel]
  : (state.focus != null ? [state.focus] : []);

/* ---------- save state ---------- */
let saveTimer = null, pendingSaves = 0;
function setSaveState(s, detail) {
  const el = $("#saveState");
  el.className = s === "saving" ? "saving" : s === "error" ? "error" : "";
  el.title = detail || "";
  if (s === "saving") el.textContent = "Saving…";
  else if (s === "error") el.textContent = "⚠ Save failed — click to retry";
  else {
    const t = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    el.textContent = "All changes saved · " + t;
  }
}
/* wrap a mutating request so the header reflects it */
async function save(url, body, method = "POST") {
  pendingSaves++;
  setSaveState("saving");
  try {
    const r = await fetch(url, {
      method,
      headers: body != null ? { "Content-Type": "application/json" } : undefined,
      body: body != null ? JSON.stringify(body) : undefined,
    });
    const j = await r.json().catch(() => ({}));
    pendingSaves--;
    if (!r.ok || j.error) { setSaveState("error", j.message || r.statusText); return j; }
    if (pendingSaves === 0) setSaveState("saved");
    return j;
  } catch (e) {
    pendingSaves--; setSaveState("error", String(e)); throw e;
  }
}
$("#saveState").onclick = () => { if ($("#saveState").className === "error") setSaveState("saved"); };

/* ---------- mutations ---------- */
async function categorize(ids, cat) {
  // a collapsed tile stands for its whole duplicate group, so the category goes
  // to every copy in it; anywhere each file has its own tile, just that file
  const withGroup = $("#fcollapse").checked && state.view !== "list"
    && !state.stack && !state.vstack && !state.container && !state.similarOf;
  const r = await save("/api/categorize", { ids, category: cat, with_group: withGroup });
  ids.forEach(id => { const f = state.files.find(x => x.id === id); if (f) f.category = cat; });
  refreshTiles(ids);
  const n = (r && r.count) || ids.length;
  const msg = `${catName(cat)} → ${n} file(s)`
    + (n > ids.length ? ` (${ids.length} tile${ids.length === 1 ? "" : "s"} with their copies)` : "");
  // move the cursor on to the next file under whatever filter is active
  // (the categorized tiles stay put until you hit Refresh) - not just when
  // working the Uncategorized backlog specifically
  let note = "";
  if (cat !== UNCAT) note = advancePast(ids, cat) || "";
  else if (state.metaOpen && ids.includes(state.focus)) showMeta(state.focus);
  toast(msg + note, note ? 3500 : undefined);
}

/* put focus on the first file after the ones just categorized */
function advancePast(justDone, cat) {
  const order = state.files.map(f => f.id);
  const done = new Set(justDone);
  let last = -1;
  order.forEach((id, i) => { if (done.has(id)) last = i; });
  const next = last + 1;
  if (next >= order.length) {
    // The page is done. The categorized files stay in view until the examiner
    // presses Refresh; nothing reloads or changes page on its own. Under a
    // Category filter (working Uncategorized) they drop out on that Refresh and
    // the next files to review move up onto this same page - moving on to
    // page + 1 here used to skip a whole page of them.
    const fcat = $("#fcat").value;
    const dropsOut = fcat !== "any" && +fcat !== cat;
    state.sel.clear(); state.focus = null; syncSel();
    return dropsOut && !state.similarOf && !state.vstack && !state.stack && !state.container
      ? " · page done, press Refresh for the next files" : " · page done";
  }
  const id = order[next];
  state.sel.clear(); state.sel.add(id); setFocus(id); syncSel();
  revealFile(id);
}
// Flag picker: a multi-select checklist against the case's own flag list
// (⚙ Flags), replacing a freeform typed tag - no vocabulary drift between
// examiners, and a file can carry any number independent of its category.
let flagDlgIds = [];
function renderFlagList() {
  const f0 = flagDlgIds.length === 1 ? state.files.find(x => x.id === flagDlgIds[0]) : null;
  const on = new Set(((f0 && f0.flags) || []).map(x => x.code));
  const rows = (state.flags || []).slice().sort((a, b) => a.position - b.position);
  $("#flagList").innerHTML = rows.length ? rows.map(fl => `
    <label class="fp-item" data-code="${fl.code}">
      <input type="checkbox"${on.has(fl.code) ? " checked" : ""}>
      <span class="dot" style="background:${esc(fl.color)}"></span>${esc(fl.name)}
    </label>`).join("") : `<div class="empty">No flags yet — add one below.</div>`;
}
function flagIds(ids) {
  if (!ids.length) return;
  flagDlgIds = ids;
  renderFlagList();
  $("#flagNewInput").value = "";
  $("#flagDlg").style.display = "block";
}
function closeFlagDlg() { $("#flagDlg").style.display = "none"; }
// keep a file's in-memory `.flags` (tile badge, list column, meta pane) in
// sync with a picker toggle - mirrors what categorize() does for `.category`
function _applyFlagLocally(ids, code, on) {
  const fl = (state.flags || []).find(x => x.code === code);
  ids.forEach(id => {
    const f = state.files.find(x => x.id === id); if (!f) return;
    f.flags = (f.flags || []).filter(x => x.code !== code);
    if (on && fl) f.flags.push(fl);
  });
  refreshTiles(ids);
}
$("#flagList").addEventListener("change", e => {
  const cb = e.target.closest("input[type=checkbox]"); if (!cb) return;
  const code = +cb.closest("[data-code]").dataset.code;
  const ids = flagDlgIds;
  save("/api/flag", cb.checked ? { ids, add: [code] } : { ids, remove: [code] }).then(() => {
    _applyFlagLocally(ids, code, cb.checked);
    if (state.metaOpen && ids.includes(state.focus)) showMeta(state.focus);
  });
});
$("#flagNewGo").onclick = async () => {
  const name = $("#flagNewInput").value.trim();
  if (!name) return;
  const fl = await save("/api/flags", { name });
  // reload from the server, as the flag editor does: it also rebuilds the left pane's
  // Flag filter, which otherwise lacked the new flag until the case was reopened
  await refreshFlags();
  $("#flagNewInput").value = "";
  renderFlagList();
  await save("/api/flag", { ids: flagDlgIds, add: [fl.code] });
  _applyFlagLocally(flagDlgIds, fl.code, true);
  const row = $(`#flagList [data-code="${fl.code}"] input`);
  if (row) row.checked = true;
  if (state.metaOpen && flagDlgIds.includes(state.focus)) showMeta(state.focus);
};
$("#flagNewInput").addEventListener("keydown", e => {
  if (e.key === "Enter") { e.preventDefault(); $("#flagNewGo").click(); }
});
$("#flagDlgDone").onclick = closeFlagDlg;
$("#flagDlg").addEventListener("click", e => { if (e.target.id === "flagDlg") closeFlagDlg(); });

/* ---------- metadata pane ---------- */
function toggleMeta(force) {
  state.metaOpen = force ?? !state.metaOpen;
  try { localStorage.setItem("gleapp.meta", state.metaOpen ? "1" : "0"); } catch (e) {}
  $("#meta").classList.toggle("hidden", !state.metaOpen);
  $("#metaRz").classList.toggle("hidden", !state.metaOpen);
  if (detailMap) setTimeout(() => detailMap.resize(), 60);   // it may have been sized while hidden
  $("#btnMeta").style.borderColor = state.metaOpen ? "var(--accent)" : "";
  if (state.metaOpen && state.focus != null) showMeta(state.focus);
}

let pendingNoteFlush = null, noteCtx = null;
window.addEventListener("pagehide", () => {
  if (!noteCtx || !noteCtx.ta || !noteCtx.ta.isConnected) return;
  try {
    navigator.sendBeacon(`/api/file/${noteCtx.id}/note`,
      new Blob([JSON.stringify({ notes: noteCtx.ta.value })],
        { type: "application/json" }));
  } catch (e) {}
});
let _filmFaceLayerCleanups = [];
async function showMeta(id) {
  if (pendingNoteFlush) { try { await pendingNoteFlush(); } catch (e) {} pendingNoteFlush = null; }
  _filmFaceLayerCleanups.forEach(fn => fn());
  _filmFaceLayerCleanups = [];
  const f = await api("/api/file/" + id);
  if (!f || f.id == null) {           // f.error here is the file's *processing*
    $("#meta").innerHTML = `<div class="empty">Could not load file #${id}.</div>`;
    return;                           // error column, not an API failure
  }
  const m = $("#meta");
  const isVid = f.kind === "video";
  const vic = vicView(f);
  // device path for a VIC file; the on-disk path for a folder ingest;
  // never the local folder a VIC export was unpacked into
  const dispPath = f.orig_path || (f.media_id ? "" : (f.path || f.rel_path)) || "";
  // an Android extraction can hold one file under several storage views; the
  // kept spelling is the file path and the others are listed here
  let alsoAt = "";
  try {
    const ap = f.alt_paths ? JSON.parse(f.alt_paths) : null;
    if (ap && ap.length) alsoAt = ap.join("   ·   ");
  } catch (e) {}
  // a file pulled out of an archive or document, and a container's own contents
  const cont = f.container;
  const foundIn = cont ? (cont.path || cont.name) : "";
  const mem = f.kind === "archive" ? f.members : null;
  const memText = mem ? `${mem.media} image(s) and video(s)`
    + (mem.containers ? `, ${mem.containers} nested archive(s) or document(s)` : "") : "";
  const contWord = c => c && c.is_document ? "document"
    : c && c.is_cache ? "app cache piece" : "archive";
  const rows = [
    ["Source", f.source], ["Type", f.kind === "archive" ? `${contWord(mem)} (container)` : f.kind],
    ["Original name", f.orig_name || ""],
    ["File path", dispPath],
    ["Found in", foundIn],
    ["Where in it", f.container ? f.container.where : ""],
    ["Copy", f.container ? f.container.copy : ""],
    ["Items extracted", mem ? memText : ""],
    ["Also under", alsoAt],
    ["App cache", f.cache_desc || ""],
    ["Property list", f.inside_desc || ""],
    ["Stored at", f.orig_path && f.path && f.path !== f.orig_path && f.path_exists ? f.path : ""],
    ["MIME", f.mime || ""],
    ["VIC MediaID", f.media_id ?? ""],
    ["VIC record MediaID", vic.mediaId],
    ["VIC record is of", vic.isOf],
    ["VIC series", vic.series],
    ["VIC tags", vic.tags],
    ["VIC flags", vic.flags],
    ["Size", fmtSize(f.size)],
    ["Dimensions", f.width ? `${f.width}×${f.height}` : ""],
    ["Duration", f.duration ? fmtDur(f.duration) : ""],
    ["Captured (EXIF, camera local)", f.created_dt || ""],
    ["FS created", fmtEpoch(f.ctime)],
    ["FS written", fmtEpoch(f.mtime)],
    ["FS accessed", fmtEpoch(f.atime)],
    ["Recorded (as stored, no zone)", fmtRecorded(f)],
    // a FAT or exFAT recovery: the volume cannot show its clusters were not reused
    ["Recovered content", f.content_unverified ? "Unverified: FAT and exFAT cannot show "
      + "that a free cluster was not reused by a later file, so these bytes can be another "
      + "file's" : ""],
    ["Camera", f.camera || ""],
    ["Faces", f.faces || 0], ["Skin ratio", f.skin_ratio ?? ""],
    ["Matched in", matchedInText(f)],
    ["Exact copies", f.stack && f.stack.length > 1 ? `${f.stack.length}` : "none"],
    ["Visually similar", f.vstack && f.vstack.length > 1 ? `${f.vstack.length} files` : "none"],
    ["Similar-group", f.cluster_id ? `#${f.cluster_id} (${f.cluster_size})` : "—"],
    ["Error", f.error || ""],
  ].filter(r => r[1] !== "" && r[1] != null);
  const hashes = [["MD5", f.md5], ["SHA1", f.sha1], ["SHA256", f.sha256], ["pHash", f.phash]]
    .filter(r => r[1]);
  // the coordinates are evidence: they stay on this machine. The map below draws
  // them on an imported offline basemap; Copy puts them on the clipboard.
  const gps = f.gps_lat != null
    ? `<tr><td>GPS</td><td>${f.gps_lat}, ${f.gps_lon}
       <button class="btn sm" id="mGpsCopy" title="Copy the coordinates">Copy</button></td></tr>` : "";

  const preview = f.thumb
    ? `<img src="/thumb/${f.thumb}" alt=""
         onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'noimg',textContent:'no preview'}))">
       <button class="btn sm full" id="mFull">View full size</button>`
    : `<div class="noimg">no preview<br><small>${esc(f.error || (f.kind === "archive"
        ? `a ${contWord(f.members)}: its images and videos are listed separately`
        : "not processed"))}</small></div>`;
  const nm = (f.orig_name || f.rel_path || f.path || "").split(/[\\/]/).pop();
  m.innerHTML = `
    <div class="preview">${preview}</div>
    ${f.gps_lat != null ? `<div id="detMapWrap" class="detmapwrap" style="display:none">
      <div id="detMap" class="detmap"></div>
      <button class="btn sm mapexp" id="mMapFull" title="Open this map full size">⤢ Full size</button>
    </div>` : ""}
    <div class="body">
      <h2>${esc(nm || "file #" + f.id)}</h2>
      <div class="path">${esc(dispPath)}</div>
      ${f.shown ? `<div class="path">${esc(f.shown)}<span class="dinfo" title="${esc(f.shown_note)}">ⓘ</span></div>` : ""}
      ${f.error ? `<div class="path" style="color:var(--danger)">⚠ ${esc(f.error)}${
        f.error_note ? `<span class="dinfo" title="${esc(f.error_note)}">ⓘ</span>` : ""}</div>` : ""}

      <div>Category:
        <span class="catnow" style="background:${catColor(f.category)}">
          ${esc(catName(f.category))}</span></div>
      <div style="margin-top:6px">${(f.flags || []).map(fl =>
        `<span class="flagchip"><span class="dot" style="background:${esc(fl.color)}"></span>${esc(fl.name)} <b data-fc="${fl.code}">×</b></span>`).join("")}
        <button class="btn sm" id="mFlag">+ flag</button></div>
      <div class="row">
        <button class="btn sm" id="mSim">Find similar</button>
        <button class="btn sm" id="mHex">Hex view</button>
      </div>
      ${cont ? `<div class="row"><button class="btn sm" id="mCont"
          title="Show every image and video that came out of ${esc(cont.name)}">Show everything from this ${contWord(cont)}</button></div>` : ""}
      ${mem && mem.media ? `<div class="row"><button class="btn sm" id="mCont"
          title="Show the images and videos that came out of this ${contWord(mem)}">Show its ${mem.media} item(s)</button></div>` : ""}

      ${f.keyframes && f.keyframes.length ? `<div class="muted" style="margin-top:8px">Key frames</div>
        <div class="film">${f.keyframes.map(k =>
          `<img src="${k.thumb}" title="${fmtDur(k.ts)}" data-ts="${k.ts}" data-kf="${k.id}">`).join("")}</div>` : ""}

      <table>
        ${rows.map(r => `<tr><td>${r[0]}</td><td style="white-space:pre-line">${
          r[0] === "File path" ? pathHtml(f, String(r[1])) : esc(r[1])}</td></tr>`).join("")}
        ${gps}
        ${hashes.map(r => `<tr><td>${r[0]}</td><td class="mono">${esc(r[1])}</td></tr>`).join("")}
      </table>
      ${vic.exif.length ? `<details style="margin-top:8px"><summary class="muted"
          title="The Exif reading the Project VIC record carries for the file it describes. It is shown as recorded and is not this file's own metadata; a location in it is not drawn on any map.">VIC Exif, as recorded (${vic.exif.length})</summary>
        <table>${vic.exif.map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(v ?? "")}</td></tr>`).join("")}</table>
      </details>` : ""}
      ${f.kind !== "archive" ? `<details id="mExif" style="margin-top:8px"><summary class="muted"
          title="Every field ExifTool reads from this file. Read the first time it is opened and kept in the case.">Metadata (ExifTool)</summary>
        <div id="mExifBody" class="muted">Loading…</div></details>` : ""}
      ${f.kind === "image" || f.kind === "video" ? `<details id="mC2pa" style="margin-top:8px"><summary class="muted"
          title="What this file declares about its own provenance: a C2PA manifest store, or an IPTC digital source type in its XMP, as the Content Credentials pass read it. Nothing is verified.">Content Credentials</summary>
        <div id="mC2paBody" class="muted">Loading…</div></details>` : ""}

      <div class="muted" style="margin-top:8px">Notes <span id="mNoteState" class="muted" style="font-size:11px"></span></div>
      <textarea id="mNotes" placeholder="autosaves as you type">${esc(f.notes || "")}</textarea>

      ${f.stack && f.stack.length > 1 ? `<div class="muted">Exact copies (${f.stack.length})</div>
        <div class="film">${f.stack.filter(s => s.thumb).map(s =>
          `<img src="/thumb/${s.thumb}" title="${esc(s.rel_path)}" data-open="${s.id}">`).join("")}</div>
        <div class="row"><button class="btn sm" id="mStack">Show all copies</button></div>` : ""}
      ${f.vstack && f.vstack.length > 1 ? `<div class="muted" style="color:var(--accent)">Visually similar (${f.vstack.length})</div>
        <div class="film">${f.vstack.filter(s => s.thumb || !s.error).map(s =>
          `<img src="/thumb/${s.thumb || ""}" title="${esc(s.orig_name || s.rel_path)}" data-open="${s.id}"
             onerror="this.style.visibility='hidden'">`).join("")}</div>
        <div class="row"><button class="btn sm" id="mVstack">Show only this group</button></div>` : ""}
    </div>`;

  renderDetailMap(f);
  wireExifTool(f.id);
  wireC2pa(f.id);
  if ($("#mGpsCopy")) $("#mGpsCopy").onclick = async () => {
    try { await navigator.clipboard.writeText(`${f.gps_lat}, ${f.gps_lon}`); toast("Coordinates copied"); }
    catch (e) { toast("Clipboard unavailable; select the text instead"); }
  };
  $("#mSim").onclick = () => showSimilar(id);
  $("#mFlag").onclick = () => flagIds([id]);
  $("#mHex").onclick = () => openHex(id);
  if ($("#mFull")) $("#mFull").onclick = () => openViewer(id);
  if ($("#mMapFull")) $("#mMapFull").onclick = () => openSingleMapView(f);
  if ($("#mVstack")) $("#mVstack").onclick = () => {
    rememberPlace(f.id);
    state.vstack = f.vstack_id; state.container = null; state.page = 1; load();
    $("#simBanner").style.display = "flex";
    $("#simId").textContent = `visual-match group (${f.vstack.length})`;
  };
  if ($("#mCont")) $("#mCont").onclick = () => {
    const cid = cont ? cont.id : f.id;
    const name = cont ? cont.name : nm;
    rememberPlace(f.id);
    state.container = cid; state.containerName = name;
    state.stack = null; state.vstack = null; state.page = 1; load();
    $("#simBanner").style.display = "flex";
    $("#simId").textContent = `everything from ${name}`;
  };
  if ($("#mStack")) $("#mStack").onclick = () => {
    rememberPlace(f.id);
    state.stack = f.stack_id; state.container = null; state.page = 1; load();
    $("#simBanner").style.display = "flex";
    $("#simId").textContent = `exact-duplicate group (${f.stack.length})`;
  };
  m.querySelectorAll("[data-fc]").forEach(b => b.onclick = () =>
    save("/api/flag", { ids: [id], remove: [+b.dataset.fc] }).then(() => {
      _applyFlagLocally([id], +b.dataset.fc, false);
      showMeta(id);
    }));

  // notes: autosave ~0.9s after typing stops, and immediately on blur
  const ta = $("#mNotes");
  noteCtx = { id, ta };
  let noteT = null, lastSent = ta.value;
  const flush = async () => {
    clearTimeout(noteT);
    if (ta.value === lastSent) return;
    lastSent = ta.value;
    $("#mNoteState").textContent = "saving…";
    await save(`/api/file/${id}/note`, { notes: ta.value });
    const f2 = state.files.find(x => x.id === id); if (f2) f2.notes = ta.value;
    $("#mNoteState").textContent = "saved";
    setTimeout(() => { if ($("#mNoteState")) $("#mNoteState").textContent = ""; }, 1500);
  };
  ta.addEventListener("input", () => {
    $("#mNoteState").textContent = "editing…";
    clearTimeout(noteT); noteT = setTimeout(flush, 900);
  });
  ta.addEventListener("blur", flush);
  pendingNoteFlush = flush;
  m.querySelectorAll(".film img[data-ts]").forEach(im =>
    im.onclick = () => openViewer(id, +im.dataset.ts));
  m.querySelectorAll(".film img[data-open]").forEach(im =>
    im.onclick = () => { setFocus(+im.dataset.open); });
  const film = m.querySelector(".film");
  if (film && film.querySelector("img[data-kf]")) loadKeyframeFaceBoxes(id, film);
  if (f.faces) loadPreviewFaceBoxes(id, m.querySelector(".preview"), isVid ? _posterKeyframeId(f) : null);
}

/* a video's preview thumbnail IS one specific key frame - pipeline.py picks
   the middle extracted frame as both (see "mid = len(frames) // 2"), and
   that frame was written to the keyframes table like any other, faces and
   all. Match it by its thumb filename to find which keyframe id it is, so
   the same box the filmstrip shows can be drawn on the bigger preview too. */
function _posterKeyframeId(f) {
  if (!f.thumb || !Array.isArray(f.keyframes)) return null;
  const kf = f.keyframes.find(k => k.thumb === "/thumb/" + f.thumb);
  return kf ? kf.id : null;
}

/* the details pane's own preview thumbnail - same idea as the full-size
   viewer's loadFaceBoxes, just a smaller image and no modal to close first.
   keyframeId is null for an image's own faces; for a video it's the poster
   frame's keyframe id from _posterKeyframeId (or null if it couldn't be
   matched, which just means no box - the same as a file with no faces). */
function loadPreviewFaceBoxes(id, container, keyframeId) {
  const img = container && container.querySelector("img");
  if (!img) return;
  api(`/api/faces/${id}`).then(raw => {
    const faces = Array.isArray(raw) ? raw.filter(fc => fc.keyframe_id === keyframeId) : [];
    if (!faces.length || !document.body.contains(img)) return;
    const cleanup = attachFaceLayer(img, faces, container, faceId => showFaceMatches(faceId));
    if (cleanup) _filmFaceLayerCleanups.push(cleanup);
  }).catch(() => {});
}

/* ---------- full-size viewer ---------- */
/* view-only brightness/shadow lift — a display filter on the on-screen image;
   it never touches the file, thumbnail, hashes or anything stored. */
const _enh = { on: false, amt: 55 };
try { Object.assign(_enh, JSON.parse(localStorage.getItem("gleapp.viewenh") || "{}")); } catch (e) {}

function _applyEnh() {
  const t = Math.max(0, Math.min(100, _enh.amt)) / 100;
  const gamma = (1 - 0.72 * t).toFixed(3);   // <1 lifts shadows/midtones
  const slope = (1 + 0.55 * t).toFixed(3);   // a little extra gain on top
  ["vEnhG_R", "vEnhG_G", "vEnhG_B"].forEach(k => $("#" + k).setAttribute("exponent", gamma));
  ["vEnhL_R", "vEnhL_G", "vEnhL_B"].forEach(k => $("#" + k).setAttribute("slope", slope));
  $("#vEnhOn").checked = _enh.on;
  $("#vEnhAmt").value = _enh.amt;
  $("#vEnhVal").textContent = _enh.amt;
  const media = $("#vWrap").querySelector("img, video");
  if (media) media.classList.toggle("enh", _enh.on);
  try { localStorage.setItem("gleapp.viewenh", JSON.stringify(_enh)); } catch (e) {}
}

/* click a detected face's box to find other files with a matching face -
   opt-in: only drawn/clickable when screening was on and SFace embedded it.
   The overlay is a separate layer positioned in JS from the <img>'s actual
   rendered box (getBoundingClientRect) rather than nested CSS percentages -
   percentage max-height doesn't resolve through an auto-sized wrapper, which
   left the image itself unconstrained (way oversized) when tried that way.
   Shared by the full-size viewer (one image) and the details pane's video
   key-frame filmstrip (several small thumbnails, one container). Returns a
   cleanup function the caller should run when the image/thumbnail goes away. */
function attachFaceLayer(img, faces, container, onClick) {
  if (!faces || !faces.length) return null;
  const layer = document.createElement("div");
  layer.className = "faceLayer";
  faces.forEach(fc => {
    const [x, y, bw, bh] = fc.bbox;
    const box = document.createElement(fc.has_embedding ? "button" : "div");
    box.className = "faceBox" + (fc.has_embedding ? " clickable" : "");
    box.style.left = (x * 100) + "%";
    box.style.top = (y * 100) + "%";
    box.style.width = (bw * 100) + "%";
    box.style.height = (bh * 100) + "%";
    if (fc.has_embedding) {
      box.title = "Find matching faces";
      box.onclick = e => { e.stopPropagation(); onClick(fc.id); };
    }
    layer.appendChild(box);
  });
  container.appendChild(layer);

  const sync = () => {
    if (!document.body.contains(img)) { cleanup(); return; }
    const cRect = container.getBoundingClientRect();
    const iRect = img.getBoundingClientRect();
    layer.style.left = (iRect.left - cRect.left) + "px";
    layer.style.top = (iRect.top - cRect.top) + "px";
    layer.style.width = iRect.width + "px";
    layer.style.height = iRect.height + "px";
  };
  // dragging the details pane wider resizes the image without resizing the
  // window, so watch the image and container themselves, not just the window
  const ro = typeof ResizeObserver === "function" ? new ResizeObserver(() => sync()) : null;
  const cleanup = () => {
    window.removeEventListener("resize", sync);
    container.removeEventListener("scroll", sync);
    if (ro) ro.disconnect();
  };
  if (img.complete && img.naturalWidth) sync();
  else img.addEventListener("load", sync, { once: true });
  window.addEventListener("resize", sync);
  container.addEventListener("scroll", sync);
  if (ro) { ro.observe(img); ro.observe(container); }
  return cleanup;
}

let _viewerFaceLayerCleanup = null;   // the viewer's active listener, if any - one at a time

function openViewer(id, ts) {
  const f = state.files.find(x => x.id === id) || {};
  const w = $("#vWrap");
  $("#vBar").classList.add("show");   // "Lighten dark areas" works on video too
  if (_viewerFaceLayerCleanup) { _viewerFaceLayerCleanup(); _viewerFaceLayerCleanup = null; }
  if (f.kind === "video") {
    w.innerHTML = `<video src="/media/${id}" controls autoplay></video>`;
    if (ts) w.querySelector("video").currentTime = ts;
  } else {
    // /view transcodes HEIC/TIFF/RAW that the browser can't render
    w.innerHTML = `<img src="/view/${id}" alt=""
      onerror="this.replaceWith(Object.assign(document.createElement('div'),
        {className:'noimg',style:'padding:40px',
         innerHTML:'This file can\\'t be displayed<br><small>GPU texture / proprietary format — try the original file</small>'}))">`;
    loadFaceBoxes(id);
  }
  $("#viewer").style.display = "block";
  _applyEnh();
}
function closeViewer() {
  $("#viewer").style.display = "none"; $("#vWrap").innerHTML = "";
  if (_viewerFaceLayerCleanup) { _viewerFaceLayerCleanup(); _viewerFaceLayerCleanup = null; }
}
async function loadFaceBoxes(id) {
  const img = $("#vWrap img");
  if (!img) return;
  // only an image's own faces (keyframe_id null) belong on the full-size photo
  const raw = await api(`/api/faces/${id}`).catch(() => []);
  const faces = Array.isArray(raw) ? raw.filter(fc => fc.keyframe_id == null) : [];
  if (!document.body.contains(img)) return;   // viewer closed/reopened meanwhile
  _viewerFaceLayerCleanup = attachFaceLayer(img, faces, $("#vWrap"),
    faceId => { closeViewer(); showFaceMatches(faceId); });
}

/* the details pane's video key-frame filmstrip: same idea, one small
   thumbnail at a time, each keyed by its own keyframe id */
function loadKeyframeFaceBoxes(fileId, film) {
  api(`/api/faces/${fileId}`).then(faces => {
    if (!Array.isArray(faces) || !document.body.contains(film)) return;
    const byKf = {};
    faces.forEach(fc => {
      if (fc.keyframe_id == null) return;
      (byKf[fc.keyframe_id] ||= []).push(fc);
    });
    film.querySelectorAll("img[data-kf]").forEach(img => {
      const kfFaces = byKf[img.dataset.kf];
      if (!kfFaces) return;
      const cleanup = attachFaceLayer(img, kfFaces, film, faceId => showFaceMatches(faceId));
      if (cleanup) _filmFaceLayerCleanups.push(cleanup);
    });
  }).catch(() => {});
}
async function showFaceMatches(faceId) {
  const seq = ++loadSeq;
  const d = await api(`/api/face-match/${faceId}`);
  if (seq !== loadSeq) return;
  rememberPlace();
  state.similarOf = faceId;   // reuses the same "special result set" plumbing as find-similar
  state.files = d.files;
  renderFiles(d.files);
  renderPager();
  $("#simBanner").style.display = "flex";
  $("#simId").textContent = `files with a matching face (#${faceId})`;
  updateStat();
}
$("#vClose").onclick = closeViewer;
$("#viewer").addEventListener("click", e => { if (e.target.id === "viewer") closeViewer(); });
$("#vEnhOn").onchange = () => { _enh.on = $("#vEnhOn").checked; _applyEnh(); };
$("#vEnhAmt").oninput = () => { _enh.amt = +$("#vEnhAmt").value; _enh.on = true; _applyEnh(); };

/* ---------- hex viewer ---------- */
const HEX_PAGE = 2048;
async function openHex(id, offset = 0) {
  const d = await api(`/api/file/${id}/hex?offset=${Math.max(0, offset)}&length=${HEX_PAGE}`)
    .catch(() => ({ error: true }));
  if (!d || d.error || d.id === null) return toast(d && d.message || "Can't read this file");
  d.fileId = id;
  state.hex = d;
  renderHex(d);
  $("#hexDlg").style.display = "block";
}
function renderHex(d) {
  $("#hexTitle").textContent = "Hex — " + d.name;
  const last = Math.max(0, d.size - HEX_PAGE);
  $("#hexNav").textContent =
    `${d.offset.toLocaleString()}–${Math.min(d.size, d.offset + d.bytes.length / 2).toLocaleString()}`
    + ` of ${d.size.toLocaleString()} bytes`;
  $("#hexPrev").disabled = d.offset <= 0;
  $("#hexNext").disabled = d.offset >= last;
  const b = d.bytes, rows = [];
  for (let i = 0; i < b.length; i += 32) {
    const off = (d.offset + i / 2).toString(16).padStart(8, "0");
    const pairs = (b.slice(i, i + 32).match(/../g) || []);
    const hex = pairs.map((p, j) => (j === 8 ? " " : "") + p).join(" ").padEnd(48);
    const asc = pairs.map(p => {
      const c = parseInt(p, 16); return c >= 32 && c < 127 ? String.fromCharCode(c) : ".";
    }).join("");
    rows.push(`${off}  ${hex}  |${asc}|`);
  }
  $("#hexBody").textContent = rows.join("\n") || "(empty file)";
  $("#hexBody").scrollTop = 0;
}
function hexStep(delta) {
  if (!state.hex) return;
  const last = Math.max(0, state.hex.size - HEX_PAGE);
  openHex(state.hex.fileId, Math.min(last, Math.max(0, state.hex.offset + delta * HEX_PAGE)));
}
$("#hexPrev").onclick = () => hexStep(-1);
$("#hexNext").onclick = () => hexStep(1);
$("#hexClose").onclick = () => $("#hexDlg").style.display = "none";
$("#hexDlg").addEventListener("click", e => {
  if (e.target.id === "hexDlg") $("#hexDlg").style.display = "none";
});
$("#hexJump").addEventListener("keydown", e => {
  if (e.key !== "Enter" || !state.hex) return;
  const v = $("#hexJump").value.trim().replace(/^0x/i, "");
  let o = /^[0-9]+$/.test($("#hexJump").value.trim()) ? parseInt(v, 10) : parseInt(v, 16);
  if (!isNaN(o)) openHex(state.hex.fileId, o);
});

/* ---------- context menu ---------- */
function openCtx(x, y, ids) {
  state.ctxIds = ids;
  const many = ids.length > 1 ? ` (${ids.length})` : "";
  // One row can be standing in for a whole group that "Collapse duplicates"
  // hid - either an exact-copy stack or a visual-similarity group, whichever
  // /api/files' own collapse picks a representative for: COALESCE(vstack_id,
  // stack_id, id). Mirror that here so one menu entry reaches everything the
  // grid is currently not showing for this tile, whichever kind it is.
  const f0 = ids.length === 1 ? state.files.find(x => x.id === ids[0]) : null;
  const groupField = f0 && f0.vstack_id ? "vstack" : "stack";
  const groupId = f0 ? (f0.vstack_id || f0.stack_id) : null;
  const groupN = f0 ? (f0.vstack_id ? f0.vstack_count : f0.stack_count) || 1 : 0;
  const catBtns = activeCats().map(c => {
    const k = catKey(c.code);
    return `<button data-a="c${c.code}"><span class="dot" style="background:${c.color}"></span>
      ${esc(c.name || "Category " + c.code)}${many}${k != null ? ` <span class="muted">${k}</span>` : ""}</button>`;
  }).join("");
  $("#ctx").innerHTML = `
    <button data-a="similar">\u{1F50D} Find similar images</button>
    ${groupId && groupN > 1 ? `<button data-a="group">\u{1F4CB} Show all in group (${groupN})</button>` : ""}
    <button data-a="meta">ℹ Show details</button>
    <button data-a="full">⤢ View full size</button>
    <button data-a="hex">\u{1F524} Hex view</button>
    <div class="sep"></div>
    ${catBtns}
    <button data-a="c${UNCAT}"><span class="dot" style="background:#3a3f4b"></span>Clear category${many} <span class="muted">${catKey(UNCAT) ?? ""}</span></button>
    <div class="sep"></div>
    <button data-a="flag">\u{1F3F7} Flags…${many}</button>
    <div class="sep"></div>
    <button data-a="md5">#️⃣ Export MD5s${many}</button>
    <button data-a="mediafile">Open original file</button>`;
  const c = $("#ctx");
  c.style.display = "block";
  c.style.left = Math.min(x, innerWidth - c.offsetWidth - 6) + "px";
  c.style.top = Math.min(y, innerHeight - c.offsetHeight - 6) + "px";
}
function closeCtx() { $("#ctx").style.display = "none"; }

$("#ctx").addEventListener("click", e => {
  const btn = e.target.closest("button"); if (!btn) return;
  const a = btn.dataset.a; const ids = state.ctxIds;
  closeCtx();
  if (a === "similar") return showSimilar(ids[0]);
  if (a === "group") {
    const f0 = state.files.find(x => x.id === ids[0]);
    if (!f0) return;
    if (f0.vstack_id) {
      rememberPlace(f0.id);
      state.vstack = f0.vstack_id; state.stack = null; state.container = null;
      state.page = 1; load();
      $("#simId").textContent = `visual-match group (${f0.vstack_count})`;
    } else if (f0.stack_id) {
      rememberPlace(f0.id);
      state.stack = f0.stack_id; state.vstack = null; state.container = null;
      state.page = 1; load();
      $("#simId").textContent = `exact-duplicate group (${f0.stack_count})`;
    } else {
      return;
    }
    $("#simBanner").style.display = "flex";
    return;
  }
  if (a === "meta") { toggleMeta(true); return setFocus(ids[0]); }
  if (a === "full") return openViewer(ids[0]);
  if (a === "hex") return openHex(ids[0]);
  if (a === "mediafile") return window.open("/media/" + ids[0], "_blank");
  if (a === "md5") return exportMd5(ids);
  if (a[0] === "c") return categorize(ids, +a.slice(1));
  if (a === "flag") return flagIds(ids);
});

/* ---------- category editor ---------- */
function renderCatEd() {
  const rows = state.cats.filter(c => c.code !== UNCAT).sort((a, b) => a.position - b.position);
  const custom = rows.filter(c => !c.locked);
  // the keyboard shortcut (see catKey): a preset's scheme key, the free
  // digits for the first active categories of the examiner's own; the rest
  // (including any hidden one) show no badge rather than a made-up one
  const keyBadge = code => {
    const k = catByCode(code) && catByCode(code).active ? catKey(code) : null;
    return k != null ? `<span class="vcode">⌨ <b>${k}</b></span>` : "";
  };
  $("#catRows").innerHTML = rows.map(c => c.locked ? `
    <div class="cat locked" data-code="${c.code}">
      <span class="grip" title="${esc(SCHEME_LABEL)} preset — locked">🔒</span>
      <span class="dot" style="background:${c.color}"></span>
      <span class="lockname">${esc(c.name)}</span>
      ${keyBadge(c.code)}
    </div>` : `
    <div class="cat" draggable="true" data-code="${c.code}">
      <span class="grip">☰</span>
      <input type="color" value="${esc(c.color || "#8b93a3")}" title="Category color">
      <input type="text" value="${esc(c.name)}" placeholder="Category ${c.code} (unnamed)">
      ${keyBadge(c.code)}
      <button class="btn sm" data-del="${c.code}">Delete</button>
    </div>`).join("");

  $("#catRows").querySelectorAll(".cat:not(.locked) input[type=text]").forEach(inp => {
    inp.addEventListener("change", async () => {
      const code = +inp.closest(".cat").dataset.code;
      await save("/api/categories/" + code, { name: inp.value.trim() }, "PATCH");
      await refreshCats(); renderCatEd(); refreshAllTiles();
      if (state.metaOpen && state.focus != null) showMeta(state.focus);
    });
  });
  $("#catRows").querySelectorAll(".cat:not(.locked) input[type=color]").forEach(inp => {
    inp.addEventListener("change", async () => {
      const code = +inp.closest(".cat").dataset.code;
      await save("/api/categories/" + code, { color: inp.value }, "PATCH");
      await refreshCats(); renderCatEd(); refreshAllTiles();
      if (state.metaOpen && state.focus != null) showMeta(state.focus);
    });
  });
  $("#catRows").querySelectorAll("[data-del]").forEach(b => b.onclick = async () => {
    const code = +b.dataset.del;
    const used = state.files.filter(f => f.category === code).length;
    let q = `?`;
    if (used && !await askConfirm(
      `${used} loaded file(s) use this category.\nOK = keep their label but hide the category.\nCancel = abort.`))
      return;
    await save("/api/categories/" + code + q, null, "DELETE");
    await refreshCats(); renderCatEd(); refreshAllTiles();
  });

  // drag reorder (the examiner's own categories only; presets are fixed)
  let dragCode = null;
  $("#catRows").querySelectorAll(".cat:not(.locked)").forEach(row => {
    row.addEventListener("dragstart", () => { dragCode = +row.dataset.code; row.classList.add("drag"); });
    row.addEventListener("dragend", () => row.classList.remove("drag"));
    row.addEventListener("dragover", e => e.preventDefault());
    row.addEventListener("drop", async e => {
      e.preventDefault();
      const target = +row.dataset.code;
      if (dragCode == null || dragCode === target) return;
      const order = custom.map(c => c.code).filter(c => c !== dragCode);
      order.splice(order.indexOf(target), 0, dragCode);
      await save("/api/categories/reorder", { codes: order });
      await refreshCats(); renderCatEd();
    });
  });
}
$("#btnCats").onclick = () => { renderCatEd(); $("#catEd").style.display = "block"; };
$("#catClose").onclick = () => { $("#catEd").style.display = "none"; refreshAllTiles(); };
$("#catEd").addEventListener("click", e => { if (e.target.id === "catEd") $("#catClose").click(); });
$("#catAdd").onclick = async () => {
  await save("/api/categories", { name: "" });
  await refreshCats(); renderCatEd();
};

/* ---------- flag editor ---------- */
// Same shape as the category editor above, but simpler: no locked rows, no
// keyboard-shortcut badges, and deleting one is a real delete (a flag is
// optional on every file, so there is nothing to reassign it to).
function renderFlagEd() {
  const rows = (state.flags || []).slice().sort((a, b) => a.position - b.position);
  $("#flagRows").innerHTML = rows.length ? rows.map(fl => `
    <div class="flag" draggable="true" data-code="${fl.code}">
      <span class="grip">☰</span>
      <input type="color" value="${esc(fl.color || "#888888")}" title="Flag color">
      <input type="text" value="${esc(fl.name)}" placeholder="Flag ${fl.code} (unnamed)">
      <button class="btn sm" data-del="${fl.code}">Delete</button>
    </div>`).join("") : `<div class="empty">No flags yet — add one below.</div>`;

  $("#flagRows").querySelectorAll("input[type=text]").forEach(inp => {
    inp.addEventListener("change", async () => {
      const code = +inp.closest(".flag").dataset.code;
      await save("/api/flags/" + code, { name: inp.value.trim() }, "PATCH");
      await refreshFlags(); renderFlagEd(); refreshAllTiles();
      if (state.metaOpen && state.focus != null) showMeta(state.focus);
    });
  });
  $("#flagRows").querySelectorAll("input[type=color]").forEach(inp => {
    inp.addEventListener("change", async () => {
      const code = +inp.closest(".flag").dataset.code;
      await save("/api/flags/" + code, { color: inp.value }, "PATCH");
      await refreshFlags(); renderFlagEd(); refreshAllTiles();
      if (state.metaOpen && state.focus != null) showMeta(state.focus);
    });
  });
  $("#flagRows").querySelectorAll("[data-del]").forEach(b => b.onclick = async () => {
    const code = +b.dataset.del;
    const used = state.files.filter(f => (f.flags || []).some(x => x.code === code)).length;
    if (used && !await askConfirm(`${used} loaded file(s) carry this flag.\nDelete it anyway?`)) return;
    await save("/api/flags/" + code, null, "DELETE");
    await refreshFlags(); renderFlagEd(); refreshAllTiles();
  });

  let dragCode = null;
  $("#flagRows").querySelectorAll(".flag").forEach(row => {
    row.addEventListener("dragstart", () => { dragCode = +row.dataset.code; row.classList.add("drag"); });
    row.addEventListener("dragend", () => row.classList.remove("drag"));
    row.addEventListener("dragover", e => e.preventDefault());
    row.addEventListener("drop", async e => {
      e.preventDefault();
      const target = +row.dataset.code;
      if (dragCode == null || dragCode === target) return;
      const order = rows.map(fl => fl.code).filter(c => c !== dragCode);
      order.splice(order.indexOf(target), 0, dragCode);
      await save("/api/flags/reorder", { codes: order });
      await refreshFlags(); renderFlagEd();
    });
  });
}
$("#btnFlags").onclick = () => { renderFlagEd(); $("#flagEd").style.display = "block"; };
$("#flagClose").onclick = () => { $("#flagEd").style.display = "none"; refreshAllTiles(); };
$("#flagEd").addEventListener("click", e => { if (e.target.id === "flagEd") $("#flagClose").click(); });
$("#flagAdd").onclick = async () => {
  await save("/api/flags", { name: "" });
  await refreshFlags(); renderFlagEd();
};

/* ---------- saved set (categories / flags carried between cases) ----------
   One dialog for both editors. "save" copies this case's own categories and/or
   flags into the examiner's saved set; "apply" adds the saved ones to this
   case. Each part has its own box, ticked by default only for the editor the
   dialog was opened from, so flags travel only when asked for. */
const setNames = list => list.map(x => x.code != null ? `${x.name} ${x.code}` : x.name).join(", ");
async function openSetDlg(mode, from) {
  const saved = await api("/api/savedset");
  const ownCats = state.cats.filter(c => !c.locked && c.active && (c.name || "").trim())
    .sort((a, b) => a.position - b.position);
  const ownFlags = (state.flags || []).filter(f => (f.name || "").trim())
    .sort((a, b) => a.position - b.position);
  const cats = mode === "save" ? ownCats : saved.categories;
  const fls = mode === "save" ? ownFlags : saved.flags;
  $("#setTitle").textContent = mode === "save" ? "Save as my set" : "Add my saved set";
  $("#setIntro").textContent = mode === "save"
    ? "New cases can start with these. The Project VIC categories (0–5) are in every case already and aren't saved."
    : "Names this case already has are skipped. A category keeps its number unless this case uses it already.";
  $("#setCatsLbl").textContent = `Categories (${cats.length})`;
  $("#setFlagsLbl").textContent = `Flags (${fls.length})`;
  $("#setCatsNames").textContent = cats.length ? setNames(cats) : (mode === "save" ? "This case has none of its own." : "None saved.");
  $("#setFlagsNames").textContent = fls.length ? setNames(fls.map(f => ({ name: f.name }))) : (mode === "save" ? "This case has none." : "None saved.");
  $("#setCats").checked = from === "cat" && (mode === "save" || cats.length > 0);
  $("#setFlags").checked = from === "flag" && (mode === "save" || fls.length > 0);
  $("#setCats").disabled = mode === "apply" && !cats.length;
  $("#setFlags").disabled = mode === "apply" && !fls.length;
  const warn = () => {
    const w = [];
    if (mode === "save") {
      if ($("#setCats").checked && saved.categories.length)
        w.push(cats.length ? `Replaces the ${saved.categories.length} categories you saved before.` : "Clears the categories you saved before.");
      if ($("#setFlags").checked && saved.flags.length)
        w.push(fls.length ? `Replaces the ${saved.flags.length} flags you saved before.` : "Clears the flags you saved before.");
    }
    $("#setWarn").innerHTML = w.map(x => "&#9888; " + esc(x)).join("<br>");
  };
  $("#setCats").onchange = $("#setFlags").onchange = warn; warn();
  $("#setRes").style.display = "none"; $("#setRes").innerHTML = "";
  $("#setGo").textContent = mode === "save" ? "Save" : "Add";
  $("#setGo").style.display = ""; $("#setCancel").textContent = "Cancel";
  $("#setGo").onclick = async () => {
    const body = { categories: $("#setCats").checked, flags: $("#setFlags").checked };
    if (!body.categories && !body.flags) { $("#setWarn").textContent = "Tick categories, flags or both."; return; }
    const r = await save("/api/savedset/" + mode, body);
    if (!r || r.error) return;
    if (mode === "save") {
      $("#setDlg").style.display = "none";
      toast(`Saved: ${r.categories} categories, ${r.flags} flags`);
      return;
    }
    await refreshCats(); await refreshFlags();
    if ($("#catEd").style.display === "block") renderCatEd();
    if ($("#flagEd").style.display === "block") renderFlagEd();
    refreshAllTiles();
    const line = (ok, t) => `<div>${ok ? "✓" : "–"} ${esc(t)}</div>`;
    const out = [];
    (r.categories || []).forEach(c => out.push(
      c.status === "added" ? line(true, `${c.name} added as ${c.code}`)
      : c.status === "renumbered" ? line(true, `${c.name} added as ${c.code} (${c.saved_code} is already used in this case)`)
      : c.status === "shown" ? line(true, `${c.name} was hidden in this case; shown again (${c.code})`)
      : line(false, `${c.name} already in this case (${c.code}), skipped`)));
    (r.flags || []).forEach(f => out.push(f.status === "added"
      ? line(true, `Flag ${f.name} added`) : line(false, `Flag ${f.name} already in this case, skipped`)));
    $("#setRes").innerHTML = out.join("") + `<div class="muted" style="margin-top:4px">Recorded in the case audit log.</div>`;
    $("#setRes").style.display = "block"; $("#setWarn").textContent = "";
    $("#setGo").style.display = "none"; $("#setCancel").textContent = "Done";
  };
  $("#setDlg").style.display = "block";
}
document.querySelectorAll("[data-setdlg]").forEach(b => b.onclick = () =>
  openSetDlg(b.dataset.setdlg, b.closest("#flagEd") ? "flag" : "cat"));
$("#setCancel").onclick = () => { $("#setDlg").style.display = "none"; };
$("#setDlg").addEventListener("click", e => { if (e.target.id === "setDlg") $("#setCancel").click(); });

/* ---------- grid / list events ---------- */
$("#grid").addEventListener("click", e => {
  const t = e.target.closest(".tile, .lvrow"); if (!t) return;
  toggleSel(+t.dataset.id, e.ctrlKey || e.metaKey, e.shiftKey);
});
$("#grid").addEventListener("dblclick", e => {
  const t = e.target.closest(".tile, .lvrow"); if (t) openViewer(+t.dataset.id);
});
$("#grid").addEventListener("contextmenu", e => {
  const t = e.target.closest(".tile, .lvrow"); if (!t) return;
  e.preventDefault();
  const id = +t.dataset.id;
  const ids = state.sel.has(id) && state.sel.size > 1 ? [...state.sel] : [id];
  if (ids.length === 1) { state.sel.clear(); state.sel.add(id); setFocus(id); syncSel(); }
  openCtx(e.clientX, e.clientY, ids);
});
document.addEventListener("click", e => { if (!e.target.closest("#ctx")) closeCtx(); });
document.addEventListener("scroll", closeCtx, true);

/* ---------- keyboard ---------- */
function moveFocus(delta) {
  const ids = state.files.map(f => f.id);
  let i = ids.indexOf(state.focus);
  if (i < 0) { i = 0; }
  else {
    const next = i + delta;
    if (next < 0 && state.page > 1) return gotoPage(state.page - 1);
    if (next >= ids.length && !state.similarOf
        && state.page < Math.ceil(state.total / state.pageSize))
      return gotoPage(state.page + 1);
    i = Math.min(ids.length - 1, Math.max(0, next));
  }
  const id = ids[i];
  state.sel.clear(); state.sel.add(id); setFocus(id); syncSel();
  revealFile(id);
}
document.addEventListener("keydown", e => {
  if (/input|textarea|select/i.test(e.target.tagName)) return;
  if (e.key === "Escape") {
    closeCtx(); closeViewer();
    $("#catEd").style.display = "none"; $("#reportDlg").style.display = "none";
    $("#helpDlg").style.display = "none"; $("#hexDlg").style.display = "none";
    $("#snapDlg").style.display = "none"; $("#stashDlg").style.display = "none";
    $("#stashWipeDlg").style.display = "none"; $("#hashImportDlg").style.display = "none";
    $("#refDlg").style.display = "none"; $("#vicDlg").style.display = "none";
    $("#histDlg").style.display = "none";
    $("#addEvDlg").style.display = "none"; $("#flagDlg").style.display = "none";
    $("#flagEd").style.display = "none"; $("#setDlg").style.display = "none";
    $("#mainMenu").style.display = "none"; $("#notifyMenu").style.display = "none";
    return;
  }
  if (e.key === "?" && !$("#helpDlg").style.display.includes("block")) {
    e.preventDefault(); openHelp();
  }
  if (e.key === "PageDown") { e.preventDefault(); return gotoPage(state.page + 1); }
  if (e.key === "PageUp") { e.preventDefault(); return gotoPage(state.page - 1); }
  if (e.key === "Home" && e.ctrlKey) { e.preventDefault(); return gotoPage(1); }
  if (e.key === "End" && e.ctrlKey) {
    e.preventDefault();
    return gotoPage(Math.ceil(state.total / state.pageSize));
  }
  if (state.view === "list") {
    // list is a vertical stack: ↑/↓ move between rows, ←/→ scroll the columns
    if (e.key === "ArrowDown") { e.preventDefault(); return moveFocus(1); }
    if (e.key === "ArrowUp") { e.preventDefault(); return moveFocus(-1); }
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault();
      $("#main").scrollBy({ left: e.key === "ArrowRight" ? 180 : -180, behavior: "smooth" });
      return;
    }
  } else {
    if (e.key === "ArrowRight") { e.preventDefault(); return moveFocus(1); }
    if (e.key === "ArrowLeft") { e.preventDefault(); return moveFocus(-1); }
  }
  const ids = selIds();
  if (e.key >= "0" && e.key <= "9" && e.key.length === 1) {
    const code = keyCat(e.key);
    if (code != null && ids.length) categorize(ids, code);
  } else if (e.key.toLowerCase() === "f" && ids.length) showSimilar(ids[0]);
  else if (e.key.toLowerCase() === "h" && ids.length) openHex(ids[0]);
  else if (e.key.toLowerCase() === "i") toggleMeta();
  else if (e.key.toLowerCase() === "b" && !e.ctrlKey && !e.metaKey && !e.altKey && !e.repeat)
    setBlurMedia(!document.documentElement.classList.contains("blurmedia"));
  else if (e.key.toLowerCase() === "g" && !e.ctrlKey && !e.metaKey && !e.altKey && !e.repeat)
    setGrayMedia(!document.documentElement.classList.contains("graymedia"));
  else if (e.key.toLowerCase() === "a") {
    e.preventDefault(); state.files.forEach(f => state.sel.add(f.id)); syncSel();
  }
});

/* ---------- filter wiring ---------- */
// #fsort has its own handler (it maps to state.sortCol/Dir), so it's not here
["#fq", "#fkind", "#fcat", "#fflag", "#fsrc", "#forigin", "#fc2pa", "#fc2paAi", "#finarch", "#findoc", "#fdup", "#ffaces", "#fgps",
 "#fhit", "#fhashset", "#fhidegood", "#ferr", "#fskin", "#fcollapse", "#fdfrom", "#fdto", "#fdnone"].forEach(s => {
  const el = $(s);
  el.addEventListener(s === "#fq" ? "input" : "change", debounce(reload, 250));
});
// live percentage readout while dragging - "change" above (fires on release)
// still drives the actual reload, so dragging doesn't requery on every pixel
$("#fskin").addEventListener("input", () => {
  const v = +$("#fskin").value;
  $("#fskinv").textContent = v > 0 ? `${v}% or more` : "Any";
});

/* ---------- collapsible feature sections ---------- */
const SEC_ACTIVE = {
  hash:   () => !!$("#fhashset").value || $("#fhit").checked || $("#fhidegood").checked,
  screen: () => $("#ffaces").checked || +$("#fskin").value > 0,
  dup:    () => !!$("#fdup").value,
  err:    () => $("#ferr").checked,
  date:   () => !!($("#fdfrom").value || $("#fdto").value) || $("#fdnone").checked,
  loc:    () => $("#fgps").checked,
  carve:  () => !!$("#forigin").value,
  c2pa:   () => !!($("#fc2pa").value || $("#fc2paAi").value),
  arch:   () => $("#finarch").checked || $("#findoc").checked,
};
// Each active filter drives a removable chip under "N filters" - "Clear"
// still resets everything, but one filter can now come off on its own.
// active() decides whether it's on, label() is the chip's text, clear()
// resets just that one control (the field-change handlers below re-run the
// query the same way they do for a normal edit).
const FILTER_DEFS = [
  { active: () => $("#fq").value.trim(),
    label: () => `Search: "${esc($("#fq").value.trim())}"`,
    clear: () => { $("#fq").value = ""; } },
  { active: () => $("#fcat").value !== "any",
    label: () => `Category: ${esc($("#fcat").selectedOptions[0].textContent)}`,
    clear: () => { $("#fcat").value = "any"; } },
  { active: () => $("#fflag").value !== "any",
    label: () => `Flag: ${esc($("#fflag").selectedOptions[0].textContent)}`,
    clear: () => { $("#fflag").value = "any"; } },
  { active: () => !!$("#fkind").value,
    label: () => `Type: ${esc($("#fkind").selectedOptions[0].textContent)}`,
    clear: () => { $("#fkind").value = ""; } },
  { active: () => !!$("#fsrc").value,
    label: () => `Source: ${esc($("#fsrc").selectedOptions[0].textContent)}`,
    clear: () => { $("#fsrc").value = ""; } },
  { active: () => !!$("#forigin").value,
    label: () => `How recovered: ${esc($("#forigin").selectedOptions[0].textContent)}`,
    clear: () => { $("#forigin").value = ""; } },
  { active: () => !!$("#fc2pa").value,
    label: () => `Content Credentials: ${esc($("#fc2pa").selectedOptions[0].textContent)}`,
    clear: () => { $("#fc2pa").value = ""; } },
  { active: () => !!$("#fc2paAi").value,
    label: () => `AI declared: ${esc($("#fc2paAi").selectedOptions[0].textContent)}`,
    clear: () => { $("#fc2paAi").value = ""; } },
  { active: () => !!$("#fhashset").value,
    label: () => `Known hashes: ${esc($("#fhashset").selectedOptions[0].textContent)}`,
    clear: () => { $("#fhashset").value = ""; } },
  { active: () => !!$("#fdup").value,
    label: () => `Duplicates: ${esc($("#fdup").selectedOptions[0].textContent)}`,
    clear: () => { $("#fdup").value = ""; } },
  { active: () => $("#fhit").checked,
    label: () => "Any known-hash hit",
    clear: () => { $("#fhit").checked = false; } },
  { active: () => $("#fhidegood").checked,
    label: () => "Hide known-NSRL",
    clear: () => { $("#fhidegood").checked = false; } },
  { active: () => $("#ffaces").checked,
    label: () => "Has faces",
    clear: () => { $("#ffaces").checked = false; } },
  { active: () => +$("#fskin").value > 0,
    label: () => `Skin-tone ratio: ${$("#fskin").value}% or more`,
    clear: () => { $("#fskin").value = "0"; $("#fskinv").textContent = "Any"; } },
  { active: () => $("#ferr").checked,
    label: () => "Processing error / no preview",
    clear: () => { $("#ferr").checked = false; } },
  { active: () => !!($("#fdfrom").value || $("#fdto").value) || $("#fdnone").checked,
    label: () => {
      const a = $("#fdfrom").value, b = $("#fdto").value;
      if (!a && !b) return "No dates";
      const range = a && b ? `${a} – ${b}` : a ? `from ${a}` : `until ${b}`;
      return `Any date: ${range}${$("#fdnone").checked ? ", or none" : ""}`;
    },
    clear: () => { $("#fdfrom").value = ""; $("#fdto").value = ""; $("#fdnone").checked = false; } },
  { active: () => $("#fgps").checked,
    label: () => "Has GPS",
    clear: () => { $("#fgps").checked = false; } },
  { active: () => $("#finarch").checked,
    label: () => "Pulled from an archive",
    clear: () => { $("#finarch").checked = false; } },
  { active: () => $("#findoc").checked,
    label: () => "Pulled from a document",
    clear: () => { $("#findoc").checked = false; } },
  { active: () => !!state.vstack,
    label: () => "Viewing a visual-match group",
    clear: () => { state.vstack = null; } },
  { active: () => !!state.stack,
    label: () => "Viewing an exact-duplicate group",
    clear: () => { state.stack = null; } },
  { active: () => !!state.container,
    label: () => `Everything from ${esc(state.containerName || "one archive or document")}`,
    clear: () => { state.container = null; } },
];
function countActiveFilters() {
  return FILTER_DEFS.filter(f => f.active()).length;
}
function renderFilterChips() {
  const box = $("#fchips");
  if (!box) return;
  box.innerHTML = FILTER_DEFS.map((f, i) => !f.active() ? "" : (
    `<span class="fchip"><span>${f.label()}</span>` +
    `<button type="button" data-i="${i}" title="Remove this filter">&times;</button></span>`
  )).join("");
}
$("#fchips").addEventListener("click", e => {
  const btn = e.target.closest("button[data-i]");
  if (!btn) return;
  const inGroup = !!(state.vstack || state.stack || state.container);
  FILTER_DEFS[+btn.dataset.i].clear();
  refreshSections();
  // dropping a group view returns to where the group was opened from
  if (inGroup && !state.vstack && !state.stack && !state.container && state.back) return backToPlace();
  reload();
});
function refreshSections() {
  document.querySelectorAll(".fsec").forEach(sec => {
    const fn = SEC_ACTIVE[sec.dataset.sec];
    sec.classList.toggle("active", !!(fn && fn()));
  });
  const n = countActiveFilters();
  const bar = $("#fbar");
  if (bar) {
    bar.hidden = !n;
    $("#fbarN").innerHTML = `<b>${n}</b> filter${n === 1 ? "" : "s"}`;
  }
  renderFilterChips();
}
document.querySelectorAll(".fsec").forEach(sec => {
  const key = "gleapp.fsec." + sec.dataset.sec;
  try {
    const v = localStorage.getItem(key);
    if (v === "1") sec.open = true;
    else if (v === "0") sec.open = false;
  } catch (e) {}
  sec.addEventListener("toggle", () => {
    try { localStorage.setItem(key, sec.open ? "1" : "0"); } catch (e) {}
  });
});
// "Blur media": display-only blur of images/videos (CSS in index.html keyed off
// html.blurmedia). Remembered per browser; B toggles it.
function setBlurMedia(on) {
  document.documentElement.classList.toggle("blurmedia", on);
  $("#btnBlurMedia").classList.toggle("on", on);
  $("#btnBlurMedia").setAttribute("aria-pressed", on ? "true" : "false");
  try { localStorage.setItem("gleapp.blurmedia", on ? "1" : "0"); } catch (e) {}
}
$("#btnBlurMedia").addEventListener("click", () =>
  setBlurMedia(!document.documentElement.classList.contains("blurmedia")));
try { setBlurMedia(localStorage.getItem("gleapp.blurmedia") === "1"); } catch (e) {}

// "Grayscale": display-only grayscale of the same media (CSS in index.html keyed
// off html.graymedia). Remembered per browser; G toggles it.
function setGrayMedia(on) {
  document.documentElement.classList.toggle("graymedia", on);
  $("#btnGrayMedia").classList.toggle("on", on);
  $("#btnGrayMedia").setAttribute("aria-pressed", on ? "true" : "false");
  try { localStorage.setItem("gleapp.graymedia", on ? "1" : "0"); } catch (e) {}
}
$("#btnGrayMedia").addEventListener("click", () =>
  setGrayMedia(!document.documentElement.classList.contains("graymedia")));
try { setGrayMedia(localStorage.getItem("gleapp.graymedia") === "1"); } catch (e) {}
$("#ftile").addEventListener("input", () => {
  document.documentElement.style.setProperty("--tile", $("#ftile").value + "px");
  try { localStorage.setItem("gleapp.tile", $("#ftile").value); } catch (e) {}
});

$("#fpagesize").addEventListener("change", () => {
  state.pageSize = +$("#fpagesize").value || 200;
  try { localStorage.setItem("gleapp.pagesize", state.pageSize); } catch (e) {}
  state.page = 1; load();
});
$("#simBack").onclick = backToPlace;
$("#btnMeta").onclick = () => toggleMeta();
/* ---------- help / manual ---------- */
let helpLoaded = false;
async function openHelp() {
  const dlg = $("#helpDlg");
  dlg.style.display = "block";
  if (!helpLoaded) {
    try {
      $("#helpDoc").innerHTML = await fetch("/static/help.html").then(r => r.text());
      helpLoaded = true;
    } catch (e) {
      $("#helpDoc").innerHTML = "<p>Could not load the manual.</p>";
    }
  }
  $("#helpDoc").scrollTop = 0;
}
/* "☰ Menu" groups the case-tools, reference-data and help buttons that used to
   sprawl across the whole header into one dropdown (Case / Reference / Help),
   sharing toggleHdrMenu's open/close/position plumbing with the bell. Each
   button inside keeps its own onclick, wired where the rest of that feature
   lives; this listener only closes the menu once one of them fires, and
   routes the two Help entries (which have no case of their own to act on).
   The launcher's own Help button has no case either, so it opens the manual
   directly, unaffected by any of this. */
$("#btnMenu").onclick = () => toggleHdrMenu($("#btnMenu"), $("#mainMenu"));
$("#mainMenu").addEventListener("click", e => {
  const which = e.target.dataset.help;
  if (which === "manual") openHelp();
  else if (which === "history") openHistDlg();
  if (e.target.tagName === "BUTTON") $("#mainMenu").style.display = "none";
});
$("#btnHelpLauncher").onclick = openHelp;      // same manual, from the launcher
$("#helpPdf").onclick = async () => {
  // No PDF library is bundled - this hands off to the browser/OS print dialog,
  // scoped to just the manual by the @media print rules on #helpDlg, with
  // "Save as PDF" as the destination the examiner picks.
  if (!helpLoaded) await openHelp();
  window.print();
};
$("#helpClose").onclick = () => $("#helpDlg").style.display = "none";
$("#helpDlg").addEventListener("click", e => {
  if (e.target.id === "helpDlg") $("#helpDlg").style.display = "none";
});

/* ---------- live processing bar + auto-refresh ---------- */
let liveTimer = null, liveTick = 0;
let lastReportScope = "";   // scope label for the export job currently in flight, if any
let lastReportLava = false;  // whether that job is a LAVA export
function stopLive() {
  if (liveTimer) { clearTimeout(liveTimer); liveTimer = null; }
}
function showProc(txt, pct, cls) {
  const bar = $("#procBar");
  bar.style.display = "flex";
  bar.className = cls || "";
  $("#procTxt").textContent = txt;
  $("#procFill").style.width = (pct == null ? 8 : pct) + "%";
  $("#procPct").textContent = pct == null ? "" : pct + "%";
}
$("#procDismiss").onclick = () => { $("#procBar").style.display = "none"; };

/* Poll the running job: keep the bottom bar current and, every few ticks,
   pull newly-thumbnailed files into the grid without disturbing the view. */
async function liveJob() {
  stopLive();
  let j;
  try { j = await api("/api/job"); }
  catch (e) { liveTimer = setTimeout(liveJob, 1500); return; }

  if (j.stage === "error") {
    showProc("Processing failed: " + (j.error || "unknown error"), 100, "err");
    $("#procDismiss").style.display = "";
    await load({ keepScroll: true }).catch(() => {});
    return;
  }
  if (!j.running || j.stage === "done") {
    // an export writes files rather than changing the case, so it says so
    const exported = j.stats && j.stats.report_dir;
    showProc(exported ? "Export complete" : "Processing complete", 100);
    $("#procPct").textContent = "";
    await refreshContext().catch(() => {});
    await load({ keepScroll: true }).catch(() => {});
    setTimeout(() => { $("#procBar").style.display = "none"; }, 4000);
    const notes = exported ? exportNotes(j.stats.notes) : "";
    toast(exported
      ? `Export complete → ${j.stats.report_dir} — click to open` + notes
      : "Processing complete" + (j.stats && j.stats.processed
        ? ` — ${j.stats.processed.toLocaleString()} files` : ""),
      exported ? (notes ? 15000 : 5000) : 1800,
      exported ? () => openFolder(j.stats.report_dir) : null);
    if (exported) {
      addReportNotification(j.stats.report_dir,
        `${lastReportLava ? "LAVA export" : "Export"} (${lastReportScope || "all files"})`);
      lastReportScope = "";
      lastReportLava = false;
    }
    return;
  }

  const pct = j.total ? Math.round(100 * j.done / j.total) : null;
  const label = j.stage === "ingest"
    ? (j.message || "Registering files…")
    : `${j.message || "Processing"} ${j.total ? `— ${j.done.toLocaleString()}/${j.total.toLocaleString()}` : ""}`;
  showProc(label, pct);

  liveTick++;
  // refresh the grid every ~5s (every 5th poll) so thumbnails appear as they land
  if (liveTick % 5 === 0) {
    await load({ keepScroll: true }).catch(() => {});
    if (liveTick % 15 === 0) await refreshContext().catch(() => {});
  }
  liveTimer = setTimeout(liveJob, 1000);
}

/* re-pull the bits of /api/context that change while a job runs */
async function refreshContext() {
  const c = await api("/api/context");
  if (c.needs_case) return;
  state.basemap = c.basemap || null;
  showSourceStatus(c.archive_sources);
  showFolderStatus(c.folder_sources);
  setScheme(c.scheme);
  showRegionWarning(c.region_warning);
  state.cats = c.categories || [];
  try { await refreshCats(); } catch (e) {}
  state.flags = c.flags || [];
  try { await refreshFlags(); } catch (e) {}
  updateScreenInfo(c.screening);
  refreshSimIndexInfo();
  updateArchInfo(c.archives); updateContainerCounts(c.containers);
  updateKnownHash(c.known_hash);
  updateC2paInfo(c.c2pa);
  const src = $("#fsrc"), have = new Set([...src.options].map(o => o.value));
  (c.sources || []).forEach(s => {
    if (!have.has(s)) src.insertAdjacentHTML("beforeend", `<option>${esc(s)}</option>`);
  });
  if (c.errors > 0) $("#errCount").textContent = `(${c.errors.toLocaleString()})`;
  // An online-only cloud placeholder's row carries a note, not a failure: the
  // error filter lists it, and there is nothing for a retry to do with it.
  const retry = c.retryable ?? c.errors;
  if (retry > 0) {
    $("#btnRetryErr").style.display = "";
    $("#btnRetryErr").textContent = `Retry ${retry.toLocaleString()} failed files`;
  }
}

$("#btnClearFilters").onclick = () => {
  $("#fq").value = "";
  $("#fkind").value = "";
  $("#fcat").value = "any";
  $("#fflag").value = "any";
  $("#fsrc").value = "";
  $("#forigin").value = "";
  $("#fc2pa").value = ""; $("#fc2paAi").value = "";
  $("#finarch").checked = false;
  $("#findoc").checked = false;
  $("#fdup").value = "";
  $("#fhashset").value = "";
  $("#fdfrom").value = ""; $("#fdto").value = ""; $("#fdnone").checked = false;
  ["#ffaces", "#fgps", "#fhit", "#fhidegood", "#ferr"].forEach(s => $(s).checked = false);
  $("#fcollapse").checked = true;
  $("#fskin").value = "0"; $("#fskinv").textContent = "Any";
  state.sortCol = "file_path"; state.sortDir = "asc";
  reflectGridSort();
  state.vstack = null; state.stack = null; state.container = null; state.similarOf = null;
  $("#simBanner").style.display = "none";
  // also drop the list-view per-column filters
  state.colFilters = {};
  $("#grid").querySelectorAll("tr.lvfilt input, tr.lvfilt select").forEach(el => {
    el.value = ""; el.classList.remove("on");
  });
  updateClearFiltersBtn();
  refreshSections();
  persistListPrefs();
  reload();
  toast("Filters cleared");
};
$("#btnRefresh").onclick = () => {
  const n = state.total;
  state.sel.clear();
  load().then(() => {
    const gone = n - state.total;
    toast(gone > 0 ? `Refreshed — ${gone} file(s) dropped out of view` : "View refreshed");
  });
};

$("#selbar").addEventListener("click", e => {
  const b = e.target.closest("[data-cat]");
  if (b) categorize([...state.sel], +b.dataset.cat);
});
/* ---------- Project VIC values on a file ---------- */
const VIC_FLAG_LABELS = {
  victim_identified: "Victim identified", offender_identified: "Offender identified",
  is_distributed: "Distributed", is_suspected: "Suspected", self_generated: "Self-generated",
};
function vicBool(v) {
  if (v === true || v === false) return v;
  if (typeof v === "string") {
    const t = v.trim().toLowerCase();
    if (t === "true" || t === "1") return true;
    if (t === "false" || t === "0") return false;
  }
  if (v === 1 || v === 0) return !!v;
  return null;
}
// the flags recorded true; "none set" when every flag carried was false
function vicFlagsText(fl) {
  if (!fl || typeof fl !== "object") return "";
  const present = Object.keys(VIC_FLAG_LABELS).filter(k => vicBool(fl[k]) !== null);
  if (!present.length) return "";
  const on = present.filter(k => vicBool(fl[k])).map(k => VIC_FLAG_LABELS[k]);
  return on.length ? on.join(", ") : "none set";
}
function vicTagsText(t) {
  if (t == null || t === "") return "";
  let v = t;
  if (typeof t === "string") { try { v = JSON.parse(t); } catch (e) { return t; } }
  if (Array.isArray(v)) return v.filter(x => x != null && x !== "").join("\n");
  if (v && typeof v === "object") return Object.entries(v).map(([k, x]) => `${k}: ${x}`).join("\n");
  return String(v);
}
// The file's own VIC values (a VIC case import) where it has them, else those
// of the Project VIC hash-set record it matched. Mirrors vicdetails.view.
function vicView(f) {
  let rec = {};
  try { rec = f.hashset_vic ? JSON.parse(f.hashset_vic) || {} : {}; } catch (e) { rec = {}; }
  let own = null;
  try { own = f.vic_flags ? JSON.parse(f.vic_flags) : null; } catch (e) { own = null; }
  return {
    mediaId: rec.media_id ?? "",
    isOf: f.hashset_vic ? hitIsOf(f, rec) : "",
    series: f.vic_series || rec.series || "",
    tags: vicTagsText(f.vic_tags) || vicTagsText(rec.tags),
    flags: vicFlagsText(own) || vicFlagsText(rec.flags),
    exif: Array.isArray(rec.exif) ? rec.exif : [],
  };
}

/* ---------- export / report dialog ---------- */
let rptLogo = null;   // data: URI of the chosen agency logo, or null

async function openReportDlg() {
  const s = await api("/api/stats").catch(() => ({}));
  const cats = Object.entries(s.by_category || {})
    .filter(([k]) => +k !== UNCAT).reduce((a, [, v]) => a + v, 0);
  $("#scAll").textContent = s.total ? `(${s.total.toLocaleString()})` : "";
  $("#scCat").textContent = `(${cats.toLocaleString()})`;
  $("#scUncat").textContent = s.total
    ? `(${((s.total || 0) - cats).toLocaleString()})` : "";
  $("#scFlag").textContent = `(${(s.flagged || 0).toLocaleString()})`;
  $("#scSel").textContent = `(${state.sel.size})`;
  $("#scVic").textContent = `(${(s.vic_matches || 0).toLocaleString()})`;
  $("#rVicRow").style.display = s.vic_matches ? "" : "none";
  if (!s.vic_matches) $("#rVicMatch").value = "";
  const selRadio = document.querySelector('input[name=rscope][value=selected]');
  selRadio.disabled = state.sel.size === 0;
  if (state.sel.size) selRadio.checked = true;
  $("#rfmtVic").style.display = $("#btnVic").style.display === "none" ? "none" : "block";

  const p = await api("/api/report/prefs").catch(() => ({}));
  const h = p.header || {};
  $("#rhAgency").value = h.agency || "";
  $("#rhCase").value = h.case_number || "";
  $("#rhItem").value = h.item_number || "";
  $("#rhExaminer").value = h.examiner || "";
  $("#rhNotes").value = h.notes || "";
  setRptLogo(h.logo || null);
  $("#rhFull").checked = p.full_images !== false;
  $("#rhVideo").checked = p.full_videos !== false;
  $("#rhBlur").checked = p.blur !== false;
  $("#rhGray").checked = p.gray === true;
  $("#rhMaps").checked = p.maps !== false;
  $("#rNoMedia").checked = p.no_media === true;
  // ExifTool metadata: on or off, and which categories of it (all when none saved)
  $("#rhExif").checked = p.exiftool === true;
  $("#rhC2pa").checked = p.c2pa === true;
  const exifPicked = new Set(p.exiftool_categories || (p.exiftool_category_options || []).map(o => o.key));
  $("#rhExifCats").innerHTML = (p.exiftool_category_options || []).map(o =>
    `<label style="font-size:12px" title="${esc(o.help || "")}"><input type="checkbox" class="rhExifCat" value="${esc(o.key)}"
      ${exifPicked.has(o.key) ? "checked" : ""}> ${esc(o.label)}</label>`).join("");
  const exifCatsState = () => document.querySelectorAll(".rhExifCat")
    .forEach(c => { c.disabled = !$("#rhExif").checked; });
  $("#rhExif").onchange = exifCatsState;
  exifCatsState();
  // a remembered "no images" must not sit unseen in a collapsed section
  if (p.no_media === true) $("#rMediaSec").open = true;
  $("#rhMapsRow").style.display = state.basemap ? "" : "none";
  const chosen = new Set(p.fields || ["name", "created_dt", "md5", "hash_matches", "vic_record",
    "vic_series", "vic_flags", "vic_tags", "vic_exif"]);
  $("#rptFields").innerHTML = (p.field_options || []).map(o =>
    `<label><input type="checkbox" class="rfld" value="${esc(o.key)}"${
      chosen.has(o.key) ? " checked" : ""}> ${esc(o.label)}</label>`).join("");

  const byCat = s.by_category || {};
  $("#rscopeCats").innerHTML = [{ code: UNCAT, name: uncatName() }]
    .concat(state.cats.filter(c => c.code !== UNCAT).sort((a, b) => a.position - b.position))
    .map(c => `<label><input type="checkbox" class="rscat" value="${c.code}">
      ${esc(c.name || "Category " + c.code)}
      <span class="muted">(${(byCat[c.code] || 0).toLocaleString()})</span></label>`).join("");
  const byFlagN = s.by_flag || {};
  $("#rscopeFlags").innerHTML = (state.flags || []).slice().sort((a, b) => a.position - b.position)
    .map(fl => `<label><input type="checkbox" class="rsflag" value="${fl.code}">
      ${esc(fl.name)}
      <span class="muted">(${(byFlagN[fl.code] || 0).toLocaleString()})</span></label>`).join("");
  syncRptScope();
  syncRptHtmlOpts();
  $("#reportDlg").style.display = "block";
}
function syncRptScope() {
  const on = document.querySelector('input[name=rscope][value=categories]').checked;
  $("#rscopeCats").style.display = on ? "" : "none";
  const onFlag = document.querySelector('input[name=rscope][value=specificflags]').checked;
  $("#rscopeFlags").style.display = onFlag ? "" : "none";
}
function setRptLogo(uri) {
  rptLogo = (typeof uri === "string" && uri.startsWith("data:image/")) ? uri : null;
  const prev = $("#rhLogoPrev"), clr = $("#rhLogoClear");
  prev.style.display = clr.style.display = rptLogo ? "" : "none";
  if (rptLogo) prev.src = rptLogo;
}
function syncRptHtmlOpts() {
  const on = $("#reportDlg").querySelector('.rfmt[value=html]').checked;
  $("#rptHtmlOpts").style.display = on ? "" : "none";
  // metadata only: the media choices do not apply, and LAVA (built around the
  // media) cannot be written
  const noMedia = $("#rNoMedia").checked;
  $("#rhMediaOpts").style.display = on && !noMedia ? "" : "none";
  const lava = $("#reportDlg").querySelector('.rfmt[value=lava]');
  if (noMedia) lava.checked = false;
  lava.disabled = noMedia;
}
$("#rhLogoFile").addEventListener("change", e => {
  const f = e.target.files[0];
  if (!f) return;
  if (f.size > 3_000_000) return toast("Logo too large — pick an image under 3 MB");
  const rd = new FileReader();
  rd.onload = () => setRptLogo(rd.result);
  rd.readAsDataURL(f);
});
$("#rhLogoClear").onclick = () => { $("#rhLogoFile").value = ""; setRptLogo(null); };
$("#reportDlg").addEventListener("change", e => {
  if (e.target.classList.contains("rfmt") || e.target.id === "rNoMedia") syncRptHtmlOpts();
  if (e.target.name === "rscope") syncRptScope();
});

function closeReportDlg() { $("#reportDlg").style.display = "none"; }
$("#btnReport").onclick = openReportDlg;
$("#reportCancel").onclick = closeReportDlg;
$("#reportDlg").addEventListener("click", e => {
  if (e.target.id === "reportDlg") closeReportDlg();
});
$("#reportGo").onclick = async () => {
  const scope = document.querySelector("input[name=rscope]:checked").value;
  const fmt = [...document.querySelectorAll(".rfmt:checked")].map(c => c.value);
  if (!fmt.length) return toast("Pick at least one format");
  const body = { format: fmt, scope };
  if ($("#rVicMatch").value) body.vic_match = $("#rVicMatch").value;
  if (scope === "selected") body.ids = [...state.sel];
  if (scope === "categories") {
    body.categories = [...document.querySelectorAll(".rscat:checked")].map(c => +c.value);
    if (!body.categories.length) return toast("Pick at least one category");
  }
  if (scope === "specificflags") {
    body.flags = [...document.querySelectorAll(".rsflag:checked")].map(c => +c.value);
    if (!body.flags.length) return toast("Pick at least one flag");
  }
  body.report_header = {
    agency: $("#rhAgency").value.trim(),
    case_number: $("#rhCase").value.trim(),
    item_number: $("#rhItem").value.trim(),
    examiner: $("#rhExaminer").value.trim(),
    notes: $("#rhNotes").value.trim(),
    logo: rptLogo || "",
  };
  body.fields = [...document.querySelectorAll(".rfld:checked")].map(c => c.value);
  body.full_images = $("#rhFull").checked;
  body.full_videos = $("#rhVideo").checked;
  body.blur = $("#rhBlur").checked;
  body.gray = $("#rhGray").checked;
  body.maps = $("#rhMaps").checked;
  body.exiftool = $("#rhExif").checked;
  body.c2pa = $("#rhC2pa").checked;
  body.exiftool_categories = [...document.querySelectorAll(".rhExifCat:checked")].map(c => c.value);
  if (body.exiftool && !body.exiftool_categories.length) return toast("Pick at least one ExifTool category");
  body.no_media = $("#rNoMedia").checked;
  closeReportDlg();
  const r = await api("/api/report", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body)
  });
  if (r.error) return toast(r.message || "Export failed");
  if (r.job) {
    // a LAVA project or an HTML report (every file's full-size view embedded)
    // runs as a job, and the bottom bar follows it to the end
    lastReportScope = r.scope || "";
    lastReportLava = fmt.includes("lava");
    toast(`Building the report (${r.scope}) — the bar at the bottom follows it`);
    liveTick = 0; liveJob();
    return;
  }
  const notes = exportNotes(r.notes);
  toast(`Exported (${r.scope}) → ${r.dir} — click to open` + notes,
    notes ? 15000 : 5000, () => openFolder(r.dir));
  addReportNotification(r.dir, `Export (${r.scope})`);
};

async function exportMd5(ids) {
  if (!ids.length) return toast("Select some files first");
  const r = await api("/api/export/md5", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ scope: "selected", ids })
  });
  if (r.error) return toast(r.message || "MD5 export failed");
  toast(`${r.count} MD5 hash(es) → ${r.path}`);
}

/* ---------- display timezone ---------- */
const OTHER_TZ = "__other__";
function setupTz(c) {
  state.tz = c.timezone || "UTC";
  const sel = $("#ftz");
  const opts = (c.timezone_options && c.timezone_options.length)
    ? c.timezone_options.slice()
    : [{ value: "UTC", label: "UTC" }];
  let device = "";
  try { device = Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch (e) {}
  if (device && device !== "UTC" && !opts.some(o => o.value === device))
    opts.push({ value: device, label: device + " (this device)" });
  if (state.tz !== "UTC" && !opts.some(o => o.value === state.tz))
    opts.push({ value: state.tz, label: state.tz });
  sel.innerHTML = opts.map(o =>
    `<option value="${esc(o.value)}">${esc(o.label)}</option>`).join("")
    + `<option value="${OTHER_TZ}">Other (type IANA name)…</option>`;
  sel.value = state.tz;
}
async function applyTz(tz) {
  const r = await api("/api/settings", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ timezone: tz })
  });
  if (r.error) { toast(r.message || "Unknown timezone"); $("#ftz").value = state.tz; return; }
  state.tz = r.timezone;
  _tzFmtFor = null;                       // force the Intl formatter to rebuild
  if (![...$("#ftz").options].some(o => o.value === state.tz)) {
    $("#ftz").insertAdjacentHTML("beforeend",
      `<option value="${esc(state.tz)}">${esc(state.tz)}</option>`);
  }
  $("#ftz").value = state.tz;
  toast("Times shown in " + (r.label || state.tz));
  await load({ keepScroll: true });
  if (state.metaOpen && state.focus != null) showMeta(state.focus);
}
$("#ftz").addEventListener("change", async () => {
  const v = $("#ftz").value;
  if (v === OTHER_TZ) {
    const name = await askText("IANA timezone name (e.g. Europe/Berlin, America/Bogota):", state.tz);
    $("#ftz").value = state.tz;
    if (name) applyTz(name.trim());
    return;
  }
  applyTz(v);
});

/* ---------- known-hash lists ---------- */
function updateKnownHash(kh) {
  if (!kh) return;
  $("#goodCount").textContent = kh.known_good
    ? `(${kh.known_good.toLocaleString()})` : "";
  renderCaseSets(kh.case_sets);
  renderRefStore(kh.global_sets, kh.global_entries || 0);
  const st = kh.stash;
  $("#stashInfo").textContent = st && st.total
    ? `🔒 Hash stash: ${st.total.toLocaleString()} MD5(s) — click to manage`
    : "🔒 Hash stash: empty — click to add your notable-category hashes";
  $("#fusestash").checked = kh.use_stash !== false;
  $("#fusevic").checked = kh.use_vic !== false;
}
$("#fusevic").addEventListener("change", async () => {
  const on = $("#fusevic").checked;
  const r = await api("/api/settings", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ use_vic: on })
  });
  if (r.error) { $("#fusevic").checked = !on; return toast(r.message || "Could not change this"); }
  if (on) {
    toast("Project VIC matching on — click Re-check to check files already in this case");
  } else {
    toast(r.cleared
      ? `Project VIC matching off — ${r.cleared.toLocaleString()} Project VIC hit(s) cleared`
      : "Project VIC matching off for this case");
    try { updateKnownHash((await api("/api/context")).known_hash); } catch (e) {}
    load();
  }
});
$("#fusestash").addEventListener("change", async () => {
  const on = $("#fusestash").checked;
  const r = await api("/api/settings", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ use_stash: on })
  });
  if (r.error) { $("#fusestash").checked = !on; return toast(r.message || "Could not change this"); }
  if (on) {
    toast("Hash stash matching on — click Re-check to check files already in this case");
  } else {
    toast(r.cleared
      ? `Hash stash matching off — ${r.cleared.toLocaleString()} stash hit(s) cleared`
      : "Hash stash matching off for this case");
    try { updateKnownHash((await api("/api/context")).known_hash); } catch (e) {}
    load();
  }
});

/* ---------- nested archives (.zip / .tar / .gz inside a source) ---------- */
$("#btnDocs").onclick = async () => {
  const r = await api("/api/extract-documents", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
  });
  if (r.error) return toast(r.message || "Could not start");
  $("#btnDocs").disabled = true;
  toast("Looking for documents in the sources…");
  // the counts are right as soon as the extraction itself is done; processing and
  // hash matching run on after it, and can take minutes on a large case
  let countsShown = false;
  const onTick = j => {
    if (!countsShown && j.extracted) { countsShown = true; refreshContext(); }
  };
  trackJob("#docsInfo", "#taskProg", "Extracting media from documents", (ok, j) => {
    if (ok) {
      const added = j.stats?.expanded ?? 0;
      const missing = (j.stats?.unavailable || []).length
        ? ` · not available: ${j.stats.unavailable.join(", ")}` : "";
      $("#btnDocs").disabled = false;
      $("#docsInfo").textContent = (added
        ? `${j.stats.documents} document(s) opened, ${added} picture(s) and video(s) added.`
        : "No new media in documents") + missing;
      refreshContext();
    } else $("#btnDocs").disabled = false;
  }, onTick);
};

// plain counts, as the other sections show theirs; the checkbox under each button
// filters to the files, and the Type dropdown shows the containers themselves
function updateContainerCounts(c) {
  const box = $("#docsCounts");
  if (!box || !c) return;
  const count = (n, one, many) => `${(n || 0).toLocaleString()} ${n === 1 ? one : many}`;
  box.textContent = `${count(c.documents, "document", "documents")}`
    + ` · ${count(c.document_items, "file pulled out", "files pulled out")}`;
  const ab = $("#archCounts");
  if (ab) {
    ab.textContent = `${count(c.archives, "archive", "archives")}`
      + ` · ${count(c.archive_items, "file pulled out", "files pulled out")}`;
  }
}

function updateArchInfo(a) {
  const sec = document.querySelector('.fsec[data-sec="arch"]');
  const el = $("#archInfo");
  if (!el) return;
  // shown for every open case: its documents button works on any source
  if (sec) sec.hidden = false;
  if (!a || !a.total) { el.innerHTML = `<div id="archCounts"></div>`; return; }
  const pending = a.total - a.expanded;
  const label = pending > 0 ? "Expand archives" : "Re-check archives";
  el.innerHTML = `<div id="archCounts"></div>`
    + `<button class="btn sm" id="btnExpand" title="Opens each zip, 7z, tar or gz found in the sources and adds the pictures and videos inside.">${label}</button>`
    + `<div id="expandInfo" class="fnote"></div>`;
  $("#btnExpand").onclick = async () => {
    const r = await api("/api/expand-archives", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force: pending === 0 }),
    });
    if (r.error) return toast(r.message || "Could not start");
    $("#btnExpand").disabled = true;
    toast(`Opening ${r.count} archive(s)…`);
    trackJob("#expandInfo", "#taskProg", "Opening archives", (ok, j) => {
      if (ok) {
        const added = j.stats?.expanded ?? 0;
        $("#expandInfo").textContent = added
          ? `${added} file(s) recovered — reloading…` : "Nothing new";
        if (added) setTimeout(() => location.reload(), 900);
        else $("#btnExpand").disabled = false;
      } else $("#btnExpand").disabled = false;
    });
  };
}

/* ---------- face / skin screening ---------- */
function updateScreenInfo(scr) {
  if (!scr) return;
  const info = $("#screenInfo"), btn = $("#btnScreen");
  if (scr.backend === "none") {
    info.textContent = "Face detection unavailable in this build.";
    btn.style.display = "none";
  } else if (!scr.done) {
    info.textContent = `Not screened yet — "Has faces" and skin ratio need this. (${scr.backend})`;
    btn.style.display = "";
    btn.textContent = `Run screening (${scr.screenable.toLocaleString()} files)`;
  } else {
    info.textContent = `Screened: ${scr.with_faces.toLocaleString()} with faces, `
      + `${scr.with_skin.toLocaleString()} with skin tone. (${scr.backend})`;
    btn.style.display = "";
    btn.textContent = "Re-run screening";
  }
}
// The sidebar is narrow, so a long job message is cut off with an ellipsis; hovering
// the bar shows all of it. Several jobs write the text, so the tooltip follows it.
{
  const bar = $("#taskProg");
  if (bar) {
    const sync = () => {
      const t = bar.querySelector(".jbtxt")?.textContent || "";
      const p = bar.querySelector(".jbpct")?.textContent || "";
      bar.title = p ? `${t}\n${p}` : t;
    };
    new MutationObserver(sync).observe(bar, { childList: true, characterData: true, subtree: true });
  }
}
/* Poll the shared background job and mirror its progress into a
   section-local status line (so each action reports where it lives: "Retry
   failed files" under Other, "Re-scan for duplicates" under Display,
   screening under Screening) plus the one shared bar pinned to the bottom of
   the sidebar (#taskProg) - its own label and percentage, not just a moving
   fill, and its own footer strip so it never reads as part of whatever
   filter section happens to be open above it. */
function trackJob(infoSel, barSel, label, done, onTick) {
  const info = $(infoSel);
  const bar = barSel ? $(barSel) : null;
  const barTxt = bar ? bar.querySelector(".jbtxt") : null;
  const barPct = bar ? bar.querySelector(".jbpct") : null;
  if (bar) {
    bar.classList.remove("err");
    bar.classList.add("indeterminate");   // no total yet - starts as a sliding stripe
    bar.style.display = "block";
    // no inline width: it would override the stylesheet's sliding-stripe width and
    // leave an empty track while the total is unknown
    bar.querySelector("i").style.width = "";
    if (barTxt) barTxt.textContent = label;
    if (barPct) barPct.textContent = "";
  }
  const finish = (ok, j) => {
    if (bar) bar.style.display = "none";
    if (done) done(ok, j || {});
  };
  const poll = async () => {
    let j;
    try { j = await api("/api/job"); }
    catch (e) { return setTimeout(poll, 900); }
    if (j.stage === "error") {
      info.textContent = `${label} failed: ${j.error || "unknown error"}`;
      if (bar) { bar.classList.add("err"); bar.classList.remove("indeterminate");
                 if (barTxt) barTxt.textContent = `${label} failed`; }
      return finish(false, j);
    }
    if (j.stage === "done" || !j.running) return finish(true, j);
    if (onTick) onTick(j);
    const pct = j.total ? Math.round(100 * j.done / j.total) : 0;
    info.textContent = j.total
      ? `${j.message || label} — ${j.done.toLocaleString()}/${j.total.toLocaleString()} (${pct}%)`
      : `${j.message || label}…`;
    if (bar) {
      bar.classList.toggle("indeterminate", !j.total);
      bar.querySelector("i").style.width = j.total ? pct + "%" : "";
    }
    if (barTxt) barTxt.textContent = j.message || label;
    if (barPct) barPct.textContent = j.total ? `${pct}% · ${j.done.toLocaleString()}/${j.total.toLocaleString()}` : "";
    setTimeout(poll, 900);
  };
  poll();
}
$("#simMin").addEventListener("input", () => { $("#simMinV").textContent = $("#simMin").value + "%"; });
$("#simMin").addEventListener("change", () => { if (state.similarOf && similarOfId != null) showSimilar(similarOfId); });
/* Find similar's indexes build in the background after processing (gleapp/web/
   indexer.py); this section shows how far they are and polls while they run. */
let _simPoll = null, _simBarShown = false;
state.simIndexing = null;
async function refreshSimIndexInfo() {
  let st, ct;
  try { [st, ct] = await Promise.all([api("/api/simindex/status"), api("/api/content/status")]); }
  catch (e) { return; }
  if (!st || st.error || !ct || ct.error) return;
  const bg = st.background || {};
  const todo = Math.max(0, st.indexable - st.indexed), ctodo = ct.model ? Math.max(0, ct.indexable - ct.indexed) : 0;
  const pct = (a, b) => b ? Math.floor(100 * a / b) + "%" : "100%";
  const working = bg.running && bg.stage && bg.stage !== "idle";
  // one short status line; the details live in the button's tooltip and the help
  $("#simIndexInfo").textContent = bg.error ? `Indexing stopped: ${bg.error}`
    : !(todo || ctodo) ? "Ready."
    : bg.paused ? "Indexing paused while a job runs."
    : working ? `Indexing… matches ${pct(st.indexed, st.indexable)}, content ${pct(ct.indexed, ct.indexable)}`
    : st.indexed || ct.indexed ? `Partly indexed (matches ${pct(st.indexed, st.indexable)}, content ${pct(ct.indexed, ct.indexable)}).`
    : "Not indexed yet.";
  state.simIndexing = (todo || ctodo) ? { copies: pct(st.indexed, st.indexable), content: pct(ct.indexed, ct.indexable) } : null;
  $("#btnSimIndex").style.display = !bg.running && (todo || ctodo) ? "" : "none";
  // the shared progress bar at the bottom of the pane, like every other background task;
  // left alone while a job runs (the indexer is paused then, and the job owns the bar)
  const bar = $("#taskProg");
  if (working && !bg.paused && (todo || ctodo)) {
    const copiesStage = bg.stage === "copies";
    const done = copiesStage ? st.indexed : ct.indexed, total = copiesStage ? st.indexable : ct.indexable;
    const p = total ? Math.floor(100 * done / total) : 0;
    bar.classList.remove("err", "indeterminate");
    bar.style.display = "block";
    bar.querySelector("i").style.width = p + "%";
    bar.querySelector(".jbtxt").textContent = `Find similar: indexing ${copiesStage ? "matches" : "content"}`;
    bar.querySelector(".jbpct").textContent = `${p}% · ${done.toLocaleString()}/${total.toLocaleString()}`;
    _simBarShown = true;
  } else if (_simBarShown && !bg.paused) {
    bar.style.display = "none";
    _simBarShown = false;
  } else if (bg.paused) {
    _simBarShown = false;
  }
  clearTimeout(_simPoll);
  // quickly while indexing or paused, slowly otherwise, to notice files a later job adds
  if (bg.running) _simPoll = setTimeout(refreshSimIndexInfo, (todo || ctodo || bg.paused) ? 1500 : 10000);
}
$("#btnSimIndex").onclick = async () => {
  const r = await api("/api/simindex/build", { method: "POST" });
  if (r.error) return toast(r.message || "Could not start indexing");
  toast("Indexing in the background");
  refreshSimIndexInfo();
};
$("#btnRetryErr").onclick = async () => {
  const r = await api("/api/reprocess-errors", { method: "POST" });
  if (r.error) return toast(r.message || "Could not start");
  $("#btnRetryErr").disabled = true;
  toast(`Retrying ${r.count} failed files…`);
  trackJob("#retryInfo", "#taskProg", "Retrying failed files", (ok, j) => {
    $("#btnRetryErr").disabled = false;
    if (ok) {
      const fixed = j.stats?.recovered ?? 0;
      $("#retryInfo").textContent = `Recovered ${fixed} of ${r.count} — reloading…`;
      toast(`Recovered ${fixed} of ${r.count} files`);
      location.reload();
    }
  });
};
$("#btnRehash").onclick = async () => {
  const r = await api("/api/rehash", { method: "POST" });
  if (r.error) return toast(r.message || "Could not start");
  $("#btnRehash").disabled = true;
  trackJob("#rehashInfo", "#taskProg", "Re-checking known hashes", async (ok, j) => {
    $("#btnRehash").disabled = false;
    if (!ok) return;
    const hits = j.stats?.hashset_hits ?? 0;
    $("#rehashInfo").textContent = `${hits.toLocaleString()} known-hash hit(s)`;
    toast(`Known-hash re-check done: ${hits.toLocaleString()} hit(s)`);
    try { updateKnownHash((await api("/api/context")).known_hash); } catch (e) {}
    load();
  });
};

/* ---------- import a hash set (CyberTip MD5s, CAID, CSV, VIC JSON) ---------- */
/* PhotoDNA entries sit in a set's total but can never flag a file: comparing
   them needs a licensed PhotoDNA implementation, which GLEAPP does not ship.
   Say so next to the count rather than letting the total read as coverage. */
const PDNA_WHY = "PhotoDNA values are stored but never matched: comparing PhotoDNA "
  + "needs a licensed PhotoDNA implementation, which GLEAPP does not ship.";
function pdnaBadge(n) {
  n = +n || 0;
  return n ? ` <span class="muted" title="${esc(PDNA_WHY)}">· ${n.toLocaleString()} PhotoDNA, not matched</span>` : "";
}
/* A shared-store set's total is recorded only when its import finishes, so a set
   still being imported, or one whose import stopped part-way, has none to show
   (hashstore.sets() "status"). Say which, rather than a 0 beside stored hashes. */
const REF_INCOMPLETE_WHY = "This set's import did not finish: GLEAPP was closed or the "
  + "import stopped with an error, or another GLEAPP window is still importing it. It may "
  + "hold only part of the file, and cases are still checked against what it holds. "
  + "Add the file again under the same name to replace it.";
function refSetCount(s) {
  if (s.status === "importing") return `<span class="muted">importing…</span>`;
  if (s.status === "incomplete")
    return `<span style="color:var(--warn)" title="${esc(REF_INCOMPLETE_WHY)}">incomplete — add it again</span>`;
  return `<span class="muted">${(s.count || 0).toLocaleString()}</span>`;
}

function renderCaseSets(sets) {
  sets = sets || [];
  const el = $("#caseSets");
  if (el) {
    el.innerHTML = sets.map(s =>
      `<div class="cs" data-id="${s.id}">` +
      `<span title="${esc(s.source || "")}">${s.kind === "known" ? "<b>⚑</b> " : "· "}` +
      `${esc(s.name)}${s.vic ? ' <span class="vicchip">VIC</span>' : ""}</span>` +
      `<span class="muted">${(s.count || 0).toLocaleString()} · ${(s.hits || 0).toLocaleString()} hit${s.hits === 1 ? "" : "s"}</span>` +
      pdnaBadge(s.photodna) +
      `<span class="x" title="Remove this set and clear its flags">✕</span></div>`).join("")
      || `<span class="muted">No hash set imported yet.</span>`;
    el.querySelectorAll(".cs .x").forEach(x => x.onclick = async () => {
      const row = x.closest(".cs");
      const id = +row.dataset.id;
      if (!await askConfirm("Remove this hash set and clear the flags it added?")) return;
      row.style.opacity = ".4";
      const r = await api("/api/hashset/remove", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id }),
      });
      if (r.error) { row.style.opacity = ""; return toast(r.message || "Could not remove"); }
      row.remove();
      const refresh = async () => {
        try { updateKnownHash((await api("/api/context")).known_hash); } catch (e) {}
        if ($("#fhashset").value && ![...$("#fhashset").options].some(o => o.value === $("#fhashset").value))
          $("#fhashset").value = "";
        load();
      };
      if (r.rematched) trackJob("#rehashInfo", "#taskProg", "Updating flags", refresh);
      else { toast("Hash set removed"); refresh(); }
    });
  }
  // the "Show" filter dropdown: one row per imported set, plus "any"
  const sel = $("#fhashset");
  if (sel) {
    const cur = sel.value;
    sel.innerHTML = `<option value="">— all files —</option>` +
      `<option value="*vic">Only: Project VIC hits</option>` +
      `<option value="Local Hash Stash">Only: Hash stash hits</option>` +
      `<option value="*both">Only: hit in both Project VIC and the stash</option>` +
      `<option value="*good">Only: NSRL / known-good hits</option>` +
      `<option value="*inside">Only: hits of a file inside a property list</option>` +
      (sets.length ? `<option value="*">Any imported hash set</option>` : "") +
      sets.map(s => `<option value="${esc(s.name)}">Only: ${esc(s.name)}</option>`).join("");
    sel.value = [...sel.options].some(o => o.value === cur) ? cur : "";
  }
}

async function browseHashFile() {
  const p = await pick("hashlist",
    "Path to the hash list (a CyberTip MD5 list, CSV, VIC JSON…):");
  if (!p) return;                       // user cancelled the dialog
  $("#hiPath").value = p;
  if (!$("#hiName").value.trim())
    $("#hiName").value = p.split(/[\\/]/).pop().replace(/\.[^.]+$/, "");
}
$("#btnImportHash").onclick = () => {
  $("#hiPath").value = "";
  $("#hiName").value = "";
  $("#hiPath").readOnly = !!Lr.native;   // desktop: pick only; browser: allow paste
  $("#hiPath").placeholder = Lr.native ? "click “Choose file…”" : "paste the path, or Choose file…";
  document.querySelector('input[name=hiKind][value=known]').checked = true;
  $("#hiGo").disabled = false;
  $("#hashImportDlg").style.display = "block";
  browseHashFile();                       // open the OS file dialog right away
};
$("#hiBrowse").onclick = browseHashFile;
$("#hiCancel").onclick = () => $("#hashImportDlg").style.display = "none";
$("#hashImportDlg").addEventListener("click", e => {
  if (e.target.id === "hashImportDlg") $("#hashImportDlg").style.display = "none";
});
$("#hiGo").onclick = async () => {
  const path = $("#hiPath").value.trim();
  if (!path) return toast("Choose a hash-list file first");
  const kind = document.querySelector('input[name=hiKind]:checked').value;
  const name = $("#hiName").value.trim();
  $("#hiGo").disabled = true;
  const r = await api("/api/hashset/import", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path, name, kind }),
  });
  $("#hiGo").disabled = false;
  if (r.error) return toast(r.message || "Import failed");
  $("#hashImportDlg").style.display = "none";
  const notes = [r.skipped_note, r.photodna_note].filter(Boolean).join(" ");
  toast(`Imported ${r.entries.toLocaleString()} hashes as “${r.name}” — flagging files…`
    + (notes ? ` ${notes}` : ""),
    notes ? 9000 : 0);
  // a toast goes away, so the PhotoDNA fact also sits on the set's own row
  // (pdnaBadge), in the case audit log, and in the LAVA export's Known Hash Sets;
  // the skipped count is in the case audit log
  trackJob("#rehashInfo", "#taskProg", "Flagging files", async (ok, j) => {
    if (!ok) return;
    const hits = j.stats?.hashset_hits ?? 0;
    toast(`“${r.name}”: ${hits.toLocaleString()} file(s) flagged`);
    try { updateKnownHash((await api("/api/context")).known_hash); } catch (e) {}
    // jump straight to the flagged files
    if (r.kind === "known" && [...$("#fhashset").options].some(o => o.value === r.name)) {
      $("#fhashset").value = r.name;
    }
    reload();
  });
};

/* ---------- global reference store (NSRL RDS etc.) ---------- */
function renderRefStore(sets, total) {
  sets = sets || [];
  const info = $("#refInfo");
  if (info) info.textContent = sets.length
    ? `Reference data: ${total.toLocaleString()} hashes · ${sets.length} set${sets.length === 1 ? "" : "s"} ▸`
    : "Reference data: none — add NSRL ▸";

  const list = $("#refList");
  if (!list) return;
  list.innerHTML = sets.length
    ? sets.map(s =>
        `<div class="cs" data-id="${s.id}">` +
        `<span style="flex:1" title="${esc(s.source || "")}">${esc(s.name)}${s.vic ? ' <span class="vicchip">VIC</span>' : ""}</span>` +
        refSetCount(s) +
        pdnaBadge(s.photodna) +
        `<span class="x" title="Remove from the shared store">✕</span></div>`).join("")
    : `<span class="muted">Nothing imported yet.</span>`;
  list.querySelectorAll(".cs .x").forEach(x => x.onclick = async () => {
    const row = x.closest(".cs"), id = +row.dataset.id;
    if (!await askConfirm("Remove this reference set from the shared store?\n\nEvery case stops matching against it.")) return;
    row.style.opacity = ".4";
    const r = await api("/api/hashset/global/remove", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id }),
    });
    if (r.error) { row.style.opacity = ""; return toast(r.message || "Could not remove"); }
    toast("Reference set removed");
    const after = async () => {
      try { updateKnownHash((await api("/api/context")).known_hash); } catch (e) {}
      // this dialog is also reachable pre-case, from the launcher — nothing to reload then
      if ($("#launcher").style.display !== "block") load();
    };
    if (r.rematched) trackJob("#rehashInfo", "#taskProg", "Updating flags", after);
    else after();
  });
}

function refMode() {
  return document.querySelector('input[name=refMode]:checked').value;
}
// A Project VIC hash set is JSON. It is read as it is imported, so the NSRL
// release/delta mode and the Store choice do not apply to it.
function refIsJson() { return /\.json$/i.test($("#refPath").value.trim()); }
let refWasJson = false;
function syncRefDlg() {
  const json = refIsJson();
  const delta = !json && refMode() === "delta";
  $("#refDlg .refmode").style.display = json ? "none" : "flex";
  $("#refAlgosLbl").style.display = json ? "none" : "";
  $("#refVicNote").style.display = json ? "" : "none";
  $("#refBaseRow").style.display = delta ? "" : "none";
  $("#refFileLbl").textContent = json ? "Project VIC hash set (.json)"
    : delta ? "Delta script (_delta.sql)" : "Database file";
  // Its entries carry their own categories, so matches are notable, never
  // benign; the server refuses known-good for a Project VIC set.
  if (json && !refWasJson) $("#refKind").value = "known";
  refWasJson = json;
}
async function browseRef(target) {
  const p = await pick("hashdb", "Path to the reference database / delta script:");
  if (!p) return;
  $(target).value = p;
  if (target === "#refPath" && !$("#refName").value.trim())
    $("#refName").value = p.split(/[\\/]/).pop()
      .replace(/\.(db|sqlite3?|sql|json)$/i, "").replace(/_delta$/i, "");
  syncRefDlg();
}
function openRefDlg() {
  $("#refPath").value = ""; $("#refBase").value = ""; $("#refName").value = "";
  $("#refPath").readOnly = $("#refBase").readOnly = !!Lr.native;
  document.querySelector('input[name=refMode][value=full]').checked = true;
  $("#refKind").value = "known-good";
  $("#refAlgos").value = "md5";
  $("#refGo").disabled = false;
  refWasJson = false;
  syncRefDlg();
  $("#refDlg").style.display = "block";
  // the list as it is now: a set being imported shows as such, not as its last state
  api("/api/hashsets").then(s => { if (s && s.sets) renderRefStore(s.sets, s.entries || 0); })
    .catch(() => {});
}
$("#refInfo").onclick = openRefDlg;
$("#btnRefStore").onclick = openRefDlg;
$("#btnRefMenuLauncher").onclick = () => toggleHdrMenu($("#btnRefMenuLauncher"), $("#refMenuLauncher"));
$("#refMenuLauncher").addEventListener("click", e => {
  if (e.target.tagName === "BUTTON") $("#refMenuLauncher").style.display = "none";
});
$("#btnMapsLauncher").onclick = openMapsDlg;
$("#btnStashLauncher").onclick = openStashDlg;
$("#btnRefStoreLauncher").onclick = openRefDlg;
document.querySelectorAll('input[name=refMode]').forEach(r => r.onchange = syncRefDlg);
$("#refBrowse").onclick = () => browseRef("#refPath");
$("#refBaseBrowse").onclick = () => browseRef("#refBase");
$("#refPath").addEventListener("input", syncRefDlg);
$("#refCancel").onclick = () => $("#refDlg").style.display = "none";
$("#refDlg").addEventListener("click", e => {
  if (e.target.id === "refDlg") $("#refDlg").style.display = "none";
});
$("#refGo").onclick = async () => {
  const path = $("#refPath").value.trim();
  if (!path) return toast("Choose the reference file first");
  const delta = !refIsJson() && refMode() === "delta";
  const base = $("#refBase").value.trim();
  if (delta && !base) return toast("A quarterly delta needs the previous full .db");
  const algos = $("#refAlgos").value.split(",");
  const kind = $("#refKind").value;
  const name = $("#refName").value.trim();
  $("#refGo").disabled = true;
  const r = await api("/api/hashset/global/import", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path, base: delta ? base : "", name, kind, algos }),
  });
  $("#refGo").disabled = false;
  if (r.error) return toast(r.message || "Import failed");
  $("#refDlg").style.display = "none";
  toast(`Importing ${r.name} — this runs in the background`);
  watchLauncherJob();                  // opened from the launcher: its bar follows it
  trackJob("#rehashInfo", "#taskProg", "Importing reference data", async (ok, j) => {
    // a failed import can leave its set behind, which the list shows as incomplete
    try { updateKnownHash((await api("/api/context")).known_hash); } catch (e) {}
    if (!ok) return;
    toast(j.message || "Reference data imported");
    // this dialog is also reachable pre-case, from the launcher — nothing to reload then
    if ($("#launcher").style.display !== "block") load();
  });
};

/* ---------- Project VIC hash sets (their own dialog, same shared store) ---------- */
async function renderVicSets() {
  const s = await api("/api/hashsets").catch(() => ({ sets: [] }));
  const sets = (s.sets || []).filter(x => x.vic);
  const list = $("#vicList");
  list.innerHTML = sets.length
    ? sets.map(x =>
        `<div class="cs" data-id="${x.id}">` +
        `<span style="flex:1" title="${esc(x.source || "")}">${esc(x.name)} <span class="vicchip">VIC</span></span>` +
        refSetCount(x) +
        pdnaBadge(x.photodna) +
        `<span class="x" title="Remove from the shared store">✕</span></div>`).join("")
    : `<span class="muted">No Project VIC hash set imported yet.</span>`;
  list.querySelectorAll(".cs .x").forEach(x => x.onclick = async () => {
    const row = x.closest(".cs"), id = +row.dataset.id;
    if (!await askConfirm("Remove this Project VIC hash set from the shared store?\n\nEvery case stops matching against it.")) return;
    row.style.opacity = ".4";
    const r = await api("/api/hashset/global/remove", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id }),
    });
    if (r.error) { row.style.opacity = ""; return toast(r.message || "Could not remove"); }
    toast("Project VIC hash set removed");
    renderVicSets();
    const after = async () => {
      try { updateKnownHash((await api("/api/context")).known_hash); } catch (e) {}
      if ($("#launcher").style.display !== "block") load();
    };
    if (r.rematched) trackJob("#rehashInfo", "#taskProg", "Updating flags", after);
    else after();
  });
}
function openVicDlg() {
  $("#vicPath").value = ""; $("#vicName").value = "";
  $("#vicPath").readOnly = !!Lr.native;
  $("#vicPath").placeholder = Lr.native ? "click “Choose…”" : "paste the path, or Choose…";
  $("#vicGo").disabled = false;
  renderVicSets();
  $("#vicDlg").style.display = "block";
}
async function browseVic() {
  const p = await pick("hashlist", "Path to the Project VIC hash set (.json):");
  if (!p) return;
  $("#vicPath").value = p;
  if (!$("#vicName").value.trim())
    $("#vicName").value = p.split(/[\\/]/).pop().replace(/\.json$/i, "");
}
$("#btnVicSets").onclick = openVicDlg;
$("#btnVicSetsLauncher").onclick = openVicDlg;
$("#vicBrowse").onclick = browseVic;
$("#vicCancel").onclick = () => $("#vicDlg").style.display = "none";
$("#vicDlg").addEventListener("click", e => {
  if (e.target.id === "vicDlg") $("#vicDlg").style.display = "none";
});
$("#vicGo").onclick = async () => {
  const path = $("#vicPath").value.trim();
  if (!path) return toast("Choose the Project VIC hash set first");
  const name = $("#vicName").value.trim();
  $("#vicGo").disabled = true;
  const r = await api("/api/hashset/global/import", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path, name, kind: "known", vic: true }),
  });
  $("#vicGo").disabled = false;
  if (r.error) return toast(r.message || "Import failed");
  $("#vicDlg").style.display = "none";
  toast(`Importing ${r.name} — this runs in the background`);
  watchLauncherJob();                  // opened from the launcher: its bar follows it
  trackJob("#rehashInfo", "#taskProg", "Importing Project VIC hash set", async (ok, j) => {
    // a failed import can leave its set behind, which the list shows as incomplete
    try { updateKnownHash((await api("/api/context")).known_hash); } catch (e) {}
    if (!ok) return;
    toast(j.message || "Project VIC hash set imported");
    if ($("#launcher").style.display !== "block") load();
  });
};

$("#btnRedup").onclick = async () => {
  const r = await api("/api/redup", { method: "POST" });
  if (r.error) return toast(r.message || "Could not start");
  $("#btnRedup").disabled = true;
  trackJob("#redupInfo", "#taskProg", "Re-scanning for duplicates", (ok, j) => {
    $("#btnRedup").disabled = false;
    if (ok) {
      const vs = j.stats?.visual_stacks ?? 0, cl = j.stats?.clusters ?? 0;
      $("#redupInfo").textContent = `${vs} visual stacks · ${cl} near-dup clusters`;
      toast(`Re-scan done: ${vs} visual stacks`);
      load();
    }
  });
};
$("#btnScreen").onclick = async () => {
  const r = await api("/api/screen", { method: "POST" });
  if (r.error) return toast(r.message || "Could not start screening");
  $("#btnScreen").disabled = true;
  trackJob("#screenInfo", "#taskProg", "Screening", async (ok) => {
    $("#btnScreen").disabled = false;
    if (!ok) return;                     // leave the failure text in place
    try {
      const c = await api("/api/context");
      updateScreenInfo(c.screening);
    } catch (e) {}
    toast("Screening complete");
    load();
  });
};
/* ---------- snapshots ---------- */
const _snapBytes = n => {
  if (n < 1024) return n + " B";
  const u = ["KB", "MB", "GB", "TB"]; let i = -1;
  do { n /= 1024; i++; } while (n >= 1024 && i < u.length - 1);
  return n.toFixed(1) + " " + u[i];
};
async function refreshSnapList() {
  const box = $("#snapList");
  box.textContent = "Loading…";
  const rows = await api("/api/snapshots").catch(() => []);
  if (!rows.length) { box.textContent = "No snapshots yet."; return; }
  box.innerHTML = rows.map(s => {
    const when = fmtEpoch(s.created);
    const tag = s.auto ? `<span class="tagauto">auto</span>`
      : s.label ? `<span class="tagauto" style="background:#2980b9;border-color:#2980b9;color:#fff">${esc(s.label)}</span>`
      : `<span class="tagauto">manual</span>`;
    return `<div class="snaprow">
      <div><b>${when}</b> ${tag}<br><small>${esc(s.name)} · ${_snapBytes(s.size)}</small></div>
      <button class="btn" data-snap="${esc(s.name)}">Restore</button>
      <button class="btn" data-snapdel="${esc(s.name)}">Delete</button>
    </div>`;
  }).join("");
  box.querySelectorAll("button[data-snap]").forEach(b => {
    b.onclick = () => restoreSnap(b.dataset.snap);
  });
  box.querySelectorAll("button[data-snapdel]").forEach(b => {
    b.onclick = () => deleteSnap(b.dataset.snapdel);
  });
}
async function deleteSnap(name) {
  if (!await askConfirm("Delete this snapshot?\n\n" + name + "\n\nThis can't be undone.")) return;
  const r = await save("/api/snapshot/delete", { name });
  if (r.error) return toast("Delete failed: " + (r.message || "unknown error"));
  toast("Snapshot deleted");
  refreshSnapList();
}
async function restoreSnap(name) {
  if (!await askConfirm(
    "Restore this snapshot?\n\n" + name + "\n\n" +
    "The current state is saved as a \"pre-restore\" snapshot first, so this is undoable. " +
    "The case will reload.")) return;
  const r = await save("/api/snapshot/restore", { name });
  if (r.error) return toast("Restore failed: " + (r.message || "unknown error"));
  toast("Snapshot restored — reloading");
  setTimeout(() => location.reload(), 600);
}
function openSnapDlg() {
  $("#snapLabel").value = "";
  $("#snapDlg").style.display = "block";
  api("/api/snapshot/settings").then(s => { $("#snapEvery").value = String(s.interval_min); })
    .catch(() => {});
  refreshSnapList();
}
$("#snapEvery").onchange = async () => {
  const r = await save("/api/snapshot/settings", { interval_min: Number($("#snapEvery").value) });
  if (r.error) return toast("Could not change the interval");
  toast(r.interval_min ? `Automatic snapshots every ${r.interval_min} min`
    : "Automatic snapshots off");
};
$("#snapSave").onclick = async () => {
  const label = $("#snapLabel").value.trim();
  const r = await save("/api/snapshot", { label: label || null });
  if (r.error) return toast("Snapshot failed");
  $("#snapLabel").value = "";
  toast("Snapshot saved: " + r.name);
  refreshSnapList();
};
$("#snapClose").onclick = () => $("#snapDlg").style.display = "none";
$("#snapDlg").addEventListener("click", e => {
  if (e.target.id === "snapDlg") $("#snapDlg").style.display = "none";
});
$("#btnSnapshot").onclick = openSnapDlg;

/* ---------- processing history (audit log) ---------- */
// Actions written by a background run, vs. an examiner edit. Anything not listed
// here is treated as an edit for the "Show" filter.
const HIST_RUN_ACTIONS = new Set([
  "ingest", "ingest-archive", "process", "screen_pass", "rematch_hashes", "redup",
  "hashset_import", "hashset_remove", "import_vic", "export_vic",
  "carve-source", "stage-source", "unstage-source", "relink-source", "relink-folder",
  "snapshot", "restore_snapshot", "c2pa_read",
]);
// GLEAPP-triggered actions (a timer, a close-time save) read this exact actor
// string from the backend (gleapp.db.TOOL_ACTOR) - anything else is a name an
// examiner typed at some point, however long ago.
const HIST_TOOL_ACTOR = "GLEAPP (automatic)";
// Action code -> a name worth reading, rather than the internal code.
const ACTION_LABELS = {
  ingest: "Ingest", "ingest-archive": "Ingest (archive)", process: "Process",
  screen_pass: "Face / skin screening", rematch_hashes: "Re-checked known hashes",
  hashset_import: "Hash set imported", hashset_remove: "Hash set removed",
  import_vic: "Project VIC imported", export_vic: "Project VIC exported",
  "carve-source": "Carved for deleted media", "stage-source": "Copied into case",
  "unstage-source": "Copies dropped", "relink-source": "Source relinked",
  "source-renamed": "Source numbered (name already used)",
  "relink-folder": "Reattached to source",
  "recover-deleted": "Recovered deleted records", "expand-archives": "Archives expanded",
  basemap: "Basemap set", snapshot: "Snapshot", restore_snapshot: "Snapshot restored",
  delete_snapshot: "Snapshot deleted", snapshot_interval: "Snapshot interval changed",
  categorize: "Categorized", category_add: "Category added",
  category_update: "Category updated", category_delete: "Category deleted",
  category_reorder: "Categories reordered", redup: "Re-scanned for duplicates",
  set_timezone: "Timezone changed", set_use_stash: "Hash stash matching toggled",
  stash_add: "Added to hash stash", stash_clear: "Hash stash cleared",
  stash_merge: "Hash stash merged", c2pa_read: "Content Credentials read",
};
// process()'s "scope" -> a name worth reading, rather than the internal reason.
const PROCESS_SCOPE_LABELS = {
  ingest: "Initial processing", "retry-errors": "Retried failed files",
  "expand-archives": "Processed files from expanded archives",
  "carve-source": "Processed recovered/carved files",
};
// A Python dict repr (single quotes, None/True/False) -> object, best effort.
// Only still needed for "process" rows logged before it switched to real JSON.
function _parsePyRepr(s) {
  if (typeof s !== "string" || s[0] !== "{") return null;
  try {
    return JSON.parse(s
      .replace(/'/g, '"').replace(/\bNone\b/g, "null")
      .replace(/\bTrue\b/g, "true").replace(/\bFalse\b/g, "false"));
  } catch (_e) { return null; }
}
// A snapshot filename embeds the moment it was taken: case-YYYYMMDD-HHMMSS-mmm[-tag].gleapp
function _snapWhen(name) {
  const m = /^case-(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})/.exec(name || "");
  if (!m) return null;
  const [, Y, Mo, D, H, Mi, S] = m.map(Number);
  const d = new Date(Y, Mo - 1, D, H, Mi, S);
  return isNaN(d) ? null : d.toLocaleString();
}
const SNAP_REASONS = {
  auto: "automatic, timed", close: "automatic, on closing the case",
  "pre-restore": "automatic, safety copy before a restore", manual: "manual",
};
function _histDetail(e) {
  let d = null;
  try { d = e.detail ? JSON.parse(e.detail) : null; } catch (_e) { d = _parsePyRepr(e.detail); }
  if (e.action === "process" && d) {
    const scopeLabel = PROCESS_SCOPE_LABELS[d.scope] || null;
    const bits = [
      `${d.discovered ?? "?"} files`,
      `${d.processed ?? 0} processed`,
      d.skipped ? `${d.skipped} skipped` : null,
      `${d.errors ?? 0} errored`,
      d.hashset_hits ? `${d.hashset_hits} known-hash hits` : null,
      d.redundant_duplicates ? `${d.redundant_duplicates} exact dups` : null,
      d.visual_stacks ? `${d.visual_stacks} visual stacks` : null,
      d.clusters ? `${d.clusters} clusters` : null,
      d.screened === false ? "screening skipped" : null,
    ].filter(Boolean);
    let html = `<div class="hdetail">${scopeLabel ? `<b>${esc(scopeLabel)}</b> — ` : ""}${esc(bits.join(" · "))}</div>`;
    const stages = d.stages || {};
    const keys = Object.keys(stages);
    if (keys.length) {
      html += `<div class="hstages">` + keys.map(k => {
        const v = String(stages[k]);
        const bad = v.startsWith("failed");
        return `<span class="hpill ${bad ? "fail" : "ok"}" title="${esc(v)}">`
          + `${esc(k)}${bad ? " ✗" : " ✓"}</span>`;
      }).join("") + `</div>`;
    }
    return html;
  }
  if (e.action === "snapshot" && d) {
    const when = _snapWhen(d.name);
    const bits = [fmtSize(d.size) || null, SNAP_REASONS[d.reason] || null,
      d.label ? `labeled "${d.label}"` : null].filter(Boolean);
    return `<div class="hdetail">${esc((when ? "Saved " + when : d.name) +
      (bits.length ? " · " + bits.join(", ") : ""))}</div>`;
  }
  if (e.action === "delete_snapshot" && d) {
    const when = _snapWhen(d.name);
    return `<div class="hdetail">${esc("Deleted the " +
      (when ? when + " " : "") + "snapshot")}</div>`;
  }
  if (e.action === "snapshot_interval" && d) {
    return `<div class="hdetail">${esc(d.interval_min
      ? `Automatic snapshots every ${d.interval_min} min` : "Automatic snapshots off")}</div>`;
  }
  if (e.action === "restore_snapshot" && d) {
    const when = _snapWhen(d.name);
    return `<div class="hdetail">${esc("Restored the " +
      (when ? when + " " : "") + "snapshot")}</div>`;
  }
  if (e.action === "categorize" && d) {
    return `<div class="hdetail" title="${esc((d.ids || []).join(", "))}">`
      + `${esc(`Categorized ${d.count ?? (d.ids || []).length} file(s) as ${d.label ?? d.category}`)}</div>`;
  }
  if (e.action === "category_add" && d) {
    return `<div class="hdetail">${esc(`Added category "${d.name}" (code ${d.code})`)}</div>`;
  }
  if (e.action === "category_update" && d) {
    const changed = Object.keys(d.changed || {});
    return `<div class="hdetail">${esc(`Updated category "${d.name}"`
      + (changed.length ? " — " + changed.join(", ") + " changed" : ""))}</div>`;
  }
  if (e.action === "category_delete" && d) {
    return `<div class="hdetail">${esc(`Deleted category "${d.name}"`
      + (d.reassigned_to_uncategorized ? " (its files moved to Uncategorized)" : ""))}</div>`;
  }
  if (e.action === "category_reorder" && d) {
    return `<div class="hdetail">${esc("New order: " + (d.order || []).join(" → "))}</div>`;
  }
  if (e.action === "ingest" && d) {
    const srcs = (d.sources || []).map(s => `${s.name} (${s.kind})`).join(", ");
    return `<div class="hdetail">${esc(`${d.count ?? "?"} file(s) from `
      + `${(d.sources || []).length} source(s)` + (srcs ? " — " + srcs : ""))}</div>`;
  }
  if (e.action === "redup" && d) {
    const bits = [
      d.redundant_duplicates ? `${d.redundant_duplicates} exact dups` : null,
      d.visual_stacks ? `${d.visual_stacks} visual stacks` : null,
      d.clusters ? `${d.clusters} clusters` : null,
    ].filter(Boolean);
    return `<div class="hdetail">${esc(bits.length ? bits.join(" · ") : "No duplicates found")}</div>`;
  }
  if (e.action === "hashset_import" && d) {
    const bits = [`${d.added ?? 0} entries`, d.source ? `from ${d.source}` : null,
      d.photodna ? `${d.photodna} PhotoDNA (not matched)` : null].filter(Boolean);
    return `<div class="hdetail">${esc(`Imported "${d.name}" (${d.kind}) — ${bits.join(", ")}`)}</div>`;
  }
  if (e.action === "hashset_remove" && d) {
    return `<div class="hdetail">${esc(`Removed "${d.name}" (${d.kind}) — `
      + `${d.files_unflagged ?? 0} file(s) unflagged`)}</div>`;
  }
  if (e.action === "screen_pass" && d) {
    return `<div class="hdetail">${esc(`Screened ${d.count ?? "?"} file(s) for `
      + `faces / skin tone (${d.backend || "?"}) — run on demand`)}</div>`;
  }
  return e.detail ? `<div class="hdetail">${esc(e.detail)}</div>` : "";
}
function _histMatch(e, f) {
  if (f === "runs") return HIST_RUN_ACTIONS.has(e.action);
  if (f === "edits") return !HIST_RUN_ACTIONS.has(e.action);
  if (f === "failed") return /failed/i.test(e.detail || "");
  return true;
}
async function refreshHistList() {
  const box = $("#histList");
  box.textContent = "Loading…";
  const rows = await api("/api/audit").catch(() => []);
  const f = $("#histFilter").value;
  const shown = rows.filter(e => _histMatch(e, f));
  if (!shown.length) { box.textContent = rows.length ? "Nothing matches this filter." : "No history recorded yet."; return; }
  box.innerHTML = shown.map(e => {
    const auto = e.actor === HIST_TOOL_ACTOR;
    const actorHtml = auto
      ? `<span class="hactor auto" title="GLEAPP did this on its own - not a click">⚙ automatic</span>`
      : `<span class="hactor">${esc(e.actor || "")}</span>`;
    return `<div class="histrow">
    <div class="htop">
      <time>${esc(fmtEpoch(e.ts))}</time>
      <span class="hact">${esc(ACTION_LABELS[e.action] || e.action)}</span>
      ${actorHtml}
    </div>
    ${_histDetail(e)}
  </div>`;
  }).join("");
}
function openHistDlg() {
  $("#histDlg").style.display = "block";
  refreshHistList();
}
$("#histFilter").onchange = refreshHistList;
$("#histRefresh").onclick = refreshHistList;
$("#histClose").onclick = () => $("#histDlg").style.display = "none";
$("#histDlg").addEventListener("click", e => {
  if (e.target.id === "histDlg") $("#histDlg").style.display = "none";
});
// opened from the "☰ Menu" dropdown's Help section

/* ---------- local hash stash ---------- */
const STASH_CAT_NAMES = { 1: "CAM", 2: "Child Exploitative", 3: "CGI / Animation" };
function stashRows(byCat, catList) {
  const cats = (catList || [1, 2, 3]).slice().sort();
  let total = 0, html = "";
  for (const c of cats) {
    const n = byCat[c] || 0; total += n;
    html += `<div><span class="dot" style="background:${catColor(c)}"></span>`
      + `${esc(catName(c) || STASH_CAT_NAMES[c] || "Category " + c)}</div>`
      + `<div class="n">${n.toLocaleString()}</div>`;
  }
  html += `<div class="tot">Total</div><div class="n tot">${total.toLocaleString()}</div>`;
  return html;
}
let stashLastTotal = 0;
async function refreshStashDlg() {
  // "This case" only means something with a case open - hide it on the launcher.
  const hasCase = $("#launcher").style.display !== "block";
  $("#stashCaseSection").style.display = hasCase ? "" : "none";
  if (hasCase) $("#stashCase").innerHTML = "<div class='muted'>Loading…</div><div></div>";
  const d = await api("/api/stash").catch(() => null);
  if (!d) {
    if (hasCase) $("#stashCase").innerHTML = "<div>Couldn't read the stash.</div><div></div>";
    return;
  }
  stashLastTotal = d.stash.total || 0;
  $("#stashTotal").innerHTML = stashRows(d.stash.by_category, d.case.categories);
  const others = Object.entries(d.stash.by_region || {}).filter(([k]) => k !== d.stash.region);
  $("#stashRegion").textContent = `${d.stash.region} entries`
    + (others.length ? ` (also held: ${others.map(([k, n]) => `${k} ${n.toLocaleString()}`).join(", ")} — matched only in cases of that region)` : "");
  if (hasCase) {
    $("#stashCase").innerHTML = stashRows(d.case.by_category, d.case.categories);
    $("#stashAdd").disabled = !d.case.eligible;
    $("#stashAdd").textContent = d.case.eligible
      ? `Add this case's ${d.case.eligible.toLocaleString()} hash(es) to the stash`
      : `No files in this case's stash categories (${d.case.categories.join(", ")}) yet`;
  }
  $("#stashClear").disabled = !d.stash.total;
  $("#stashUpdated").textContent = d.stash.updated
    ? "Stash last updated " + fmtEpoch(d.stash.updated)
    : "The stash is empty.";
  $("#stashPath").textContent = d.stash.path || "";
  $("#stashShared").textContent = d.stash.shared ? " — shared location" : "";
  $("#stashResetPath").style.display = d.stash.shared ? "" : "none";
}
async function stashRefreshAndSidebar() {
  await refreshStashDlg();
  try { updateKnownHash((await api("/api/context")).known_hash); } catch (e) {}
}
function openStashDlg() { $("#stashDlg").style.display = "block"; refreshStashDlg(); }
$("#btnStash").onclick = openStashDlg;
$("#stashInfo").onclick = openStashDlg;
$("#stashClose").onclick = () => $("#stashDlg").style.display = "none";
$("#stashDlg").addEventListener("click", e => {
  if (e.target.id === "stashDlg") $("#stashDlg").style.display = "none";
});
$("#stashAdd").onclick = async () => {
  $("#stashAdd").disabled = true;
  const r = await api("/api/stash/add", { method: "POST" });
  if (r.error) { toast(r.message || "Could not update the stash"); return refreshStashDlg(); }
  toast(`Stash: +${r.added.toLocaleString()} new (${r.submitted.toLocaleString()} submitted, `
    + `${r.total.toLocaleString()} total)`);
  stashRefreshAndSidebar();
};
$("#stashClear").onclick = () => {
  $("#wipeCount").textContent = stashLastTotal.toLocaleString();
  $("#wipeConfirm").checked = false;
  $("#wipeGo").disabled = true;
  $("#stashWipeDlg").style.display = "block";
};
$("#wipeConfirm").onchange = () => { $("#wipeGo").disabled = !$("#wipeConfirm").checked; };
$("#wipeCancel").onclick = () => { $("#stashWipeDlg").style.display = "none"; };
$("#stashWipeDlg").addEventListener("click", e => {
  if (e.target.id === "stashWipeDlg") $("#stashWipeDlg").style.display = "none";
});
$("#wipeGo").onclick = async () => {
  if (!$("#wipeConfirm").checked) return;
  $("#wipeGo").disabled = true;
  const r = await api("/api/stash/clear", { method: "POST" });
  $("#stashWipeDlg").style.display = "none";
  if (r.error) return toast(r.message || "Clear failed");
  toast(`Stash cleared — ${(r.removed || 0).toLocaleString()} entries removed`);
  stashRefreshAndSidebar();
};
async function stashExport(format) {
  const r = await api("/api/stash/export", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ format })
  });
  if (r.error) return toast(r.message || "Export failed");
  toast(`Stash written to ${r.written} — click to open the folder`, 6000, () => openFolder(r.dir));
}
$("#stashExportDb").onclick = () => stashExport("db");
$("#stashExportCsv").onclick = () => stashExport("csv");
$("#stashMerge").onclick = async () => {
  const p = await pick("stashfile", "Path to the external hash stash file (.hstash or .csv):");
  if (!p) return;
  const r = await api("/api/stash/merge", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path: p })
  });
  if (r.error) return toast(r.message || "Merge failed");
  toast(`Merged — +${r.added.toLocaleString()} new, ${r.total.toLocaleString()} total`);
  stashRefreshAndSidebar();
};
$("#stashMergePrecat").onclick = async () => {
  const p = await pick("precategorized", "Path to the pre-categorized hash set (.json):");
  if (!p) return;
  const r = await api("/api/stash/merge-precategorized", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path: p })
  });
  if (r.error) return toast(r.message || "Merge failed");
  const skipped = r.skipped_category ? `, ${r.skipped_category.toLocaleString()} outside the ${r.region} stash categories skipped` : "";
  toast(`Merged — +${r.added.toLocaleString()} new, ${r.total.toLocaleString()} total${skipped}`);
  stashRefreshAndSidebar();
};
async function stashSetPath(p) {
  const r = await api("/api/stash/path", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path: p || "" })
  });
  if (r.error) return toast(r.message || "Could not switch stash file");
  toast(p ? "Now using the shared stash file" : "Back to your own stash file");
  stashRefreshAndSidebar();
}
$("#stashSetPath").onclick = async () => {
  const p = await pick("stashfile", "Path to the shared stash file (e.g. on a network drive):");
  if (p) stashSetPath(p);
};
$("#stashResetPath").onclick = async () => {
  if (await askConfirm("Switch back to your own per-user stash file?\n\n"
    + "The shared file is left untouched; your local stash is used again "
    + "(it may be empty or out of date — Merge the shared file in if you want).")) {
    stashSetPath("");
  }
};

$("#btnClose").onclick = async () => {
  if (liveTimer) return toast("Processing is still running — let it finish first");
  if (pendingNoteFlush) { try { await pendingNoteFlush(); } catch (e) {} }
  setSaveState("saving");
  const r = await api("/api/case/close", { method: "POST" });
  if (r && r.error) { setSaveState("saved"); return toast(r.message || "Could not close the case"); }
  location.reload();   // boot() sees no case -> shows the launcher
};
async function runVicExport(onlyCategorized) {
  $("#vicExportDlg").style.display = "none";
  const r = await api("/api/report", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ format: ["vic"], only_categorized: onlyCategorized })
  });
  if (r.error) return toast(r.message || "VIC export failed");
  const notes = exportNotes(r.notes);
  toast("Project VIC file written: " + (r.written[0] || r.dir) + notes, notes ? 15000 : undefined);
}
// what an export's writers asked the examiner to know, after its toast's own text
function exportNotes(notes) {
  return notes && notes.length ? " — " + notes.join(" ") : "";
}
$("#btnVic").onclick = () => { $("#vicExportDlg").style.display = "block"; };
$("#vicExportAll").onclick = () => runVicExport(false);
$("#vicExportCatOnly").onclick = () => runVicExport(true);
$("#vicExportCancel").onclick = () => $("#vicExportDlg").style.display = "none";
$("#vicExportDlg").addEventListener("click", e => {
  if (e.target.id === "vicExportDlg") $("#vicExportDlg").style.display = "none";
});

/* ---------- add evidence to an already-open case ---------- */
// Same source kinds/options as the launcher's "New case" screen, but posted
// straight to the already-open case's /api/case/ingest (that endpoint has
// always accepted an ingest on a case with files in it already - only the
// launcher exposed a way to call it). Kept as its own small state object
// rather than reusing Lr.sources, which belongs to the case-less launcher.
const AE = { sources: [] };
async function aeAddSource(p, discover = true) {
  const list = Array.isArray(p) ? p : [p];
  const got = discover ? await evidenceEntries(list) : membersSources(list, null, "only");
  for (const e of got)
    if (!AE.sources.some(s => s.path === e.path)) AE.sources.push(e);
  aeRenderSources();
}
function aeRenderSources() {
  const icon = { spec: "\u{1F4C4} ", archive: "\u{1F4E6} ", set: "\u{1F4E6} " };   // 📄  📦  📁
  $("#aeList").innerHTML = AE.sources.map((s, i) =>
    `<div class="s"><span title="${esc((s.paths || [s.path]).join("\n"))}">${icon[s.kind] || "\u{1F4C1} "}${esc(sourceLabel(s))}</span>
     <b data-rm="${i}" style="cursor:pointer;color:var(--danger)">×</b></div>`).join("");
  $("#aeList").querySelectorAll("[data-rm]").forEach(b =>
    b.onclick = () => { AE.sources.splice(+b.dataset.rm, 1); aeRenderSources(); });
}
$("#aeAddFolder").onclick = async () => aeAddSource(await pick("folder"), false);
$("#aeAddFile").onclick = async () => aeAddSource(await pickMany("ingestfile"));
$("#aeAdd").onclick = () => { aeAddSource($("#aeTypePath").value); $("#aeTypePath").value = ""; };
$("#aeTypePath").addEventListener("keydown", e => {
  if (e.key === "Enter") { aeAddSource($("#aeTypePath").value); $("#aeTypePath").value = ""; }
});
$("#aeKf").addEventListener("input", () => $("#aeKfv").textContent = $("#aeKf").value);
$("#aeWorkers").addEventListener("input", () => $("#aeWkv").textContent = $("#aeWorkers").value);
for (const id of ["optExpand", "aeExpand"])
  $("#" + id).addEventListener("change", () =>
    $("#" + id + "Warn").style.display = $("#" + id).checked ? "block" : "none");
$("#btnAddEvidence").onclick = () => {
  AE.sources = [];
  aeRenderSources();
  $("#aeTypePath").value = "";
  $("#aeScreen").checked = true;
  $("#aeStage").checked = false;
  $("#aeCarve").checked = false;
  $("#aeC2pa").checked = false;
  $("#aeExpand").checked = false;
  $("#aeExpandWarn").style.display = "none";
  $("#aeDocs").checked = false;
  $("#aeKf").value = 6; $("#aeKfv").textContent = "6";
  $("#aeWorkers").value = defaultWorkers; $("#aeWkv").textContent = defaultWorkers;
  $("#aeGo").disabled = false;
  $("#addEvDlg").style.display = "block";
};
$("#aeCancel").onclick = () => $("#addEvDlg").style.display = "none";
$("#addEvDlg").addEventListener("click", e => {
  if (e.target.id === "addEvDlg") $("#addEvDlg").style.display = "none";
});
$("#aeGo").onclick = async () => {
  if (!AE.sources.length) return toast("Add at least one folder, archive, disk image, or JSON file first");
  const specs = AE.sources.filter(s => s.kind === "spec").map(s => s.path);
  // folders and archives both go through parse_source_spec server-side, which
  // detects an archive (or a disk image, E01 or raw) from its bytes and ingests it as one.
  const folders = AE.sources.filter(s => s.kind === "folder" || s.kind === "archive" || s.kind === "set")
    .map(sourceBody)
    // every spec file after the first goes as a source of its own (C4P and C4M together)
    .concat(specs.slice(1).map(path => ({ path })));
  $("#aeGo").disabled = true;
  const ing = await postIngest({
    spec: specs[0] || null, sources: folders,
    options: { screen: $("#aeScreen").checked, keyframes: +$("#aeKf").value,
               workers: +$("#aeWorkers").value,
               stage: $("#aeStage").checked, carve: $("#aeCarve").checked,
               c2pa: $("#aeC2pa").checked,
               expand_archives: $("#aeExpand").checked,
               expand_documents: $("#aeDocs").checked }
  });
  if (ing.error) { $("#aeGo").disabled = false; return toast(ing.message || "Could not start ingest"); }
  $("#addEvDlg").style.display = "none";
  toast(`Ingesting ${ing.sources.length} source(s)…`);
  // the bottom bar follows the job, as it does for a new case: the gallery and the
  // Source list refresh while the files process, so a new source is listed as soon
  // as its files are registered rather than after the whole job
  liveTick = 0; liveJob();
};

/* ---------- resizable sidebars (drag the shared border to widen/narrow) ---------- */
function makePaneResizable(paneSel, handleSel, { min, max, side, storageKey }) {
  const pane = $(paneSel), handle = $(handleSel);
  if (!pane || !handle) return;
  const clamp = w => Math.max(min, Math.min(max, w));
  const applyWidth = w => { pane.style.width = w + "px"; pane.style.flex = `0 0 ${w}px`; };
  try {
    const saved = +localStorage.getItem(storageKey);
    if (saved) applyWidth(clamp(saved));
  } catch (e) {}
  handle.addEventListener("mousedown", e => {
    e.preventDefault();
    const startX = e.clientX;
    const startW = pane.getBoundingClientRect().width;
    handle.classList.add("drag");
    document.body.classList.add("colresize");
    const move = ev => {
      const delta = side === "left" ? startX - ev.clientX : ev.clientX - startX;
      applyWidth(clamp(Math.round(startW + delta)));
    };
    const up = () => {
      document.removeEventListener("mousemove", move);
      document.removeEventListener("mouseup", up);
      handle.classList.remove("drag");
      document.body.classList.remove("colresize");
      try { localStorage.setItem(storageKey, parseInt(pane.style.width, 10)); } catch (e) {}
    };
    document.addEventListener("mousemove", move);
    document.addEventListener("mouseup", up);
  });
  handle.addEventListener("dblclick", () => {
    pane.style.width = ""; pane.style.flex = "";
    try { localStorage.removeItem(storageKey); } catch (e) {}
  });
}
makePaneResizable("aside.filters", "#filtersRz", { min: 180, max: 480, side: "right", storageKey: "gleapp.sidebarw" });
makePaneResizable("#meta", "#metaRz", { min: 260, max: 700, side: "left", storageKey: "gleapp.detailw" });

/* ---------- launcher ---------- */
const Lr = { native: false, sources: [], recent: [], recentExpanded: false, logo: null };
function fmtAgo(ts) {
  const s = (Date.now() / 1000) - ts;
  if (s < 3600) return Math.round(s / 60) + "m ago";
  if (s < 86400) return Math.round(s / 3600) + "h ago";
  return Math.round(s / 86400) + "d ago";
}
/* GLEAPP's own confirm and prompt. The browser's built-in ones title themselves with
   the page's local address ("127.0.0.1:61319 says"), which means nothing to an examiner,
   so every question GLEAPP asks goes through this window instead. askConfirm resolves
   true or false; askText resolves the text typed, or null when cancelled. Enter answers
   OK and Esc cancels, as in the built-in ones. */
function askDlg(message, input) {
  return new Promise(resolve => {
    let d = $("#askDlg");
    if (!d) {
      d = document.createElement("div");
      d.id = "askDlg";
      d.innerHTML = '<div class="box"><div class="msg"></div><input type="text" class="inp">'
        + '<div class="btns"><button class="btn sm" data-r="0">Cancel</button>'
        + '<button class="btn sm ok" data-r="1">OK</button></div></div>';
      document.body.appendChild(d);
    }
    const inp = d.querySelector(".inp");
    d.querySelector(".msg").textContent = message;
    inp.style.display = input == null ? "none" : "";
    inp.value = input == null ? "" : input;
    const done = ok => {
      d.style.display = "none";
      document.removeEventListener("keydown", key, true);
      d.onclick = null;
      resolve(input == null ? ok : (ok ? inp.value : null));
    };
    const key = e => {                  // the gallery's own shortcuts must not see these keys
      if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); done(true); }
      else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); done(false); }
    };
    document.addEventListener("keydown", key, true);
    d.onclick = e => {
      if (e.target === d) return done(false);
      const b = e.target.closest("[data-r]");
      if (b) done(b.dataset.r === "1");
    };
    d.style.display = "block";
    (input == null ? d.querySelector(".ok") : inp).focus();
    if (input != null) inp.select();
  });
}
const askConfirm = message => askDlg(message, null);
const askText = (message, value = "") => askDlg(message, value);
async function pick(kind, label) {
  if (Lr.native) {
    try {
      const r = await api("/api/pick", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind })
      });
      if (r && !r.error) return r.path || null;   // path or user-cancelled (null)
      if (r && r.error) toast("File dialog: " + r.error + " — type the path instead");
    } catch (e) {
      toast("File dialog unavailable — type the path instead");
    }
  }
  return await askText(label || ({ folder: "Folder path:",
    archive: "Path to the extraction archive or disk image (zip, tar, tar.gz/bz2/xz, E01, Ex01, AFF, AFF4, DMG, VHD, VHDX, VMDK, QCOW2, raw .img/.dd or any segment of a split set):",
    basemap: "Path to a basemap file (.pmtiles or .mbtiles):",
    casefile: "Path to the case.gleapp file:",
    ingestfile: "Path to the evidence file (extraction archive, E01, Ex01, AFF, AFF4, DMG, virtual machine disk or raw disk image, or .json job/VIC file, or C4All index .xml):"
    }[kind]
    || "Path to .json job file:")) || null;
}
// Several evidence files at once: the member images of one RAID set. The desktop
// dialog allows several; typed, it is one path. Resolves to a list of paths, or null.
async function pickMany(kind, label) {
  if (Lr.native) {
    try {
      const r = await api("/api/pick", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind, multiple: true })
      });
      if (r && !r.error) return (r.paths && r.paths.length) ? r.paths : (r.path ? [r.path] : null);
      if (r && r.error) toast("File dialog: " + r.error + ". Type the path instead.");
    } catch (e) {
      toast("File dialog unavailable. Type the path instead.");
    }
  }
  const typed = await askText(label || "Path to the evidence file (extraction archive, E01, Ex01, AFF, AFF4, DMG, virtual machine disk or raw disk image, or .json job/VIC file, or C4All index .xml):");
  return typed ? [typed] : null;
}

/* ---------- ExifTool metadata in the details pane ---------- */
// Collapsed by default and read only when opened. Inside: a filter box, then tabs:
// "Key" (the fields examiners look for first, in plain words) and one tab per
// category, each a flat table. Whether the section was left open, and which tab,
// is remembered for the next file.
const EXIF_OPEN_KEY = "gleapp.exiftoolOpen";
const EXIF_TAB_KEY = "gleapp.exiftoolTab";
const EXIF_TAB_SHORT = { exif: "EXIF", gps: "GPS", makernotes: "Maker", xmp: "XMP", iptc: "IPTC",
  video: "Video", composite: "Calc", file: "File", other: "Other" };
function exifRemembered() {
  try { return localStorage.getItem(EXIF_OPEN_KEY) === "1"; } catch (e) { return false; }
}
function exifTabRemembered() {
  try { return localStorage.getItem(EXIF_TAB_KEY) || "key"; } catch (e) { return "key"; }
}
// The Key tab: ExifTool's highlight fields joined into plain-language rows.
function exifKeyRows(hl) {
  const v = Object.fromEntries((hl || []).map(x => [x.tag, x.value]));
  const rows = [];
  const add = (label, val) => { if (val) rows.push([label, val]); };
  // many models already start with the maker ("Canon EOS 5D"): don't say it twice
  const model = v.Model || "";
  add("Camera", v.Make && !model.toLowerCase().startsWith(String(v.Make).toLowerCase())
    ? [v.Make, model].filter(Boolean).join(" ") : model || v.Make);
  add("Lens", v.LensModel);
  add("Taken", v.DateTimeOriginal ? `${v.DateTimeOriginal}${v.OffsetTimeOriginal ? " " + v.OffsetTimeOriginal : ""}` : "");
  if (!v.DateTimeOriginal) add("Created", v.CreateDate);
  add("Software", v.Software);
  add("Serial", v.SerialNumber || v.BodySerialNumber || v.InternalSerialNumber);
  if (v.GPSLatitude && v.GPSLongitude) {
    const ref = r => r ? " " + String(r).charAt(0) : "";
    add("GPS", `${v.GPSLatitude}${ref(v.GPSLatitudeRef)}, ${v.GPSLongitude}${ref(v.GPSLongitudeRef)}`);
  }
  add("Altitude", v.GPSAltitude);
  add("Artist", v.Artist);
  add("Copyright", v.Copyright);
  return rows;
}
const C2PA_OPEN_KEY = "gleapp.c2paOpen";
// The details pane's Content Credentials section: what the read pass kept for this
// file, grouped as the report card shows it. Nothing is read from here.
function wireC2pa(id) {
  const box = $("#mC2pa");
  if (!box) return;
  let loaded = false;
  const load = async () => {
    if (loaded) return;
    loaded = true;
    const body = $("#mC2paBody");
    const r = await api(`/api/file/${id}/c2pa`).catch(() => ({ error: "request failed" }));
    if (!document.body.contains(body)) return;            // another file opened meanwhile
    if (r.error) { body.textContent = `Could not load: ${r.error}`; return; }
    const label = (r.credential_labels || {})[r.read ? r.credentials : ""] || "";
    box.querySelector("summary").textContent = `Content Credentials · ${label}`;
    if (!r.read) {
      body.textContent = "Not read yet. Use Read Content Credentials in the sidebar's "
        + "Content Credentials section to read every picture and video not read.";
      return;
    }
    body.classList.remove("muted");
    const help = (r.credential_help || {})[r.credentials] || "";
    body.innerHTML = (r.groups || []).map(([title, rows]) =>
      `<div class="muted" style="margin-top:6px">${esc(title)}</div>
       <table class="exTable"><tbody>${rows.map(([k, v]) =>
         `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join("")}</tbody></table>`).join("")
      + `<div class="muted exFoot" title="${esc(r.ai_rule || "")}">${esc(help)} ${esc(r.caveat || "")}</div>`;
  };
  box.addEventListener("toggle", () => {
    try { localStorage.setItem(C2PA_OPEN_KEY, box.open ? "1" : "0"); } catch (e) {}
    if (box.open) load();
  });
  let remembered = false;
  try { remembered = localStorage.getItem(C2PA_OPEN_KEY) === "1"; } catch (e) {}
  if (remembered) box.open = true;   // fires toggle, which loads
}

function wireExifTool(id) {
  const box = $("#mExif");
  if (!box) return;
  let loaded = false;
  const load = async () => {
    if (loaded) return;
    loaded = true;
    const body = $("#mExifBody");
    const r = await api(`/api/file/${id}/exiftool`).catch(() => ({ error: "request failed" }));
    if (!document.body.contains(body)) return;            // another file opened meanwhile
    if (r.available === false) {
      body.textContent = "ExifTool is not available on this computer. Install ExifTool (exiftool.org) " +
        "or use a GLEAPP build that includes it, then open this section again.";
      return;
    }
    if (r.error && !(r.fields || []).length) { body.textContent = `ExifTool could not read this file: ${r.error}`; return; }
    const fields = r.fields || [];
    const cats = (r.categories || []).map(c => ({ ...c, rows: fields.filter(x => x.category === c.key) }))
      .filter(c => c.rows.length);
    const keyRows = exifKeyRows(r.highlights);
    box.querySelector("summary").textContent = `Metadata (ExifTool) · ${fields.length} fields`;
    body.classList.remove("muted");
    const fieldRow = (x, withCat) => `<tr${x.family === "Composite" ? ' class="exCalc" title="Calculated by ExifTool, not stored in the file"' : ""}>
        <td title="${esc(x.group)}">${esc(x.tag)}${withCat ? ` <span class="exBadge">${esc(EXIF_TAB_SHORT[x.category] || x.category)}</span>` : ""}</td>
        <td>${esc(x.value)}</td></tr>`;
    const tabs = [{ key: "key", short: "Key", label: "Key fields", help: "The fields examiners usually look for first, as stored in the file." },
      ...cats.map(c => ({ key: c.key, short: EXIF_TAB_SHORT[c.key] || c.label, label: c.label, help: c.help || "" }))];
    let current = exifTabRemembered();
    if (!tabs.some(t => t.key === current)) current = "key";
    body.innerHTML = `
      <input id="mExifFind" type="search" placeholder="Filter fields (name or value)" class="exFind">
      <div class="exTabs" role="tablist">${tabs.map(t =>
        `<button type="button" role="tab" class="exTab" data-tab="${esc(t.key)}" title="${esc(t.label + (t.help ? ": " + t.help : ""))}">${esc(t.short)}</button>`).join("")}</div>
      <div id="mExifNote" class="muted exNote"></div>
      <table class="exTable"><tbody id="mExifRows"></tbody></table>
      <div class="muted exFoot">${fields.length} fields${r.version ? ` · ExifTool ${esc(r.version)}` : ""}</div>`;
    const rowsEl = $("#mExifRows"), note = $("#mExifNote"), find = $("#mExifFind");
    const draw = () => {
      const q = find.value.trim().toLowerCase();
      body.querySelectorAll(".exTab").forEach(b => {
        b.classList.toggle("on", !q && b.dataset.tab === current);
        b.classList.toggle("dim", !!q);
      });
      let html = "", msg = "";
      if (q) {
        const hits = fields.filter(x => (x.tag + " " + x.value).toLowerCase().includes(q));
        html = hits.map(x => fieldRow(x, true)).join("");
        msg = hits.length ? `${hits.length} matching field${hits.length === 1 ? "" : "s"}, from every tab` : "No field matches.";
      } else if (current === "key") {
        html = keyRows.map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join("");
        msg = keyRows.length ? "" : "None of the key fields are in this file. The other tabs have everything ExifTool read.";
      } else {
        const c = cats.find(c => c.key === current);
        html = c ? c.rows.map(x => fieldRow(x, false)).join("") : "";
        msg = current === "composite" ? "Calculated by ExifTool from other fields. Not stored in the file." : "";
      }
      rowsEl.innerHTML = html;
      note.textContent = msg;
      note.style.display = msg ? "" : "none";
    };
    body.querySelectorAll(".exTab").forEach(b => b.onclick = () => {
      current = b.dataset.tab;
      try { localStorage.setItem(EXIF_TAB_KEY, current); } catch (e) { /* not kept */ }
      find.value = "";
      draw();
    });
    find.addEventListener("input", draw);
    draw();
  };
  box.addEventListener("toggle", () => {
    try { localStorage.setItem(EXIF_OPEN_KEY, box.open ? "1" : "0"); } catch (e) { /* not kept */ }
    if (box.open) load();
  });
  if (exifRemembered()) box.open = true;                  // fires toggle, which loads
}

/* ---------- RAID member images ---------- */
// What one evidence entry becomes, given what the server found beside it
// (/api/source/members) and the examiner's choice: "use" reads the image picked
// and the members found with it as one source, "only" the image picked alone,
// "cancel" adds nothing. Several paths picked together are one source as given.
function membersSources(paths, found, choice) {
  const clean = (paths || []).map(p => String(p || "").trim().replace(/^["']|["']$/g, ""))
    .filter(Boolean);
  if (!clean.length || choice === "cancel") return [];
  if (clean.length > 1) return [{ kind: "set", path: clean[0], paths: clean, found: [] }];
  const p = clean[0];
  const kind = SPEC_RE.test(p) ? "spec" : ARCHIVE_RE.test(p) ? "archive" : "folder";
  // what the search found and what the examiner did with it, which the case records
  const discovery = (c) => ({ choice: c, added: (found.added || []).map(a => a.path),
    unused: (found.unused || []).map(u => ({ path: u.path, why: u.why })),
    missing: found.missing || [] });
  if (!found || !found.searched) return [{ kind, path: p }];
  if (!(found.added || []).length) return [{ kind, path: p, discovery: discovery("nothing-added") }];
  if (choice !== "use") return [{ kind, path: p, discovery: discovery("only") }];
  return [{ kind: "set", path: found.paths[0], paths: found.paths.slice(),
            found: found.added.map(a => a.path), discovery: discovery("used") }];
}
// What a key does in the member dialog: Enter activates the button that has the
// focus ("Use them" has it when the dialog opens, so it is the default) and nothing
// when no button has it; Escape cancels.
// Where Tab (or Shift+Tab, ``back``) moves the focus among the dialog's ``count``
// controls from the one at ``at`` (-1 when the focus is outside it): round, never out.
function membersTab(at, count, back) {
  if (!count) return -1;
  if (at < 0) return back ? count - 1 : 0;
  return back ? (at - 1 + count) % count : (at + 1) % count;
}
function membersKey(key, focused) {
  if (key === "Escape") return "cancel";
  if (key === "Enter") return focused || null;
  return null;
}
// Shown only when the search would add files. Resolves to "use" (the button focused
// when it opens), "only" or "cancel" (Escape).
function askMembers(picked, found) {
  return new Promise(resolve => {
    const name = p => String(p).split(/[\\/]/).filter(Boolean).pop();
    const wrap = document.createElement("div");
    wrap.id = "membersDlg";
    wrap.style.cssText = "position:fixed;inset:0;z-index:10000;display:flex;"
      + "align-items:center;justify-content:center;background:rgba(0,0,0,.45)";
    const added = found.added || [], unused = found.unused || [];
    const warn = (found.warnings || []).map(w =>
      `<div style="color:var(--danger);margin-bottom:6px">${esc(w)}</div>`).join("");
    const missing = (found.missing || []).map(m => `<li>${esc(m)}</li>`).join("");
    wrap.innerHTML = `<div role="dialog" aria-modal="true" style="background:var(--panel);color:var(--fg);
        border:1px solid var(--line);border-radius:8px;padding:16px 18px;min-width:360px;
        max-width:min(720px,92vw);max-height:85vh;overflow:auto">
      <div style="margin-bottom:8px"><b>${esc(name(picked))}</b> is a member of a RAID set.
        ${added.length} other member image${added.length === 1 ? " was" : "s were"} found beside it,
        by what each file records about itself:</div>
      ${warn}
      <ul data-added style="margin:4px 0 10px 18px;padding:0">${added.map(a =>
        `<li title="${esc(a.path)}"><b>${esc(name(a.path))}</b>: ${esc(a.why)}</li>`).join("")}</ul>
      ${missing ? `<div style="margin-bottom:4px">Not found in any file:</div>
        <ul style="margin:4px 0 10px 18px;padding:0">${missing}</ul>` : ""}
      ${unused.length ? `<details style="margin-bottom:10px"><summary>Not used (${unused.length})</summary>
        <ul data-unused style="margin:4px 0 0 18px;padding:0">${unused.map(u =>
          `<li title="${esc(u.path)}">${esc(name(u.path))}: ${esc(u.why)}</li>`).join("")}</ul></details>` : ""}
      <div style="font-size:12px;opacity:.8">Used, they are read as one source with the image
        picked, and the case records which were found rather than picked.</div>
      <div style="margin-top:12px;text-align:right">
        <button type="button" data-r="cancel">Cancel</button>
        <button type="button" data-r="only">Only the file I picked</button>
        <button type="button" data-r="use" class="ok">Use them</button></div>
    </div>`;
    const done = v => { document.removeEventListener("keydown", key, true); wrap.remove(); resolve(v); };
    const key = e => {
      const inside = document.activeElement && wrap.contains(document.activeElement);
      if (e.key === "Tab") {
        // focus stays in the dialog: Tab and Shift+Tab cycle through its controls
        const stops = [...wrap.querySelectorAll("button, summary")];
        const next = membersTab(inside ? stops.indexOf(document.activeElement) : -1,
                                stops.length, e.shiftKey);
        e.preventDefault(); e.stopPropagation();
        if (next >= 0) stops[next].focus();
        return;
      }
      const focused = inside ? document.activeElement.closest("[data-r]") : null;
      const got = membersKey(e.key, focused ? focused.dataset.r : null);
      if (got) { e.preventDefault(); e.stopPropagation(); done(got); }
      else if (e.key === "Enter") {
        // Enter on the dialog's own disclosure works as usual; it never reaches the
        // page behind the dialog
        e.stopPropagation();
        if (!inside) e.preventDefault();
      }
    };
    document.addEventListener("keydown", key, true);
    wrap.onclick = e => {
      const b = e.target.closest("[data-r]");
      if (b) done(b.dataset.r);
    };
    document.body.appendChild(wrap);
    wrap.querySelector('[data-r="use"]').focus();
  });
}
// The entries one pick or typed path adds: several paths are one source; one disk
// image that belongs to a RAID set has the other members looked for beside it, and
// the examiner is asked only when the search would add files.
async function evidenceEntries(paths) {
  let clean = (paths || []).map(p => String(p || "").trim().replace(/^["']|["']$/g, ""))
    .filter(Boolean);
  // index files picked together (C4P and C4M) are a source each, not a disk set
  if (clean.length > 1 && clean.every(p => SPEC_RE.test(p)))
    return clean.flatMap(p => membersSources([p], null, "only"));
  if (clean.length > 1) {
    // picked together: one source, each disk once. Paths that open a disk already
    // picked are said and dropped; anything not a disk image is refused here.
    let r = null;
    try {
      r = await api("/api/source/members", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ paths: clean })
      });
    } catch (e) { r = { error: true, message: "request failed" }; }
    if (!r || r.error) { toast((r && r.message) || "Those files cannot be read as one source"); return []; }
    if ((r.same || []).length && !await askConfirm("Some of the files picked are the same disk:\n\n"
        + r.same.join("\n") + `\n\nRead the ${r.paths.length} different disk image${r.paths.length === 1 ? "" : "s"}?`))
      return [];
    if ((r.copies || []).length && !await askConfirm("Some of the files picked may be copies of one disk:\n\n"
        + r.copies.join("\n") + "\n\nRead them all anyway?"))
      return [];
    clean = r.paths;
    if (clean.length > 1) return membersSources(clean, null, "only");
  }
  if (clean.length !== 1 || SPEC_RE.test(clean[0]) || ARCHIVE_RE.test(clean[0]))
    return membersSources(clean, null, "only");
  let found = null;
  try {
    found = await api("/api/source/members", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: clean[0] })
    });
  } catch (e) { found = null; }
  if (!found || found.error || !(found.added || []).length)
    return membersSources(clean, found && !found.error ? found : null, "only");
  return membersSources(clean, found, await askMembers(clean[0], found));
}
const sourceLabel = s => s.kind === "set"
  ? `${s.path} (+${s.paths.length - 1} member image${s.paths.length === 2 ? "" : "s"})`
  : s.path;
const sourceBody = s => ({ name: s.path.split(/[\\/]/).filter(Boolean).pop(), path: s.path,
  ...(s.kind === "set" ? { paths: s.paths, found: s.found } : {}),
  ...(s.discovery ? { discovery: s.discovery } : {}) });

function renderSources() {
  const icon = { spec: "\u{1F4C4} ", archive: "\u{1F4E6} ", set: "\u{1F4E6} " };   // 📄  📦  📁
  $("#srcList").innerHTML = Lr.sources.map((s, i) =>
    `<div class="s"><span title="${esc((s.paths || [s.path]).join("\n"))}">${icon[s.kind] || "\u{1F4C1} "}${esc(sourceLabel(s))}</span>
     <b data-rm="${i}" style="cursor:pointer;color:var(--danger)">×</b></div>`).join("");
  $("#srcList").querySelectorAll("[data-rm]").forEach(b =>
    b.onclick = () => { Lr.sources.splice(+b.dataset.rm, 1); renderSources(); });
}
function showLauncher(ctx) {
  setWorkerRange(ctx.cpu_count, ctx.default_workers);
  Lr.native = !!ctx.native;
  $("#launcher").style.display = "block";
  $("#main").style.display = "none";
  if (ctx.known_hash) updateKnownHash(ctx.known_hash);
  // named from the server's own list, so the screen cannot drift from the walk
  const fs = ctx.walked_filesystems || [];
  $("#fsList").innerHTML = fs.length
    ? fs.map(f => `<code>${esc(f)}</code>`).join(", ")
    : "the filesystems the reader supports";
  Lr.recent = ctx.recent || [];
  Lr.recentExpanded = false;
  $("#recentCard").style.display = Lr.recent.length ? "block" : "none";
  renderRecent();
  Lr.logo = ctx.agency_logo || null;
  setSettingsLogoPreview(Lr.logo);
  // New case: start with the saved categories / flags (each only when some are saved)
  const ss = ctx.saved_set || { categories: [], flags: [] };
  Lr.savedSet = ss;
  const nc = (ss.categories || []).length, nf = (ss.flags || []).length;
  $("#optSavedCatsRow").style.display = nc ? "" : "none";
  $("#optSavedFlagsRow").style.display = nf ? "" : "none";
  $("#optSavedCatsN").textContent = `(${nc})`;
  $("#optSavedFlagsN").textContent = `(${nf})`;
  $("#optSavedCatsRow").title = "Adds: " + (ss.categories || []).map(c => `${c.name} ${c.code}`).join(", ");
  $("#optSavedFlagsRow").title = "Adds: " + (ss.flags || []).map(f => f.name).join(", ");
  // never ticked for you: the examiner chooses each time
  $("#optSavedCats").checked = false;
  $("#optSavedFlags").checked = false;
  watchLauncherJob();                  // an import may already be running
}
/* The launcher follows a background import started from its ☰ Menu (a map, reference
   data, a Project VIC hash set). The bars that follow those jobs belong to the case view,
   behind the launcher, so nothing on this screen showed one was running, and Create case
   was refused with "a job is already running". A bar pinned to the bottom of the window
   follows it, above any dialog (the Maps dialog stays open while a map imports), and
   Create waits for it. */
let launcherJobTimer = null, launcherJobShown = false;
function launcherJobBar() {
  let bar = $("#launchJob");
  if (!bar) {
    bar = document.createElement("div");
    bar.id = "launchJob";
    bar.innerHTML = '<span class="txt"></span><div class="track"><i></i></div><span class="pct"></span>';
    document.body.appendChild(bar);
  }
  return bar;
}
async function watchLauncherJob() {
  clearTimeout(launcherJobTimer);
  const bar = launcherJobBar();
  if ($("#launcher").style.display === "none") { bar.style.display = "none"; return; }
  let j = null;
  try { j = await api("/api/job"); } catch (e) { /* try again below */ }
  if (j && j.running) {
    const pct = j.total ? Math.floor(100 * j.done / j.total) : null;
    bar.classList.remove("err");
    bar.classList.toggle("indeterminate", pct === null);
    bar.querySelector("i").style.width = pct === null ? "" : pct + "%";
    bar.querySelector(".txt").textContent = j.message || "Working…";
    bar.querySelector(".pct").textContent = (pct === null ? "" : `${pct}% · `)
      + "Create case waits until this finishes";
    bar.style.display = "flex";
    $("#createGo").disabled = true;
    launcherJobShown = true;
    launcherJobTimer = setTimeout(watchLauncherJob, 800);
  } else if (launcherJobShown) {
    launcherJobShown = false;
    const failed = j && j.stage === "error";
    bar.classList.remove("indeterminate");
    bar.classList.toggle("err", failed);
    bar.querySelector("i").style.width = failed ? "0" : "100%";
    bar.querySelector(".txt").textContent = failed
      ? `Failed: ${j.error || "unknown error"}` : (j && j.message) || "Finished";
    bar.querySelector(".pct").textContent = "";
    $("#createGo").disabled = false;
    launcherJobTimer = setTimeout(() => { bar.style.display = "none"; }, failed ? 10000 : 5000);
  } else if (!j) {
    launcherJobTimer = setTimeout(watchLauncherJob, 1500);
  }
}
const RECENT_SHOWN = 3;
function renderRecent() {
  const rc = Lr.recentExpanded ? Lr.recent : Lr.recent.slice(0, RECENT_SHOWN);
  $("#recentList").innerHTML = rc.map(r => {
    const n = (typeof r.files === "number")
      ? r.files.toLocaleString() + (r.files === 1 ? " file" : " files") : "";
    const bits = [esc(r.path), n, fmtAgo(r.opened)].filter(Boolean).join(" · ");
    return `<button data-path="${esc(r.path)}">${esc(r.name)}<small>${bits}</small></button>`;
  }).join("");
  $("#recentList").querySelectorAll("button").forEach(b =>
    b.onclick = () => openCase(b.dataset.path));
  $("#recentMore").style.display = Lr.recent.length > RECENT_SHOWN ? "" : "none";
  $("#recentMore").textContent = Lr.recentExpanded ? "Show less" : "Show more";
}
$("#recentMore").onclick = () => { Lr.recentExpanded = !Lr.recentExpanded; renderRecent(); };
$("#recentClear").onclick = async () => {
  if (!await askConfirm("Clear the recent-cases list?\n\n"
    + "This only forgets these cases were opened here - nothing on disk is "
    + "deleted, and each case still opens fine from its own folder.")) return;
  await api("/api/recent/clear", { method: "POST" });
  Lr.recent = [];
  Lr.recentExpanded = false;
  $("#recentCard").style.display = "none";
  $("#recentList").innerHTML = "";
};

/* ---------- agency logo: app-wide default, set from ☰ Settings on the
   launcher. It lives in appconfig (not any case) and goes on every case's
   report header unless that case sets its own from its own Export dialog. */
function setSettingsLogoPreview(uri) {
  const prev = $("#logoPrev"), clr = $("#logoClear");
  prev.style.display = clr.style.display = uri ? "" : "none";
  if (uri) prev.src = uri;
}
function openLogoDlg() {
  $("#logoFile").value = "";
  setSettingsLogoPreview(Lr.logo);
  $("#logoDlg").style.display = "block";
}
$("#btnLogoLauncher").onclick = openLogoDlg;

/* ---------- category region: app-wide, chosen on first launch and changed
   from the launcher's ☰ Menu. It decides the locked categories a NEW case is
   created with (regions.py); a case already made keeps its own, since its
   stored codes only mean something under that scheme. */
const Region = { choices: [], current: null, afterIntro: null };
function renderRegionPreview() {
  const r = Region.choices.find(x => x.id === $("#regionSel").value);
  $("#regionCats").innerHTML = r ? r.categories.map(c =>
    `<li><code>${esc(String(c.code))}</code> ${esc(c.name)}${
      c.key ? ` <span class="muted">⌨ ${esc(c.key)}</span>` : ""}</li>`).join("") : "";
}
function openRegionDlg(ctx, firstRun) {
  Region.choices = ctx.region_choices || Region.choices;
  Region.current = ctx.region || null;
  $("#regionSel").innerHTML = Region.choices.map(r =>
    `<option value="${esc(r.id)}">${esc(r.label)}</option>`).join("");
  $("#regionSel").value = Region.current || "US";
  $("#regionFirst").style.display = firstRun ? "" : "none";
  $("#regionCancel").style.display = firstRun ? "none" : "";
  renderRegionPreview();
  $("#regionDlg").style.display = "block";
}
$("#regionSel").onchange = renderRegionPreview;
$("#regionCancel").onclick = () => { $("#regionDlg").style.display = "none"; };
$("#regionSave").onclick = async () => {
  const r = await api("/api/settings", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ region: $("#regionSel").value })
  }).catch(() => ({}));
  // keep the dialog open on a failure, so it is never closed with nothing saved
  if (!r.ok) { toast(r.message || "Could not save the region"); return; }
  Region.current = r.region;
  $("#regionDlg").style.display = "none";
  toast(`New cases will use the ${r.label} categories`);
};
$("#btnRegionLauncher").onclick = () => openRegionDlg({ region: Region.current }, false);
function showRegionWarning(msg) {
  const el = $("#regionWarn");
  if (!el) return;
  el.textContent = msg || "";
  el.style.display = msg ? "" : "none";
}

/* ---------- intro video ----------
   Opens with the launcher until "Don't show this at startup" is ticked, and from
   Watch intro in either menu at any time. The box is saved as soon as it changes,
   in the per-user config (appconfig show_intro), not in any case. */
const Intro = { show: true };
function introOpen() { return $("#introDlg").classList.contains("show"); }
function openIntro(atStartup) {
  document.querySelectorAll(".hdrmenu").forEach(m => m.style.display = "none");
  const v = $("#introVideo");
  $("#introHide").checked = !Intro.show;
  $("#introHint").textContent = "";
  // set on first open only, so a launch that never shows it never loads it
  if (!v.getAttribute("src")) v.src = "/static/intro/gleapp-intro.mp4";
  v.muted = false;
  try { v.currentTime = 0; } catch (e) { /* not loaded yet: it starts at 0 anyway */ }
  $("#introDlg").classList.add("show");
  $("#introClose").focus();
  if (atStartup && matchMedia("(prefers-reduced-motion: reduce)").matches) {
    $("#introHint").textContent = "Press play to watch.";
    return;
  }
  v.play().catch(() => {
    // a webview can refuse to start sound without a click; play it muted instead
    v.muted = true;
    v.play().then(() => {
      $("#introHint").textContent = "Sound is off. Use the speaker button to turn it on.";
    }).catch(() => { $("#introHint").textContent = "Press play to watch."; });
  });
}
function closeIntro() {
  $("#introVideo").pause();
  $("#introDlg").classList.remove("show");
  // first launch: the region question waits for the intro to close
  const next = Region.afterIntro;
  Region.afterIntro = null;
  if (next) next();
}
$("#introClose").onclick = closeIntro;
$("#introDlg").addEventListener("click", e => { if (e.target.id === "introDlg") closeIntro(); });
$("#introVideo").addEventListener("ended", closeIntro);
// a window that cannot play the file (a Linux WebKit without H.264, say) just closes it
$("#introVideo").addEventListener("error", () => { if (introOpen()) closeIntro(); });
$("#introHide").onchange = async () => {
  const show = !$("#introHide").checked;
  try {
    const r = await api("/api/settings", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ show_intro: show })
    });
    if (!r || r.error) throw new Error(r && r.message);
    Intro.show = show;
  } catch (e) {
    $("#introHide").checked = !show;
    toast("Could not save the startup choice");
  }
};
// While it is open, keys belong to it: Escape closes it, and nothing reaches the
// gallery's shortcuts behind it (a number key would otherwise categorize a file).
document.addEventListener("keydown", e => {
  if (!introOpen()) return;
  e.stopPropagation();
  if (e.key === "Escape") { e.preventDefault(); closeIntro(); }
}, true);
$("#btnIntroLauncher").onclick = () => openIntro(false);
$("#btnIntro").onclick = () => openIntro(false);
$("#logoFile").addEventListener("change", e => {
  const f = e.target.files[0];
  if (!f) return;
  if (f.size > 3_000_000) return toast("Logo too large — pick an image under 3 MB");
  const rd = new FileReader();
  rd.onload = async () => {
    Lr.logo = rd.result;
    setSettingsLogoPreview(Lr.logo);
    const r = await api("/api/settings", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ agency_logo: Lr.logo })
    }).catch(() => ({ error: true }));
    if (r.error) return toast(r.message || "Could not save the logo");
    toast("Agency logo saved — used on every case's report unless overridden");
  };
  rd.readAsDataURL(f);
});
$("#logoClear").onclick = async () => {
  Lr.logo = null;
  $("#logoFile").value = "";
  setSettingsLogoPreview(null);
  await api("/api/settings", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ agency_logo: null })
  });
  toast("Agency logo cleared");
};
$("#logoClose").onclick = () => $("#logoDlg").style.display = "none";
$("#logoDlg").addEventListener("click", e => {
  if (e.target.id === "logoDlg") $("#logoDlg").style.display = "none";
});

async function openCase(path) {
  const r = await api("/api/case/open", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path })
  });
  if (r.error) return toast(r.message || "Could not open case");
  location.reload();
}
async function pollJob() {
  let j;
  try { j = await api("/api/job"); }
  catch (e) { setTimeout(pollJob, 800); return; }
  const pct = j.total ? Math.round(100 * j.done / j.total) : (j.running ? 5 : 0);
  $("#jobProg").style.display = "block";
  $("#jobProg").querySelector("i").style.width = pct + "%";
  $("#jobMsg").textContent = j.message || j.stage;
  if (j.stage === "error") {
    $("#jobMsg").textContent = "Error: " + (j.error || "processing failed");
    $("#createGo").disabled = false;
    return;
  }
  // Open the gallery as soon as files exist — the user reviews already-processed
  // files while the rest process, with a live progress bar at the bottom.
  if (j.stage === "process" || j.stage === "done" || j.stage === "carve" || j.stage === "c2pa" ||
      (j.stage === "ingest" && j.done > 0)) {
    $("#jobMsg").textContent = "Opening case…";
    setTimeout(() => location.reload(), 400);
    return;
  }
  setTimeout(pollJob, 500);   // idle / starting / early ingest
}
$("#openBrowse").onclick = async () => { const p = await pick("folder"); if (p) $("#openPath").value = p; };
$("#openBrowseFile").onclick = async () => { const p = await pick("casefile"); if (p) $("#openPath").value = p; };
$("#openGo").onclick = () => $("#openPath").value && openCase($("#openPath").value.trim());
$("#newBrowse").onclick = async () => { const p = await pick("folder"); if (p) $("#newPath").value = p; };
// a job file, a Project VIC case or a C4All report index
const SPEC_RE = /\.(json|xml)$/i;
const ARCHIVE_RE = /\.(zip|tar|tgz|tbz2?|txz|tar\.(gz|bz2|xz))$/i;
async function addSource(p, discover = true) {
  const list = Array.isArray(p) ? p : [p];
  const got = discover ? await evidenceEntries(list) : membersSources(list, null, "only");
  for (const e of got)
    if (!Lr.sources.some(s => s.path === e.path)) Lr.sources.push(e);
  renderSources();
}
$("#addFolder").onclick = async () => addSource(await pick("folder"), false);
$("#addFile").onclick = async () => addSource(await pickMany("ingestfile"));
$("#srcTypeAdd").onclick = () => { addSource($("#srcTypePath").value); $("#srcTypePath").value = ""; };
$("#srcTypePath").addEventListener("keydown", e => {
  if (e.key === "Enter") { addSource($("#srcTypePath").value); $("#srcTypePath").value = ""; }
});
$("#optKf").addEventListener("input", () => $("#kfv").textContent = $("#optKf").value);
$("#optWorkers").addEventListener("input", () => $("#wkv").textContent = $("#optWorkers").value);
// "Files processed at once": up to this machine's logical processors (at most 32),
// starting at the default the server reports (default_workers in pipeline.py)
let defaultWorkers = 4;
function setWorkerRange(cpus, dflt) {
  const max = Math.max(4, Math.min(+cpus || 4, 32));
  defaultWorkers = Math.max(1, Math.min(+dflt || 4, max));
  for (const [range, note, shown] of [["#optWorkers", "#wkCpu", "#wkv"],
                                      ["#aeWorkers", "#aeWkCpu", "#aeWkv"]]) {
    $(range).max = max;
    $(range).value = defaultWorkers;
    $(shown).textContent = defaultWorkers;
    $(note).textContent = cpus ? `(this machine has ${+cpus} logical processors)` : "";
  }
}
$("#createGo").onclick = async () => {
  const path = $("#newPath").value.trim();
  if (!path) { toast("Choose a case folder"); $("#newPath").focus(); return; }
  if (!Lr.sources.length) { toast("Add at least one evidence folder or JSON job"); return; }

  const btn = $("#createGo");
  btn.disabled = true;
  $("#jobProg").style.display = "block";
  $("#jobMsg").textContent = "Creating case…";
  const fail = (m) => { $("#jobMsg").textContent = m; toast(m); btn.disabled = false; };

  const cr = await api("/api/case/create", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      path, name: $("#newName").value.trim(), examiner: $("#newExaminer").value.trim(),
      use_stash: $("#optStash").checked,
      use_categories: $("#optSavedCats").checked,
      use_flags: $("#optSavedFlags").checked
    })
  }).catch(() => ({ error: true, message: "request failed" }));
  if (cr.error) return fail(cr.message || "Could not create case");

  const specs = Lr.sources.filter(s => s.kind === "spec").map(s => s.path);
  // folders and archives both go through parse_source_spec server-side, which
  // detects an archive from its bytes and ingests it as one.
  const folders = Lr.sources.filter(s => s.kind === "folder" || s.kind === "archive" || s.kind === "set")
    .map(sourceBody)
    // every spec file after the first goes as a source of its own (C4P and C4M together)
    .concat(specs.slice(1).map(path => ({ path })));
  $("#jobMsg").textContent = "Starting ingest…";
  const ing = await postIngest({
    spec: specs[0] || null, sources: folders,
    options: { screen: $("#optScreen").checked, keyframes: +$("#optKf").value,
               workers: +$("#optWorkers").value,
               stage: $("#optStage").checked, carve: $("#optCarve").checked,
               c2pa: $("#optC2pa").checked,
               expand_archives: $("#optExpand").checked,
               expand_documents: $("#optDocs").checked }
  });
  if (ing.error) return fail(ing.message || "Ingest failed");
  pollJob();
};

/* ---------- encrypted disk images ---------- */
// An encrypted image (an Apple disk image, an encrypted AFF, or an E01, SMART or raw
// set FTK Imager encrypted with AD encryption) opens with its password, or, when it is
// sealed to a certificate, with that certificate's private key; a BitLocker volume in
// an image opens with its password, recovery password or startup key, an encrypted
// APFS volume with its password or personal recovery key, and a LUKS container with
// its passphrase. The server holds them in
// memory for this session only, and nothing here keeps them. A password is asked for
// in a field that hides what is typed, not with prompt(). A key file is named by its
// path on this machine, which the server reads.
//
// ``n`` is what the server says is locked: its ``name``, ``needs`` ("password",
// "private key", "bitlocker", "apfs" or "luks", with the volume's ``volume`` label when known)
// and ``wrong``. Resolves to {password}, {private_key}, {secret} or {key_file}, to
// "skip" for a volume left locked, or to null.
function askKey(n) {
  return new Promise(resolve => {
    const bl = n.needs === "bitlocker", ap = n.needs === "apfs", pk = n.needs === "private key";
    const lu = n.needs === "luks";
    const vol = bl || ap || lu;
    const kind = ap ? "encrypted APFS volume" : lu ? "LUKS container" : "BitLocker volume";
    const article = ap ? "an" : "a";
    const who = vol
      ? (n.volume ? `the ${kind} ${lu ? "in " : ""}<b>${esc(n.volume)}</b> of <b>${esc(n.name)}</b>`
                  : `${article} ${kind} in <b>${esc(n.name)}</b>`)
      : `<b>${esc(n.name)}</b>`;
    let lead;
    if (n.wrong) lead = pk ? `That key does not open ${who}.` : vol ? `That does not open ${who}.`
                           : `That password does not open ${who}.`;
    else lead = vol ? `${who.charAt(0).toUpperCase()}${who.slice(1)} is locked.`
              : pk ? `${who} is sealed to a certificate.` : `${who} is encrypted.`;
    const fileRow = (label, kind) => `<div style="margin-top:8px">${label}</div>
      <div style="display:flex;gap:6px"><input type="text" data-file autocomplete="off" spellcheck="false"
        style="flex:1;box-sizing:border-box">${Lr.native ? `<button type="button" data-browse="${kind}">Browse…</button>` : ""}</div>`;
    let fields;
    if (pk) fields = fileRow("The path of its private key file (RSA, unencrypted, PEM or DER):", "privatekey");
    else if (bl) fields = `<div>Its password or recovery password:</div>
      <input type="password" data-secret autocomplete="off" style="width:100%;box-sizing:border-box">`
      + fileRow("or the path of its startup key (.BEK) file:", "bitlockerkey");
    else if (ap) fields = `<div>Its password or personal recovery key:</div>
      <input type="password" data-secret autocomplete="off" style="width:100%;box-sizing:border-box">`;
    else if (lu) fields = `<div>Its passphrase:</div>
      <input type="password" data-secret autocomplete="off" style="width:100%;box-sizing:border-box">`;
    else fields = `<div>Its password:</div>
      <input type="password" data-secret autocomplete="off" style="width:100%;box-sizing:border-box">`;
    const wrap = document.createElement("div");
    wrap.style.cssText = "position:fixed;inset:0;z-index:10000;display:flex;"
      + "align-items:center;justify-content:center;background:rgba(0,0,0,.45)";
    wrap.innerHTML = `<form style="background:var(--panel);color:var(--fg);border:1px solid var(--line);
        border-radius:8px;padding:16px 18px;min-width:360px;max-width:90vw">
      <div style="margin-bottom:8px">${lead}</div>${fields}
      ${vol && n.note ? `<div style="margin-top:8px;font-size:12px;opacity:.8">${esc(n.note)}</div>` : ""}
      <div style="margin-top:12px;text-align:right">
        <button type="button" data-cancel>Cancel</button>
        ${vol ? `<button type="button" data-skip title="Read the rest of the image and leave this volume locked">Leave it locked</button>` : ""}
        <button type="submit">Open</button></div>
    </form>`;
    const secret = wrap.querySelector("[data-secret]"), file = wrap.querySelector("[data-file]");
    const done = v => { wrap.remove(); resolve(v); };
    wrap.querySelector("form").onsubmit = e => {
      e.preventDefault();
      if (pk) return done({ private_key: file.value });
      if (ap || lu) return done({ secret: secret.value });
      if (!bl) return done({ password: secret.value });
      return done(secret.value ? { secret: secret.value } : { key_file: file.value });
    };
    wrap.querySelector("[data-cancel]").onclick = () => done(null);
    const skip = wrap.querySelector("[data-skip]");
    if (skip) skip.onclick = () => done("skip");
    wrap.querySelectorAll("[data-browse]").forEach(b => b.onclick = async () => {
      const p = await pick(b.dataset.browse);
      if (p) file.value = p;
    });
    document.body.appendChild(wrap);
    (secret || file).focus();
  });
}

// POST /api/case/ingest; when the server names encrypted images, or BitLocker volumes,
// encrypted APFS volumes or LUKS containers in images, it cannot open yet, ask for
// each one and post
// again with what was given.
async function postIngest(body) {
  const passwords = {}, private_keys = {}, bitlocker = {}, bitlocker_skip = [];
  const apfs = {}, apfs_skip = [], luks = {}, luks_skip = [];
  const heic = await api("/api/heic").catch(() => ({}));
  if (heic.install && !await askConfirm("This computer cannot decode HEVC. " + heic.install
      + "\n\nOK starts without it."))
    return { error: true, message: "Not started" };
  for (;;) {
    const r = await api("/api/case/ingest", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...body, passwords, private_keys, bitlocker, bitlocker_skip,
                             apfs, apfs_skip, luks, luks_skip })
    }).catch(() => ({ error: true, message: "request failed" }));
    if (!r.needs_password) return r;
    for (const n of r.needs_password) {
      const got = await askKey(n);
      if (got === null) {
        const what = n.needs === "bitlocker" ? "a BitLocker key"
          : n.needs === "apfs" ? "an APFS volume's password"
          : n.needs === "luks" ? "a LUKS container's passphrase"
          : n.needs === "private key" ? "its private key" : "its password";
        return { error: true, message: `${n.name} needs ${what}` };
      }
      if (n.needs === "bitlocker") {
        if (got === "skip") bitlocker_skip.push(n.path); else bitlocker[n.path] = got;
      } else if (n.needs === "apfs") {
        if (got === "skip") apfs_skip.push(n.path); else apfs[n.path] = got;
      } else if (n.needs === "luks") {
        if (got === "skip") luks_skip.push(n.path); else luks[n.path] = got;
      } else if (n.needs === "private key") private_keys[n.path] = got.private_key;
      else passwords[n.path] = got.password;
    }
  }
}

/* ---------- extraction zips read on demand ---------- */
// A case built from an extraction zip or a disk image without copying the media
// out depends on that file staying where the case recorded it. When it is missing or has changed,
// say so at the top of the gallery and offer to relink it; the server accepts a
// new location only if it holds every registered file with the same size and CRC.
// The sidebar's Source section lists every extraction zip the case was built from,
// with its mode, and offers the conversion each way: "Copy into case" runs the stage
// job (the live bottom bar follows it), "Drop copies" deletes the copies and goes back
// to reading the zip, which the server refuses unless the zip still holds every file.
function renderSourcePanel(list) {
  const el = $("#srcInfo");
  if (!el) return;
  list = list || [];
  if (!list.length) { el.innerHTML = ""; return; }
  // collapsible like the sections below it: closed when the case opens, and left as
  // the examiner set it when the list is drawn again
  const open = !!$("#srcFold")?.open;
  el.innerHTML = `<details class="fsec" id="srcFold"${open ? " open" : ""}>`
    + `<summary>Source storage (${list.length})</summary><div class="fbody">`
    + list.map(s => {
    const ok = s.status === "ok";
    const state = ok ? "" : ` <span style="color:#c98a2b" title="${esc(s.path)}">(${esc(s.status)})</span>`;
    const image = s.format === "ewf" || s.format === "raw";
    const mode = s.mode === "staged" ? "copied into the case"
      : (image ? "read from the acquisition" : "read from the archive");
    // How the rows were recovered, counted from what the ingest recorded rather
    // than guessed from the format: an acquisition whose filesystems can be read
    // is walked, and carving one is a separate thing to ask for, so a source can
    // hold both kinds of row. Only an acquisition can hold either.
    const walked = s.walked || 0, cut = s.carved || 0, rec = s.recovered || 0;
    const how = [];
    if (walked) how.push(`<span class="muted" title="Read out of a filesystem in`
      + ` the acquisition, so each file keeps the name, path and any timestamps the`
      + ` filesystem recorded.">· ${walked.toLocaleString()} walked</span>`);
    if (cut) how.push(`<span class="muted" title="Recovered by signature from bytes`
      + ` no file claims. A carved file has no name, path or timestamp of its own;`
      + ` the name is the offset it was found at, and the date columns are empty.">`
      + `· ${cut.toLocaleString()} carved</span>`);
    if (rec) how.push(`<span class="muted" title="Recovered from a deleted record that`
      + ` still named the file (NTFS MFT, or a FAT32 or exFAT directory entry), so it`
      + ` keeps its name. NTFS keeps the dates as recorded; FAT and exFAT store a`
      + ` zone-less wall clock, kept as text. Reaches a resident NTFS file, which`
      + ` carving cannot.">· ${rec.toLocaleString()} recovered</span>`);
    const origin = how.length ? " " + how.join(" ") : "";
    // Which volumes the acquisition held and what each was read as, and above
    // all the ones that could not be read: an examiner has to be able to see
    // that part of the disk was not examined, rather than infer it from a count.
    let vols = "";
    try {
      const list = s.volumes ? JSON.parse(s.volumes) : [];
      if (list.length) {
        vols = `<div class="muted" style="font-size:11px;margin-top:2px">read as `
          + list.map(v => `<b>${esc(v.kind)}</b>${v.label ? " " + esc(v.label) : ""}`
                          + ` (${_snapBytes(v.size || 0)})`).join(", ") + `</div>`;
      }
      const bad = s.volumes_not_read ? JSON.parse(s.volumes_not_read) : [];
      if (bad.length) {
        vols += `<div style="font-size:11px;margin-top:2px;color:var(--danger)"`
          + ` title="These volumes were found in the acquisition and could not be`
          + ` opened, so nothing in them was registered.">not read: `
          + bad.map(esc).join("; ") + `</div>`;
      }
      // A volume the partition table describes past the end of the image: the
      // shape of a split set missing its later segments, or a truncated image.
      // What the walk could read is registered; the rest of the volume is not here.
      const short = s.volumes_short ? JSON.parse(s.volumes_short) : [];
      if (short.length) {
        vols += `<div style="font-size:11px;margin-top:2px;color:var(--danger)"`
          + ` title="The partition table describes these volumes as larger than the`
          + ` image holds. A split set with segments missing, or a truncated image,`
          + ` looks like this. Only the part that is here was walked.">not all here: `
          + short.map(v => `${esc(v.label)} (${_snapBytes(v.missing || 0)} of`
                        + ` ${_snapBytes(v.size || 0)} past the end of the image)`).join("; ")
          + `</div>`;
      }
      // Chunks of the acquisition the walk read with zeros where their stored data
      // ran out (ewfprobe's padded_chunks): a file read from them can hold zeros.
      const padded = s.padded_chunks || [];
      if (padded.length) {
        vols += `<div style="font-size:11px;margin-top:2px;color:var(--danger)"`
          + ` title="The acquisition stores less data for these chunks than the bytes`
          + ` they cover, so the reader read zeros in place of the rest. Only the chunks`
          + ` the walk read are known.">read with zeros: `
          + padded.map(esc).join("; ") + `</div>`;
      }
      // Chunks of the acquisition the walk read that failed their stored checksum.
      const badChunks = s.checksum_chunks || [];
      if (badChunks.length) {
        vols += `<div style="font-size:11px;margin-top:2px;color:var(--danger)"`
          + ` title="These chunks do not match the checksum the acquisition stores for`
          + ` them. Only the chunks the walk read are known.">failed checksum: `
          + badChunks.map(esc).join("; ") + `</div>`;
      }
      // The member images of a RAID set, every one, each with its own state and
      // whether it was found beside the image picked, then what the reader
      // assembled from them, in its own words.
      const members = s.members || [];
      if (members.length) {
        vols += `<div class="muted" style="font-size:11px;margin-top:2px">read from `
          + `${members.length} member image${members.length === 1 ? "" : "s"}: ` + members.map(m =>
            `<span title="${esc(m.path)}">${esc(m.path.split(/[\\/]/).filter(Boolean).pop())}`
            + `${m.found ? " (found beside the image picked)" : ""}`
            + `${m.status && m.status !== "ok" ? ` <b style="color:#c98a2b">${esc(m.status)}</b>` : ""}</span>`)
            .join(", ") + `</div>`;
        if ((s.set_notes || []).length)
          vols += `<div class="muted" style="font-size:11px;margin-top:2px">`
            + s.set_notes.map(esc).join("; ") + `</div>`;
        if ((s.raid || []).length)
          vols += `<details style="font-size:11px;margin-top:2px"><summary class="muted">RAID`
            + ` assembly</summary><pre style="white-space:pre-wrap;margin:2px 0">`
            + esc(s.raid.join("\n")) + `</pre></details>`;
      }
      // A search for the other member images of a RAID set, and what the examiner
      // chose: recorded in the case, so it is shown whatever was picked
      const said = (s.discovery_lines || []).concat((s.members || []).length ? [] : (s.set_notes || []))
        .concat(s.volume_notes || []);
      if (said.length)
        vols += `<div class="muted" style="font-size:11px;margin-top:2px">`
          + said.map(esc).join(" ") + `</div>`;
      // A cloud provider's online-only placeholders: the volume names them and
      // holds none of their content, so each is a row with no copy and no hash.
      // Said here so an examiner does not read those rows as files that failed.
      const held = Number(s.placeholders || 0);
      if (held) {
        vols += `<div class="muted" style="font-size:11px;margin-top:2px"`
          + ` title="An online-only file of a cloud provider (OneDrive Files On-Demand,`
          + ` for one) keeps its name, size and dates on the volume and none of its`
          + ` content. Each is listed with no copy, no hash and no thumbnail.">`
          + `${held.toLocaleString()} online-only cloud placeholder${held === 1 ? "" : "s"}:`
          + ` listed, content not in the image</div>`;
      }
    } catch (e) { vols = ""; }
    // a compressed tar cannot be read on demand, so its copies cannot be dropped
    const fixed = s.format === "tar-compressed";
    const btn = s.mode === "staged"
      ? `<button class="btn sm" data-unstage="${esc(s.name)}"${ok && !fixed ? "" : " disabled"}
           title="${fixed ? "A compressed tar cannot be read on demand, so the copies stay."
             : "Delete the copies and read from the archive on demand again. Refused unless the archive still holds every registered file."}">Drop copies</button>`
      : `<button class="btn sm" data-stage="${esc(s.name)}"${ok ? "" : " disabled"}
           title="Copy every registered file out of the archive into the case, so the case no longer needs it.">Copy into case</button>`;
    return `<div style="margin:3px 0"><details class="srcd">
      <summary><b title="${esc(s.path)}">${esc(s.name)}</b>
        <span class="muted">· ${(s.files || 0).toLocaleString()} files · ${mode}</span>${state}</summary>
      <div class="srcd-body">${origin}${vols}</div>
      </details><div style="margin-top:2px">${btn}</div></div>`;
  }).join("") + "</div></details>";
  const post = (url, body) => api(url, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body)
  }).catch(() => ({ error: true, message: "request failed" }));
  el.querySelectorAll("[data-stage]").forEach(b => b.onclick = async () => {
    const name = b.dataset.stage;
    const r = await post("/api/source/stage", { name });
    if (r.error) { toast(r.message || "Could not start the copy"); return; }
    toast(`Copying ${name} into the case…`);
    liveTick = 0; liveJob();                       // the bottom bar follows the job
  });
  el.querySelectorAll("[data-unstage]").forEach(b => b.onclick = async () => {
    const name = b.dataset.unstage;
    if (!await askConfirm(`Delete the copies of ${name} from the case and read from the archive on demand?\n\n`
      + "The archive must still hold every registered file, or this is refused.")) return;
    const r = await post("/api/source/unstage", { name });
    if (r.error) { toast(r.message || "Refused"); return; }
    toast(`${(r.removed || 0).toLocaleString()} copies removed; ${name} is read from the archive again`);
    try { showSourceStatus((await api("/api/context")).archive_sources); } catch (e) {}
  });
}

/* ---------- Carving section (disk images only: E01 or raw) ---------- */
// The Content Credentials section: how many pictures and videos have been read and
// what was found, and the button that reads the rest (or all of them again).
function updateC2paInfo(c) {
  const el = $("#c2paStatus"), b = $("#btnC2pa");
  if (!el || !c) return;
  const n = (x) => (x || 0).toLocaleString();
  const read = (c.media || 0) - (c.unread || 0);
  el.innerHTML = !c.media ? "No pictures or videos in the case."
    : !read ? `Not read for any of the ${n(c.media)} pictures and videos.`
    : `${n(read)} of ${n(c.media)} read · ${n(c.c2pa)} C2PA · ${n(c.xmp)} XMP only`
      + ` · ${n(c.none)} none · ${n(c.unsettled)} not settled`
      + (c.ai_yes ? ` · <b>${n(c.ai_yes)} AI declared</b>` : "");
  b.textContent = c.unread ? `Read Content Credentials (${n(c.unread)} not read)`
    : "Read Content Credentials again";
  b.disabled = !c.media;
  b.dataset.reread = c.unread ? "" : "1";
}
$("#btnC2pa").onclick = async () => {
  const reread = $("#btnC2pa").dataset.reread === "1";
  if (!await askConfirm((reread ? "Read every picture and video again" : "Read the pictures and videos not read yet")
    + " for Content Credentials (C2PA) and an IPTC digital source type?\n\n"
    + "Nothing is verified: a signer is as the file states, and an AI reading is a "
    + "declaration, not a finding.")) return;
  const r = await api("/api/c2pa", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reread }),
  }).catch(() => ({ error: true, message: "request failed" }));
  if (r.error) { toast(r.message || "Could not start reading Content Credentials"); return; }
  toast("Reading Content Credentials. The bar at the bottom follows it.");
  liveTick = 0; liveJob();
};

function renderCarveSection(list) {
  const sec = document.querySelector('.fsec[data-sec="carve"]');
  const ewf = (list || []).filter(s => s.format === "ewf" || s.format === "raw");
  if (sec) sec.hidden = !ewf.length;
  const el = $("#carveList");
  if (!el) return;
  el.innerHTML = ewf.map(s => {
    const ok = s.status === "ok";
    // /api/context already splits this source's rows by origin; report all three
    // it can carry, so a deleted-record recovery is visible here and not only in
    // the filter.
    const walked = s.walked || 0, cut = s.carved || 0, back = s.recovered || 0;
    return `<div style="margin:5px 0">
      <b title="${esc(s.path)}">${esc(s.name)}</b>
      <span class="muted">· ${walked.toLocaleString()} walked${back ? ` · ${back.toLocaleString()} recovered from deleted records` : ""}${cut ? ` · ${cut.toLocaleString()} carved` : ""}</span>
      <div style="margin-top:2px"><button class="btn sm" data-carve="${esc(s.name)}"${ok ? "" : " disabled"}
        title="Scan the space no volume claims for deleted images and video. A carved file has no name, path or date of its own. Runs the whole free area${cut ? "; offsets already carved are skipped" : ""}.">${cut ? "Carve again" : "Carve for deleted media"}</button></div>
    </div>`;
  }).join("");
  el.querySelectorAll("[data-carve]").forEach(b => b.onclick = async () => {
    const name = b.dataset.carve;
    if (!await askConfirm(`Carve ${name} for deleted media?\n\n`
      + "This scans the whole of the space no volume claims for image and video "
      + "signatures, then processes what it finds. It can take a while on a large "
      + "acquisition. Carved files have no name, path or date of their own.")) return;
    const r = await api("/api/source/carve", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    }).catch(() => ({ error: true, message: "request failed" }));
    if (r.error) { toast(r.message || "Could not start carving"); return; }
    toast(`Carving ${name} — the bar at the bottom follows it`);
    liveTick = 0; liveJob();
  });
}

function showSourceStatus(list) {
  renderSourcePanel(list);
  renderCarveSection(list);
  const bad = (list || []).filter(s => s.status !== "ok");
  let el = $("#srcBanner");
  if (!bad.length) { if (el) el.remove(); return; }
  if (!el) {
    el = document.createElement("div");
    el.id = "srcBanner";
    el.style.cssText = "margin:6px 12px;padding:8px 12px;border:1px solid #c98a2b;"
      + "border-radius:6px;background:rgba(201,138,43,.12);font-size:13px";
    $("#main").prepend(el);
  }
  el.innerHTML = bad.map(s => {
    const note = s.mode === "reference"
      ? "Full-size viewing and export need it; thumbnails, hashes and categories still work."
      : "The case holds its own copies, so nothing is lost.";
    const again = s.relink_if_moved
      ? " If it was moved, use Relink. Adding it again makes a second source and lists its files twice."
      : "";
    if (s.status === "locked") {
      const what = s.locked_by === "BitLocker"
        ? "holds BitLocker volumes, and nothing that opens them has been given this session"
        : s.locked_by === "APFS"
          ? "holds encrypted APFS volumes, and nothing that opens them has been given this session"
        : s.locked_by === "LUKS"
          ? "holds LUKS containers, and no passphrase that opens them has been given this session"
        : s.locked_by === "private key"
          ? "is an encrypted disk image sealed to a certificate, and its private key has not been given this session"
          : "is an encrypted disk image and its password has not been given this session";
      return `<div style="margin:2px 0"><b>${esc(s.name)}</b> ${what}. ${note}
        <button data-unlock="${esc(s.name)}" data-by="${esc(s.locked_by || "password")}"
          style="margin-left:8px">Unlock…</button></div>`;
    }
    const what = s.status === "missing"
      ? "was not found at" : "has a different size or date than the case recorded, at";
    if ((s.members || []).length) {
      // every member image, with its own state: the set is one source and any
      // member gone or changed stops it
      const bad = s.members.filter(m => m.status !== "ok");
      return `<div style="margin:2px 0"><b>${esc(s.name)}</b> is read from ${s.members.length}`
        + ` member image${s.members.length === 1 ? "" : "s"}, and ${bad.length} of them ${bad.length === 1 ? "is" : "are"} not as the`
        + ` case recorded: ` + bad.map(m => `<code>${esc(m.path)}</code> (${esc(m.status)})`).join(", ")
        + `. ${note}${again} <button data-relink="${esc(s.name)}" data-set="1" style="margin-left:8px">Relink…</button></div>`;
    }
    return `<div style="margin:2px 0"><b>${esc(s.name)}</b> ${what} <code>${esc(s.path)}</code>. ${note}${again}
      <button data-relink="${esc(s.name)}" style="margin-left:8px">Relink…</button></div>`;
  }).join("");
  el.querySelectorAll("[data-unlock]").forEach(b => b.onclick = async () => {
    const name = b.dataset.unlock;
    const needs = { BitLocker: "bitlocker", APFS: "apfs", LUKS: "luks", "private key": "private key" }[b.dataset.by] || "password";
    for (let wrong = false; ; wrong = true) {
      const got = await askKey({ name, needs, wrong });
      if (got === null || got === "skip") return;
      const r = await api("/api/source/unlock", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(needs === "bitlocker" ? { name, bitlocker: got }
          : needs === "apfs" ? { name, apfs: got }
          : needs === "luks" ? { name, luks: got } : { name, ...got })
      }).catch(() => ({ error: true, message: "request failed" }));
      if (r.error) { toast(r.message || "Unlock failed"); return; }
      if (r.ok) break;
    }
    toast(`${name} is open for this session`);
    try { showSourceStatus((await api("/api/context")).archive_sources); } catch (e) {}
  });
  el.querySelectorAll("[data-relink]").forEach(b => b.onclick = async () => {
    const name = b.dataset.relink;
    const set = !!b.dataset.set;
    let body;
    if (set) {
      // every member image, or one of them with the others beside it under the
      // names the case recorded; each is matched by its size and its own hash
      const ps = await pickMany("archive", `Where are ${name}'s member images now? Full path to one of them (the others beside it under the same names):`);
      if (!ps || !ps.length) return;
      body = ps.length > 1 ? { name, paths: ps } : { name, path: ps[0] };
    } else {
      let p = Lr.native ? await pick("archive") : null;
      if (!p) p = await askText(`Where is ${name} now? Full path to the archive:`);
      if (!p) return;
      body = { name, path: p };
    }
    const r = await api("/api/source/relink", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    }).catch(() => ({ error: true, message: "request failed" }));
    if (r.error) { toast(r.message || "Relink refused"); return; }
    toast(`${name} relinked`);
    try { showSourceStatus((await api("/api/context")).archive_sources); } catch (e) {}
  });
}

/* ---------- folder and Project VIC sources ---------- */
// A folder ingest or a Project VIC import records each file's full path, so moving
// that folder leaves full-size viewing and export with nothing to open. The top bar
// carries "Reattach to source" whenever the case has such a source, amber with a
// banner under it while one is unattached; the status is re-checked every minute,
// so a folder that goes away while the case is open is flagged too. The server
// accepts a new folder only if it holds every file at the same relative path with
// the same size and MD5; it runs as a job.
let folderSources = [];
function showFolderStatus(list) {
  folderSources = Array.isArray(list) ? list : [];
  const bad = folderSources.filter(s => s.status !== "ok");
  const btn = $("#btnReattach");
  if (btn) {
    btn.style.display = folderSources.length ? "" : "none";
    btn.textContent = bad.length ? "⚠ Reattach to source…" : "Reattach to source…";
    btn.style.borderColor = bad.length ? "#c98a2b" : "";
    btn.style.color = bad.length ? "#c98a2b" : "";
    btn.title = bad.length
      ? bad.map(s => `${s.name} is unattached: its files were not found in ${s.root || "their folder"}`).join("\n")
      : "Point this case at the folder its evidence was moved to";
  }
  let el = $("#folderBanner");
  if (!bad.length) { if (el) el.remove(); return; }
  if (!el) {
    el = document.createElement("div");
    el.id = "folderBanner";
    el.style.cssText = "margin:6px 12px;padding:8px 12px;border:1px solid #c98a2b;"
      + "border-radius:6px;background:rgba(201,138,43,.12);font-size:13px";
    $("#main").prepend(el);
  }
  // the last folder only, with the full path on hover, to keep the banner to one line
  const short = root => root ? "…\\" + root.split(/[\\/]/).filter(Boolean).pop() : "its folder";
  el.innerHTML = bad.map(s => `<div style="margin:2px 0">⚠ <b>${esc(s.name)}</b> is unattached.
    Files not found in <code title="${esc(s.root || "")}">${esc(short(s.root))}</code>.
    <button data-frelink="${esc(s.name)}" style="margin-left:8px">Reattach to source…</button></div>`).join("");
  el.querySelectorAll("[data-frelink]").forEach(b => b.onclick = () => reattachSource(b.dataset.frelink));
}
async function reattachSource(name) {
  if (!name) {
    const bad = folderSources.filter(s => s.status !== "ok");
    const pool = bad.length ? bad : folderSources;
    if (pool.length === 1) name = pool[0].name;
    else {
      name = await askText("Reattach which source?\n\n" + pool.map(s => s.name).join("\n"), pool[0].name);
      if (!name) return;
    }
  }
  // pick() asks for a typed path itself when there is no file dialog; a cancel is null
  const p = await pick("folder", `Where is the ${name} folder now? Full path to the folder:`);
  if (!p) return;
  const r = await api("/api/source/relink-folder", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, path: p })
  }).catch(() => ({ error: true, message: "request failed" }));
  if (r.error) { toast(r.message || "Reattach refused"); return; }
  toast(`Checking every ${name} file in the new folder…`);
  liveTick = 0; liveJob();                       // the bottom bar follows the job
}
$("#btnReattach").onclick = () => reattachSource();
setInterval(async () => {
  if (!folderSources.length) return;
  try { showFolderStatus(await api("/api/source/folder-status")); } catch (e) {}
}, 60000);

/* ---------- offline maps ---------- */
// GLEAPP ships no map data and the page requests none from anywhere: the examiner
// imports a basemap file (Maps), the server hands the gallery a style whose every URL
// is local, MapLibre draws it, and the case records which file its maps were drawn on.
let mapProto = false, detailMap = null, viewMap = null, mapUsedFor = "";
function mapsAvailable() { return !!(window.maplibregl && window.pmtiles); }
function mapsInit() {
  if (mapProto || !mapsAvailable()) return;
  maplibregl.addProtocol("pmtiles", new pmtiles.Protocol().tile);
  mapProto = true;
}
async function mapStyle() {
  const s = await api("/api/basemaps/style?flavor=dark").catch(() => null);
  if (!s || s.error) return null;
  // MapLibre validates the sprite and glyph URLs as absolute; the server hands out
  // local paths on purpose, so the page's own origin is prefixed here and nowhere else.
  for (const k of ["sprite", "glyphs"]) {
    if (typeof s[k] === "string" && s[k].startsWith("/")) s[k] = location.origin + s[k];
  }
  return s;
}
async function noteBasemapUsed(style) {
  const key = (style && style.name) || "";
  if (!key || mapUsedFor === key) return;
  mapUsedFor = key;
  try { await save("/api/basemaps/used", {}); } catch (e) {}
}
function makeMap(container, style, opts = {}) {
  mapsInit();
  const m = new maplibregl.Map({ container, style, attributionControl: { compact: false }, ...opts });
  m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
  return m;
}
async function renderDetailMap(f) {
  const wrap = $("#detMapWrap"), box = $("#detMap");
  if (detailMap) { detailMap.remove(); detailMap = null; }
  if (!box || !wrap) return;
  if (f.gps_lat == null || !state.basemap || !mapsAvailable()) { wrap.style.display = "none"; return; }
  const style = await mapStyle();
  if (!style) { wrap.style.display = "none"; return; }
  wrap.style.display = "";
  detailMap = makeMap(box, style, { center: [f.gps_lon, f.gps_lat], zoom: 14 });
  new maplibregl.Marker({ color: "#e74c3c" }).setLngLat([f.gps_lon, f.gps_lat]).addTo(detailMap);
  detailMap.on("load", () => noteBasemapUsed(style));
}
// The details-pane map (above) is a fixed 220px preview, same idea as the image
// preview's "View full size": this reopens it centered on the same point in the
// existing full-screen map dialog, just without the multi-file marker layer.
async function openSingleMapView(f) {
  if (f.gps_lat == null) return;
  if (!state.basemap) { toast("Import a basemap first"); openMapsDlg(); return; }
  const style = await mapStyle();
  if (!style) { toast("The active basemap could not be loaded"); return; }
  const nm = (f.orig_name || f.rel_path || f.path || "").split(/[\\/]/).pop() || `file #${f.id}`;
  $("#mapViewInfo").textContent = nm;
  $("#mapView").style.display = "block";
  if (viewMap) { viewMap.remove(); viewMap = null; }
  viewMap = makeMap("mapViewMap", style, { center: [f.gps_lon, f.gps_lat], zoom: 15 });
  viewMap.on("load", () => {
    noteBasemapUsed(style);
    new maplibregl.Marker({ color: "#e74c3c" }).setLngLat([f.gps_lon, f.gps_lat]).addTo(viewMap);
  });
}
async function openMapView() {
  if (!state.basemap) { toast("Import a basemap first"); openMapsDlg(); return; }
  const style = await mapStyle();
  if (!style) { toast("The active basemap could not be loaded"); return; }
  const p = new URLSearchParams(filterParams());
  p.set("has_gps", "1"); p.set("limit", "5000"); p.set("offset", "0");
  const d = await api("/api/files?" + p.toString());
  const feats = (d.files || []).filter(x => x.gps_lat != null).map(x => ({
    type: "Feature", geometry: { type: "Point", coordinates: [x.gps_lon, x.gps_lat] },
    properties: { id: x.id, thumb: x.thumb || "", name: x.orig_name || x.rel_path || "" } }));
  // The points open a thumbnail and a Details button, and the only cue on the map
  // itself was the cursor changing over one, so the header says so.
  $("#mapViewInfo").textContent = `${feats.length.toLocaleString()} geolocated file(s) in the current filter`
    + (d.total > feats.length ? ` (showing the first ${feats.length.toLocaleString()} of ${d.total.toLocaleString()})` : "")
    + (feats.length ? " · click a point for its thumbnail and details" : "");
  $("#mapsDlg").style.display = "none";
  $("#mapView").style.display = "block";
  if (viewMap) { viewMap.remove(); viewMap = null; }
  viewMap = makeMap("mapViewMap", style, { center: [0, 20], zoom: 1 });
  viewMap.on("load", () => {
    noteBasemapUsed(style);
    viewMap.addSource("files", { type: "geojson", data: { type: "FeatureCollection", features: feats } });
    viewMap.addLayer({ id: "files-halo", type: "circle", source: "files",
      paint: { "circle-radius": 9, "circle-color": "#ffffff", "circle-opacity": 0.55 } });
    viewMap.addLayer({ id: "files", type: "circle", source: "files",
      paint: { "circle-radius": 6, "circle-color": "#e74c3c", "circle-stroke-color": "#ffffff", "circle-stroke-width": 1 } });
    if (feats.length) {
      const b = new maplibregl.LngLatBounds(feats[0].geometry.coordinates, feats[0].geometry.coordinates);
      feats.forEach(x => b.extend(x.geometry.coordinates));
      viewMap.fitBounds(b, { padding: 60, maxZoom: 15, duration: 0 });
    }
    viewMap.on("click", "files", e => {
      const pr = e.features[0].properties;
      const html = `${pr.thumb ? `<img src="/thumb/${esc(pr.thumb)}" data-open="${pr.id}">` : ""}`
        + `<div>${esc(pr.name)}</div><button class="btn sm" data-open="${pr.id}">Details</button>`;
      const pop = new maplibregl.Popup({ maxWidth: "220px" })
        .setLngLat(e.features[0].geometry.coordinates).setHTML(html).addTo(viewMap);
      pop.getElement().querySelectorAll("[data-open]").forEach(el => el.onclick = () => {
        closeMapView(); toggleMeta(true); showMeta(+el.dataset.open);
      });
    });
    viewMap.on("mouseenter", "files", () => { viewMap.getCanvas().style.cursor = "pointer"; });
    viewMap.on("mouseleave", "files", () => { viewMap.getCanvas().style.cursor = ""; });
  });
}
function closeMapView() {
  $("#mapView").style.display = "none";
  if (viewMap) { viewMap.remove(); viewMap = null; }
}
async function refreshMapsList() {
  const box = $("#mapsList");
  box.textContent = "Loading…";
  const d = await api("/api/basemaps").catch(() => ({ active: null, basemaps: [] }));
  state.basemap = d.active || null;
  // "Show on map" needs an open case's geolocated files — Maps is otherwise
  // reachable pre-case (from the launcher) to import/manage basemaps only
  $("#mapsShow").disabled = !d.active || $("#launcher").style.display === "block";
  if (!d.basemaps.length) {
    box.innerHTML = `<div class="muted" style="font-size:12px">No basemap imported yet.</div>`;
    return;
  }
  box.innerHTML = d.basemaps.map(b => `<div class="bmrow">
    <input type="radio" name="bmActive" value="${esc(b.name)}" ${b.active ? "checked" : ""} title="Use this basemap">
    <div class="nm"><b>${esc(b.name)}</b> <span class="muted">· ${esc(b.format)} · zoom ${b.min_zoom} to ${b.max_zoom} · ${_snapBytes(b.size)}${b.present ? "" : " · <span style='color:var(--danger)'>file missing</span>"}</span><br><code>sha256 ${esc(b.sha256)}</code>${b.attribution ? `<br><span class="muted">${esc(b.attribution)}</span>` : ""}</div>
    <button class="btn sm" data-rm="${esc(b.name)}">Remove</button></div>`).join("");
  box.querySelectorAll("input[name=bmActive]").forEach(r => r.onchange = async () => {
    await save("/api/basemaps/active", { name: r.value });
    refreshMapsList();
  });
  box.querySelectorAll("[data-rm]").forEach(b => b.onclick = async () => {
    if (!await askConfirm(`Remove basemap ${b.dataset.rm}?\n\nThe imported copy is deleted; your original file is untouched.`)) return;
    const r = await save("/api/basemaps/remove", { name: b.dataset.rm });
    if (r.error) return toast(r.message || "Could not remove");
    refreshMapsList();
  });
}
async function importBasemap() {
  const p = await pick("basemap");
  if (!p) return;
  const r = await save("/api/basemaps/import", { path: p });
  if (r.error) return toast(r.message || "Import refused");
  toast("Importing basemap…");
  liveTick = 0; liveJob();                                    // the bottom bar follows the copy
  watchLauncherJob();                                         // and the launcher's, before a case
  const wait = setInterval(async () => {
    const j = await api("/api/job").catch(() => null);
    if (j && !j.running) { clearInterval(wait); refreshMapsList(); }
  }, 800);
}
function openMapsDlg() { $("#mapsDlg").style.display = "block"; refreshMapsList(); }
$("#btnMaps").onclick = openMapsDlg;
$("#mapsClose").onclick = () => $("#mapsDlg").style.display = "none";
$("#mapsDlg").addEventListener("click", e => { if (e.target.id === "mapsDlg") $("#mapsDlg").style.display = "none"; });
$("#mapsImport").onclick = importBasemap;
$("#mapsShow").onclick = openMapView;
$("#mapViewClose").onclick = closeMapView;

/* ---------- boot ---------- */
(async function boot() {
  let c;
  try { c = await api("/api/context"); }
  catch (e) { c = {}; }
  Lr.native = !!c.native;          // so pick() uses the OS file dialog even when
                                   // GLEAPP boots straight into an existing case
  Intro.show = c.show_intro !== false;
  if (c.needs_case) {
    showLauncher(c); $("#bootLoad").style.display = "none";
    if (Intro.show) openIntro(true);
    Region.choices = c.region_choices || [];
    Region.current = c.region || null;
    // first launch: no region yet - ask before the first case is made, once
    // the intro video (if it opened) is closed
    if (!c.region) {
      if (introOpen()) Region.afterIntro = () => openRegionDlg(c, true);
      else openRegionDlg(c, true);
    }
    return;
  }
  try {
    $("#launcher").style.display = "none";
    $("#main").style.display = "";
    $("#bootLoadMsg").textContent = "Opening case…";
    $("#caseName").textContent = "GLEAPP — " + (c.case || "case");
    document.title = "GLEAPP — " + (c.case || "");
    if (c.vic) $("#btnVic").style.display = "";
    updateScreenInfo(c.screening);
    refreshSimIndexInfo();
    updateArchInfo(c.archives); updateContainerCounts(c.containers);
    updateKnownHash(c.known_hash);
    updateC2paInfo(c.c2pa);
    if (c.errors > 0) $("#errCount").textContent = `(${c.errors.toLocaleString()})`;
    const retry = c.retryable ?? c.errors;     // placeholders are noted, not failed
    if (retry > 0) {
      $("#btnRetryErr").style.display = "";
      $("#btnRetryErr").textContent = `Retry ${retry.toLocaleString()} failed files`;
    }
    setScheme(c.scheme);
    showRegionWarning(c.region_warning);
    state.cats = c.categories || [];
    state.flags = c.flags || [];
    state.sources = c.sources || [];
    state.basemap = c.basemap || null;
    showSourceStatus(c.archive_sources);
    showFolderStatus(c.folder_sources);
    setupTz(c);
    setWorkerRange(c.cpu_count, c.default_workers);
    try { await refreshCats(); } catch (e) {}
    try { await refreshFlags(); } catch (e) {}
    (c.sources || []).forEach(s => $("#fsrc").insertAdjacentHTML("beforeend", `<option>${esc(s)}</option>`));
    try {
      if (localStorage.getItem("gleapp.meta") === "1") toggleMeta(true);
      const ps = localStorage.getItem("gleapp.pagesize");
      if (ps) { state.pageSize = +ps; $("#fpagesize").value = ps; }
      const tl = localStorage.getItem("gleapp.tile");
      if (tl) { $("#ftile").value = tl;
        document.documentElement.style.setProperty("--tile", tl + "px"); }
    } catch (e) {}
    restoreListPrefs();
    reflectGridSort();          // mirror the restored sort onto the grid dropdown
    $("#bootLoadMsg").textContent = "Loading files…";
    await load();
  } finally {
    // always lifts, even if something above threw - a stuck overlay reading
    // "Loading files…" forever would be a worse failure than a bare page
    $("#bootLoad").style.display = "none";
  }

  // a processing job is still running (we entered the gallery early) — show the
  // live bottom bar and refresh the grid as thumbnails land
  if (c.job && c.job.running) { liveTick = 0; liveJob(); }

  // reflect background auto-snapshots in the header tooltip
  let seenBackup = 0;
  setInterval(async () => {
    try {
      const s = await api("/api/save-state");
      if (s.last_backup && s.last_backup !== seenBackup) {
        seenBackup = s.last_backup;
        const t = new Date(s.last_backup * 1000)
          .toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
        $("#saveState").title = "Last backup snapshot: " + t + (s.auto_interval_min
          ? `  (auto every ${s.auto_interval_min} min)` : "  (automatic snapshots off)");
      }
    } catch (e) {}
  }, 90000);
})();
