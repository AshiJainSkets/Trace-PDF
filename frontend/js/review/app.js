// Review & Takeoff workspace controller: tools, snapping, ortho, live HUD, selection editing, undo/redo, the
// save queue, scale dialog, properties panel and keyboard shortcuts. Geometry maths lives in geometry.js, SVG
// drawing in render.js, the bottom Markups list in dock.js. The server (core/takeoff.py) stays authoritative
// for saved quantities; the browser only previews them.
import { Viewer, svg } from "./viewer.js";
import * as G from "./geometry.js";
import { KINDS, render, outline, isClosed, styleOf } from "./render.js";
import { Dock } from "./dock.js";

const $ = id => document.getElementById(id);
const API = "/api/takeoff/jobs";
const store = {
  get(key, fallback) { try { const v = localStorage.getItem(key); return v === null ? fallback : JSON.parse(v); } catch { return fallback; } },
  set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* private window: settings just aren't remembered */ } },
};

// kind = what gets saved; min/max = points; box = two-corner shape (click-click or drag); text = asks for words.
const TOOLS = {
  select: { hint: "Click a markup to select it; drag it or its handles to edit. Delete removes it." },
  pan: { hint: "Drag to pan. Scroll to zoom." },
  calibrate: { min: 2, max: 2, hint: "Pick both ends of a dimension whose real length you know." },
  region: { min: 2, max: 2, box: true, hint: "Drag or pick opposite corners of a viewport that has its own scale." },
  length: { kind: "length", min: 2, max: 2, scaled: true, hint: "Pick the start and end point." },
  polylength: { kind: "polylength", min: 2, scaled: true, hint: "Pick points along the run. Enter, double-click or right-click finishes." },
  area: { kind: "area", min: 3, scaled: true, hint: "Pick the corners. Click the first point or press Enter to close." },
  perimeter: { kind: "perimeter", min: 3, scaled: true, hint: "Pick the corners. Click the first point or press Enter to close." },
  volume: { kind: "volume", min: 3, scaled: true, hint: "Pick the footprint corners; the depth is set on the Measure tab." },
  count: { kind: "count", min: 1, hint: "Click each item. Enter or right-click finishes the group." },
  dimension: { kind: "dimension", min: 2, max: 2, scaled: true, hint: "Pick two points to dimension." },
  angular: { kind: "angular", min: 3, max: 3, hint: "Pick the first arm, the vertex, then the second arm." },
  radius: { kind: "radius", min: 2, max: 2, scaled: true, hint: "Pick the centre, then a point on the circle." },
  diameter: { kind: "diameter", min: 2, max: 2, scaled: true, hint: "Pick two opposite points on the circle." },
  coordinate: { kind: "coordinate", min: 1, max: 1, hint: "Pick a spot to label its PDF coordinates." },
  label: { kind: "label", min: 1, max: 1, text: true, hint: "Click where the text goes, then type. Enter saves, Shift+Enter adds a line." },
  leader: { kind: "leader", min: 2, max: 3, text: true, hint: "Pick the arrow tip, an optional bend, then the text position (Enter after two points)." },
  cloud: { kind: "cloud", min: 2, max: 2, box: true, hint: "Drag or pick opposite corners around the change." },
  rectangle: { kind: "rectangle", min: 2, max: 2, box: true, hint: "Drag or pick opposite corners." },
  ellipse: { kind: "ellipse", min: 2, max: 2, box: true, hint: "Drag or pick opposite corners of the bounding box." },
  highlight: { kind: "highlight", min: 2, max: 2, box: true, hint: "Drag across the area to highlight." },
  polygon: { kind: "polygon", min: 3, hint: "Pick the corners. Click the first point or press Enter to close." },
  line: { kind: "polyline", min: 2, max: 2, hint: "Pick the start and end point." },
  polyline: { kind: "polyline", min: 2, hint: "Pick points. Enter, double-click or right-click finishes." },
  arrow: { kind: "arrow", min: 2, max: 2, hint: "Pick the tail, then the tip." },
};
const KEYS = { v: "select", h: "pan", k: "calibrate", l: "length", p: "polylength", a: "area", r: "perimeter", u: "volume",
  n: "count", t: "label", q: "leader", c: "cloud", b: "rectangle", e: "ellipse", g: "polygon", j: "line", y: "polyline",
  w: "arrow", i: "highlight" };
const SCALED = new Set(["length", "polylength", "area", "perimeter", "volume", "dimension", "radius", "diameter"]);
const TEXT_KINDS = new Set(["label", "leader"]);

const state = {
  job: null, page: 0, revision: 0, server: null,
  tool: "select", draft: [], cursor: null, snap: null, snapTargets: [], shift: false,
  selected: null, drag: null, boxDrag: false,
  undo: [], redo: [], clipboard: null,
  units: store.get("trace-units", "metric"),
  ortho: false, snapOn: store.get("trace-snap", true), snapMask: store.get("trace-snap-mask", 1 | 2 | 4 | 8 | 16 | 32),
  activeScale: {}, pendingRegion: null,
};

const viewer = new Viewer($("rv-viewport"), {
  down: pointerDown, move: pointerMove, up: pointerUp, leave: () => { state.cursor = null; $("rv-hud").hidden = true; drawLive(); },
  dblclick: () => { if (state.draft.length) finish(); },
  context: () => { if (state.draft.length) finish(); },
  zoomed: scale => { $("rv-zoom").textContent = Math.round(scale * 100) + "%"; drawMarks(); drawLive(); },
});
const thumbnails = new PageThumbnails($("rv-pages"), page => choosePage(page));
const dock = new Dock({
  select: id => { const item = itemById(id); if (!item) return; selectItem(id); goTo(item); },
  status: (id, status) => updateItem(id, { status }),
});

// ---- helpers --------------------------------------------------------------------------------------------------
const uuid = () => crypto.randomUUID();
const now = () => Date.now() / 1000;
const itemById = id => state.job?.items.find(item => item.id === id);
const pageItems = () => state.job.items.filter(item => item.page === state.page);
const pageScales = () => state.job.scales.filter(scale => scale.page === state.page);
const jobUrl = () => API + "/" + encodeURIComponent(state.job.id);
const author = () => store.get("trace-author", "") || state.job?.user || "";
const px = n => n / viewer.view.scale;
const escape = text => String(text ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const toolStyle = kind => store.get("trace-style-" + kind, null);

let toastTimer;
function toast(message, kind = "error") {
  const node = $("rv-toast");
  node.textContent = message;
  node.dataset.kind = kind;
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.hidden = true; }, 5000);
}

async function request(url, options = {}) {
  const response = await fetch(url, options);
  let data;
  try { data = await response.json(); } catch { throw new Error("The local Trace PDF service returned an unreadable response."); }
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : data.detail?.[0]?.msg || "The request failed.");
  return data;
}

// ---- open / pages ---------------------------------------------------------------------------------------------
async function openFile(file) {
  if (!file) return;
  const body = new FormData();
  body.append("drawing", file);
  $("rv-page-status").textContent = "Opening " + file.name + "…";
  try {
    openJob(await request(API, { method: "POST", body }));
  } catch (error) {
    $("rv-page-status").textContent = "";
    toast(error.message);
  }
}

function openJob(job, page = 0) {
  state.job = job;
  state.revision = job.revision;
  state.server = { scales: job.scales, items: job.items };
  state.undo = [];
  state.redo = [];
  state.selected = null;
  state.activeScale = store.get("trace-active-scale-" + job.id, {});
  document.body.classList.add("rv-has-doc");
  $("rv-empty").hidden = true;
  $("rv-docname").textContent = job.name + " · " + job.pages.length + (job.pages.length === 1 ? " page" : " pages");
  document.title = job.name + " · Review & Takeoff";
  thumbnails.set(job.pages, p => jobUrl() + "/pages/" + p + ".png?thumbnail=true", page);
  choosePage(job.pages[page] ? page : 0, true);
}

async function choosePage(page, force = false) {
  if (!state.job || (!force && page === state.page && viewer.ready)) return;
  cancelDraft();
  state.page = page;
  state.selected = itemById(state.selected)?.page === page ? state.selected : null;
  state.snapTargets = [];
  thumbnails.active(page);
  const url = new URL(location.href);
  url.searchParams.set("job", state.job.id);
  url.searchParams.set("page", page);
  history.replaceState(null, "", url);
  populateScales();
  refresh();
  $("rv-page-status").textContent = "Loading page " + (page + 1) + "…";
  try {
    await viewer.open(state.job.pages[page], jobUrl() + "/pages/" + page + ".png", jobUrl() + "/detail/" + page + ".png");
    $("rv-page-status").textContent = "";
    drawMarks();
    drawLive();
  } catch (error) {
    $("rv-page-status").textContent = error.message;
  }
  loadSnap(page);
}

async function loadSnap(page) {
  $("rv-snapinfo").textContent = state.snapOn ? "Reading snap points…" : "";
  try {
    const targets = await request(jobUrl() + "/snap/" + page);
    if (page !== state.page) return;
    state.snapTargets = targets;
    $("rv-snapinfo").textContent = targets.length ? "" : "No vector snap points on this page";
  } catch {
    if (page === state.page) $("rv-snapinfo").textContent = "Snap points unavailable";
  }
}

function goTo(item) {
  if (item.page !== state.page) {
    choosePage(item.page).then(() => viewer.focus(item.points));
  } else {
    viewer.focus(item.points);
  }
}

// ---- scales ---------------------------------------------------------------------------------------------------
function populateScales() {
  const select = $("rv-scale");
  const scales = state.job ? pageScales() : [];
  const options = scales.map(scale => new Option(scale.name + (scale.region ? " (region)" : ""), scale.id));
  if (!scales.length) options.push(new Option("No scale", ""));
  options.push(new Option("Set scale…", "@set"), new Option("Calibrate…", "@calibrate"));
  select.replaceChildren(...options);
  const active = state.activeScale[state.page];
  select.value = scales.some(scale => scale.id === active) ? active : scales.find(scale => !scale.region)?.id ?? scales[0]?.id ?? "";
}

$("rv-scale").addEventListener("change", event => {
  const value = event.target.value;
  if (value === "@set") { populateScales(); openScaleDialog({}); return; }
  if (value === "@calibrate") { populateScales(); setTool("calibrate"); return; }
  state.activeScale[state.page] = value;
  store.set("trace-active-scale-" + state.job.id, state.activeScale);
  drawLive();
});

const insideRegion = (point, region) => [0, 1].every(i => point[i] >= Math.min(region[0][i], region[1][i]) && point[i] <= Math.max(region[0][i], region[1][i]));

// A viewport (region) scale that contains every point wins; otherwise the page's active whole-page scale.
function scaleFor(points) {
  const scales = pageScales();
  const region = scales.find(scale => scale.region && points.every(point => insideRegion(point, scale.region)));
  if (region) return region;
  const active = scales.find(scale => scale.id === $("rv-scale").value && !scale.region);
  return active || scales.find(scale => !scale.region) || null;
}

const dialog = $("rv-scale-dialog");
let dialogContext = null;
(() => {
  const select = $("rv-scale-select");
  select.append(new Option("Choose a drawing scale…", ""));
  for (const { group, items } of G.PRESET_SCALES) {
    const optgroup = document.createElement("optgroup");
    optgroup.label = group;
    for (const [label, ratio] of items) optgroup.append(new Option(label, String(ratio)));
    select.append(optgroup);
  }
  select.addEventListener("change", () => {
    $("rv-scale-custom").value = "";
    if (select.value) $("rv-scale-name").value = select.selectedOptions[0].textContent;
  });
  $("rv-scale-custom").addEventListener("input", event => {
    select.value = "";
    $("rv-scale-name").value = event.target.value.trim();
  });
})();

function openScaleDialog({ points = null, region = null, message = "" }) {
  dialogContext = { points, region };
  const measured = !!points;
  $("rv-scale-title").textContent = measured ? "Calibrate" : region ? "Scale for this region" : "Set scale";
  $("rv-scale-measured").hidden = !measured;
  $("rv-scale-preset").hidden = measured;
  $("rv-scale-apply-row").hidden = !!region;
  $("rv-scale-apply").value = "page";
  $("rv-scale-span").textContent = measured ? "Picked span: " + G.dist(...points).toFixed(1) + " pt on the sheet." : "";
  $("rv-scale-distance").value = "";
  $("rv-scale-select").value = "";
  $("rv-scale-custom").value = "";
  $("rv-scale-name").value = "";
  $("rv-scale-error").textContent = message;
  $("rv-scale-error").hidden = !message;
  $("rv-scale-error").dataset.kind = message ? "info" : "";
  dialog.showModal();
  (measured ? $("rv-scale-distance") : $("rv-scale-select")).focus();
}

dialog.addEventListener("close", async () => {
  const context = dialogContext;
  dialogContext = null;
  if (dialog.returnValue !== "ok" || !context) {
    if (state.tool === "calibrate" || state.tool === "region") cancelDraft();
    state.pendingRegion = null;
    state.resumeTool = null;
    return;
  }
  const name = $("rv-scale-name").value.trim();
  const records = [];
  if (context.points) {
    const distance = $("rv-scale-distance").valueAsNumber, unit = $("rv-scale-unit").value;
    const base = { name: name || "Calibrated " + distance + " " + unit, page: state.page, points: context.points, distance, unit };
    if (context.region) base.region = context.region;
    records.push(base);
    if ($("rv-scale-apply").value === "all" && !context.region) {
      const ratio = distance * G.TO_METRES[unit] / G.dist(...context.points) / G.METRES_PER_PAPER_POINT;
      for (const page of state.job.pages) if (page.page !== state.page) records.push({ name: base.name, page: page.page, ratio });
    }
  } else {
    const ratio = Number($("rv-scale-select").value) || G.parseRatio($("rv-scale-custom").value);
    const pages = $("rv-scale-apply").value === "all" && !context.region ? state.job.pages.map(p => p.page) : [state.page];
    for (const page of pages) records.push({ name: name || "1:" + ratio, page, ratio, ...(context.region ? { region: context.region } : {}) });
  }
  const scales = records.map(record => ({ id: uuid(), ...record }));
  const bad = !scales.length || scales.some(s => s.ratio !== undefined ? !(s.ratio > 0) : !(s.distance > 0));
  if (bad) { openScaleDialog({ ...context, message: "Enter a real distance or choose a drawing scale." }); return; }
  // Re-scaling a page replaces its old whole-page scale only when nothing measured with it.
  const replacing = new Set(scales.filter(s => !s.region).map(s => s.page));
  const used = new Set(state.job.items.map(item => item.scale_id));
  const kept = state.job.scales.filter(s => s.region || !replacing.has(s.page) || used.has(s.id));
  state.pendingRegion = null;
  cancelDraft();
  if (await commit([...kept, ...scales], state.job.items)) {
    for (const scale of scales) if (scale.page === state.page || !scale.region) state.activeScale[scale.page] = scale.id;
    store.set("trace-active-scale-" + state.job.id, state.activeScale);
    populateScales();
    toast("Scale " + scales[0].name + " applied" + (scales.length > 1 ? " to " + scales.length + " pages" : ""), "info");
    if (state.resumeTool) { setTool(state.resumeTool); state.resumeTool = null; }
  }
});
$("rv-scale-ok").addEventListener("click", event => {
  const measured = !!dialogContext?.points;
  const ok = measured ? $("rv-scale-distance").valueAsNumber > 0
    : Number($("rv-scale-select").value) > 0 || G.parseRatio($("rv-scale-custom").value);
  if (!ok) {
    event.preventDefault();
    $("rv-scale-error").textContent = measured ? "Enter the real distance between the two points." : "Choose a drawing scale or type one such as 1:50 or 1/8\" = 1'-0\".";
    $("rv-scale-error").hidden = false;
    $("rv-scale-error").dataset.kind = "";
  }
});

// ---- tools ----------------------------------------------------------------------------------------------------
function setTool(tool) {
  if (!TOOLS[tool]) return;
  if (TOOLS[tool].scaled && state.job && !pageScales().some(scale => !scale.region) && !pageScales().length) {
    state.resumeTool = tool;
    openScaleDialog({ message: "This page has no scale yet. Choose the printed drawing scale, or cancel and use Calibrate." });
    return;
  }
  cancelDraft();
  state.tool = tool;
  viewer.panTool = tool === "pan";
  $("rv-viewport").dataset.tool = tool;
  for (const button of document.querySelectorAll("[data-tool]")) button.setAttribute("aria-pressed", String(button.dataset.tool === tool));
  $("rv-tool-hint").textContent = TOOLS[tool].hint || "";
  document.body.classList.toggle("rv-volume", tool === "volume");
  renderProps();
  drawLive();
}

function cancelDraft() {
  state.draft = [];
  state.boxDrag = false;
  $("rv-hud").hidden = true;
  drawLive();
}

// Snap first (object snap beats ortho, as in CAD), then ortho from the previous point.
function resolvePoint(raw, from = state.draft.at(-1)) {
  let point = raw, snap = null;
  if (state.snapOn && state.tool !== "pan") {
    const hit = G.nearestSnap(raw, state.snapTargets, state.snapMask, px(10));
    if (hit) { point = hit.point; snap = hit.kind; }
  }
  if (!snap && from && (state.ortho || state.shift)) point = G.ortho(from, point);
  const page = state.job.pages[state.page];
  point = [Math.min(page.width, Math.max(0, point[0])), Math.min(page.height, Math.max(0, point[1]))];
  return { point: point.map(v => Math.round(v * 1000) / 1000), snap };
}

function pointerDown(raw, event) {
  $("rv-viewport").focus({ preventScroll: true });
  if (!state.job) return;
  if (state.tool === "select") { startSelectDrag(raw, event); return; }
  const tool = TOOLS[state.tool];
  if (tool.box && !state.draft.length) {
    state.draft = [resolvePoint(raw, null).point];
    state.boxDrag = { x: event.clientX, y: event.clientY };
  }
}

function pointerMove(raw, event) {
  if (!state.job) return;
  state.shift = event.shiftKey;
  if (state.drag) { moveSelectDrag(raw); return; }
  const { point, snap } = resolvePoint(raw);
  state.cursor = point;
  state.snap = snap ? { point, kind: snap } : null;
  $("rv-coords").textContent = "X " + point[0].toFixed(1) + "  Y " + point[1].toFixed(1) + " pt";
  $("rv-snapinfo").textContent = snap || "";
  if (state.tool === "select") hover(raw);
  drawLive();
  hud(event);
}

function pointerUp(raw, event) {
  if (!state.job) return;
  if (state.drag) { endSelectDrag(); return; }
  if (state.tool === "select" || state.tool === "pan") return;
  const tool = TOOLS[state.tool];
  if (state.boxDrag) {
    const moved = Math.hypot(event.clientX - state.boxDrag.x, event.clientY - state.boxDrag.y) > 5;
    state.boxDrag = false;
    if (moved) addPoint(resolvePoint(raw).point);
    return;
  }
  const { point } = resolvePoint(raw);
  // Clicking the first point closes an area-type boundary.
  if (tool.kind && isClosed({ kind: tool.kind }) && !tool.box && state.draft.length >= 3 && G.dist(point, state.draft[0]) < px(8)) {
    finish();
    return;
  }
  addPoint(point);
}

function addPoint(point) {
  const tool = TOOLS[state.tool];
  const last = state.draft.at(-1);
  if (last && G.dist(last, point) < px(3)) return;  // second click of a double-click
  state.draft.push(point);
  if (tool.max && state.draft.length >= tool.max) finish();
  else drawLive();
}

async function finish() {
  const tool = TOOLS[state.tool];
  let points = [...state.draft];
  if (!tool?.min || !points.length) return;
  if (points.length < tool.min) {
    toast(KINDS[tool.kind]?.label + " needs at least " + tool.min + " points.", "info");
    return;
  }
  if (state.tool === "calibrate") { openScaleDialog({ points, region: state.pendingRegion }); return; }
  if (state.tool === "region") { openScaleDialog({ region: points }); return; }
  const kind = tool.kind;
  if (isClosed({ kind }) && !tool.box && G.selfIntersects(points)) {
    toast("The boundary crosses itself. Pick the corners in order around the outside.");
    return;
  }
  if (kind === "leader") points = points.reverse();  // stored as text end → bend → tip
  const scale = SCALED.has(kind) ? scaleFor(points) : null;
  if (SCALED.has(kind) && !scale) {
    state.resumeTool = state.tool;
    openScaleDialog({ message: "These points are outside every scale on this page. Set a scale first." });
    return;
  }
  // The subject groups totals, so new items reuse the last subject typed for this tool (or the tool name).
  let name = store.get("trace-subject-" + kind, "") || KINDS[kind].label;
  if (tool.text) {
    const text = await editText(points[0], "");
    if (!text) { cancelDraft(); return; }
    name = text;
  }
  const item = { id: uuid(), page: state.page, kind, name, points, scale_id: scale?.id ?? null, status: "Open",
    author: author(), comment: "", created: now(), modified: now() };
  const style = toolStyle(kind);
  if (style) item.style = style;
  if (kind === "volume") Object.assign(item, { depth: $("rv-depth").valueAsNumber, depth_unit: $("rv-depth-unit").value });
  if (kind === "volume" && !(item.depth > 0)) { toast("Enter the volume depth on the Measure tab first."); return; }
  const [value, unit] = G.quantity(kind, points, scale, item.depth * G.TO_METRES[item.depth_unit]);
  if (unit) Object.assign(item, { value, unit });
  state.draft = [];
  $("rv-hud").hidden = true;
  state.selected = item.id;
  await commit(state.job.scales, [...state.job.items, item]);
}

// Floating text box on the canvas for Text and Callout. Enter saves, Shift+Enter adds a line, Esc cancels.
function editText(at, initial) {
  return new Promise(resolve => {
    const area = document.createElement("textarea");
    area.className = "rv-inline-text";
    area.value = initial;
    const [x, y] = viewer.toScreen(at);
    Object.assign(area.style, { left: x + "px", top: y + "px" });
    document.querySelector(".rv-canvas-wrap").append(area);
    area.focus();
    let done = false;
    const close = value => { if (done) return; done = true; area.remove(); resolve(value); $("rv-viewport").focus(); };
    area.addEventListener("keydown", event => {
      event.stopPropagation();
      if (event.key === "Escape") close(null);
      if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); close(area.value.trim()); }
    });
    area.addEventListener("blur", () => close(area.value.trim()));
  });
}

// ---- selection & editing --------------------------------------------------------------------------------------
function hitTest(point) {
  const tolerance = px(7);
  for (const item of [...pageItems()].reverse()) {
    const style = styleOf(item);
    if (item.kind === "count") {
      if (item.points.some(p => G.dist(p, point) < Math.max(5, style.font * .75) + tolerance)) return item.id;
      continue;
    }
    if (item.kind === "label" || item.kind === "leader") {
      const lines = (item.name || "").split("\n");
      const [x, y] = item.points[0];
      const width = Math.max(...lines.map(line => line.length)) * style.font * .58;
      if (point[0] >= x - tolerance && point[0] <= x + width + tolerance && point[1] >= y - style.font * 1.3
          && point[1] <= y + lines.length * style.font * 1.2) return item.id;
      if (item.kind === "label") continue;
    }
    const shape = outline(item);
    const closed = isClosed(item) && shape.length > 2;
    if (closed && style.fill && G.insidePolygon(point, shape)) return item.id;
    const ring = closed ? [...shape, shape[0]] : shape;
    if (ring.length === 1 ? G.dist(ring[0], point) < tolerance : ring.slice(1).some((b, i) => G.segmentDistance(point, ring[i], b) < tolerance)) return item.id;
  }
  return null;
}

function hover(raw) {
  const id = hitTest(raw);
  $("rv-viewport").classList.toggle("rv-hover", !!id);
}

function selectItem(id) {
  state.selected = id;
  refresh();
}

function startSelectDrag(raw, event) {
  const item = itemById(state.selected);
  if (item && item.page === state.page) {
    const handle = item.points.findIndex(p => G.dist(p, raw) < px(7));
    if (handle >= 0) { state.drag = { id: item.id, handle, origin: raw, points: item.points, moved: false }; return; }
  }
  const id = hitTest(raw);
  state.selected = id;
  refresh();
  if (id) state.drag = { id, handle: -1, origin: raw, points: itemById(id).points, moved: false, shift: event.shiftKey };
}

function moveSelectDrag(raw) {
  const drag = state.drag;
  if (!drag.moved && G.dist(raw, drag.origin) < px(3)) return;
  drag.moved = true;
  if (drag.handle >= 0) {
    const neighbour = drag.points[drag.handle - 1] || drag.points[drag.handle + 1];
    const { point, snap } = resolvePoint(raw, neighbour);
    state.snap = snap ? { point, kind: snap } : null;
    drag.preview = drag.points.map((p, i) => i === drag.handle ? point : p);
  } else {
    const dx = raw[0] - drag.origin[0], dy = raw[1] - drag.origin[1];
    const page = state.job.pages[state.page];
    const xs = drag.points.map(p => p[0]), ys = drag.points.map(p => p[1]);
    const cx = Math.max(-Math.min(...xs), Math.min(page.width - Math.max(...xs), dx));
    const cy = Math.max(-Math.min(...ys), Math.min(page.height - Math.max(...ys), dy));
    drag.preview = drag.points.map(([x, y]) => [Math.round((x + cx) * 1000) / 1000, Math.round((y + cy) * 1000) / 1000]);
  }
  drawMarks(drag.id);
  drawLive();
}

function endSelectDrag() {
  const drag = state.drag;
  state.drag = null;
  state.snap = null;
  if (!drag.moved || !drag.preview) { drawMarks(); drawLive(); return; }
  const item = itemById(drag.id);
  if (isClosed(item) && !["rectangle", "ellipse", "cloud", "highlight"].includes(item.kind) && G.selfIntersects(drag.preview)) {
    toast("That edit would make the boundary cross itself.");
    drawMarks();
    drawLive();
    return;
  }
  updateItem(drag.id, { points: drag.preview });
}

function updateItem(id, patch) {
  const items = state.job.items.map(item => {
    if (item.id !== id) return item;
    const next = { ...item, ...patch, modified: now() };
    if (patch.points && SCALED.has(next.kind)) {
      const region = state.job.scales.find(s => s.id === next.scale_id)?.region;
      if (region && !next.points.every(p => insideRegion(p, region))) next.scale_id = scaleFor(next.points)?.id ?? next.scale_id;
    }
    const scale = state.job.scales.find(s => s.id === next.scale_id);
    const [value, unit] = G.quantity(next.kind, next.points, scale, next.depth * G.TO_METRES[next.depth_unit]);
    if (unit) Object.assign(next, { value, unit });
    return next;
  });
  return commit(state.job.scales, items);
}

function deleteSelected() {
  if (!state.selected) return;
  const id = state.selected;
  state.selected = null;
  commit(state.job.scales, state.job.items.filter(item => item.id !== id));
}

function copySelected() {
  const item = itemById(state.selected);
  if (item) { state.clipboard = structuredClone(item); toast("Copied " + item.name, "info"); }
}

function paste() {
  const source = state.clipboard;
  if (!source || !state.job) return;
  const page = state.job.pages[state.page];
  const xs = source.points.map(p => p[0]), ys = source.points.map(p => p[1]);
  // Paste at the cursor when it is on the sheet, otherwise 12 pt down-right; keep it on the page.
  let dx = 12, dy = 12;
  if (state.cursor) { dx = state.cursor[0] - Math.min(...xs); dy = state.cursor[1] - Math.min(...ys); }
  dx = Math.max(-Math.min(...xs), Math.min(page.width - Math.max(...xs), dx));
  dy = Math.max(-Math.min(...ys), Math.min(page.height - Math.max(...ys), dy));
  const points = source.points.map(([x, y]) => [Math.round((x + dx) * 1000) / 1000, Math.round((y + dy) * 1000) / 1000]);
  const scale = SCALED.has(source.kind) ? scaleFor(points) : null;
  if (SCALED.has(source.kind) && !scale) { toast("Set a scale on this page before pasting a measurement."); return; }
  const item = { ...structuredClone(source), id: uuid(), page: state.page, points, scale_id: scale?.id ?? null,
    author: author(), created: now(), modified: now() };
  state.selected = item.id;
  commit(state.job.scales, [...state.job.items, item]);
}

// ---- saving, undo/redo ----------------------------------------------------------------------------------------
let saveChain = Promise.resolve(true);
const stripItem = ({ value, unit, ...item }) => item;
const stripScale = ({ metres_per_point, ...scale }) => scale;

function commit(scales, items, { history = true } = {}) {
  if (history) {
    state.undo.push({ scales: state.job.scales, items: state.job.items });
    if (state.undo.length > 200) state.undo.shift();
    state.redo = [];
  }
  state.job.scales = scales;
  state.job.items = items;
  if (state.selected && !itemById(state.selected)) state.selected = null;
  refresh();
  const snapshot = { scales, items };
  saveChain = saveChain.then(async () => {
    $("rv-save").textContent = "Saving…";
    try {
      const job = await request(jobUrl(), { method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ revision: state.revision, scales: snapshot.scales.map(stripScale), items: snapshot.items.map(stripItem) }) });
      state.revision = job.revision;
      state.server = { scales: job.scales, items: job.items };
      // Adopt the server's quantities unless the user has already made a newer change.
      if (state.job.items === snapshot.items && state.job.scales === snapshot.scales) {
        state.job.items = job.items;
        state.job.scales = job.scales;
        refresh();
      }
      $("rv-save").textContent = "Saved";
      return true;
    } catch (error) {
      toast(error.message);
      state.job.items = state.server.items;
      state.job.scales = state.server.scales;
      state.undo.pop();
      refresh();
      $("rv-save").textContent = "Not saved";
      return false;
    }
  });
  return saveChain;
}

function undo() {
  const previous = state.undo.pop();
  if (!previous) return;
  state.redo.push({ scales: state.job.scales, items: state.job.items });
  cancelDraft();
  commit(previous.scales, previous.items, { history: false });
}

function redo() {
  const next = state.redo.pop();
  if (!next) return;
  state.undo.push({ scales: state.job.scales, items: state.job.items });
  cancelDraft();
  commit(next.scales, next.items, { history: false });
}

// ---- drawing --------------------------------------------------------------------------------------------------
function refresh() {
  if (!state.job) return;
  populateScales();
  drawMarks();
  drawLive();
  renderProps();
  dock.refresh(state.job, state.page, state.selected, state.units);
  document.querySelector('[data-command="undo"]').disabled = !state.undo.length;
  document.querySelector('[data-command="redo"]').disabled = !state.redo.length;
  for (const command of ["copy", "delete"]) document.querySelector(`[data-command="${command}"]`).disabled = !state.selected;
  document.querySelector('[data-command="paste"]').disabled = !state.clipboard;
  const exportUrl = format => jobUrl() + "/export." + format + "?units=" + state.units;
  $("rv-export-csv").href = exportUrl("csv");
  $("rv-export-xlsx").href = exportUrl("xlsx");
}

function drawMarks(previewId) {
  if (!viewer.ready || !state.job) return;
  const nodes = [];
  for (const scale of pageScales()) if (scale.region) nodes.push(render({ kind: "scale-region", points: scale.region }, { minWidth: px(1.2) }));
  for (const item of pageItems()) {
    const shown = previewId === item.id && state.drag?.preview ? { ...item, points: state.drag.preview } : item;
    const value = shown === item ? undefined : previewValue(shown);
    nodes.push(render(shown, { units: state.units, value, minWidth: px(1.2) }));
  }
  viewer.marks.replaceChildren(...nodes);
}

function previewValue(item) {
  const scale = SCALED.has(item.kind) ? state.job.scales.find(s => s.id === item.scale_id) || scaleFor(item.points) : null;
  const [value, unit] = G.quantity(item.kind, item.points, scale, item.depth * G.TO_METRES[item.depth_unit]);
  return unit ? G.formatQuantity(value, unit, state.units) : "";
}

function draftItem() {
  const tool = TOOLS[state.tool];
  if (!tool?.min) return null;
  const points = [...state.draft];
  const rubber = state.cursor && !(tool.max && points.length >= tool.max) && state.tool !== "count";
  if (rubber && (points.length || !tool.box)) points.push(state.cursor);
  if (!points.length) return null;
  const kind = state.tool === "calibrate" ? "dimension" : state.tool === "region" ? "scale-region" : tool.kind;
  const style = state.tool === "calibrate" ? { color: "#9b5400" } : toolStyle(kind) || undefined;
  return { id: "draft", kind, points: kind === "leader" ? [...points].reverse() : points, style, name: "" };
}

function drawLive() {
  if (!viewer.ready) return;
  const nodes = [];
  const draft = draftItem();
  if (draft) {
    const scale = SCALED.has(draft.kind) ? scaleFor(draft.points) : null;
    const [value, unit] = G.quantity(draft.kind, draft.points, scale, $("rv-depth").valueAsNumber * G.TO_METRES[$("rv-depth-unit").value]);
    nodes.push(render(draft, { draft: true, value: unit ? G.formatQuantity(value, unit, state.units) : "", minWidth: px(1.6) }));
    for (const p of state.draft) nodes.push(svg("rect", { x: p[0] - px(3), y: p[1] - px(3), width: px(6), height: px(6), class: "rv-vertex" }));
  }
  const selected = itemById(state.selected);
  if (selected && selected.page === state.page && state.tool === "select") {
    const points = state.drag?.id === selected.id && state.drag.preview ? state.drag.preview : selected.points;
    const shape = outline({ ...selected, points });
    const closed = isClosed(selected) && shape.length > 2;
    if (shape.length > 1) nodes.push(svg(closed ? "polygon" : "polyline", { points: shape.map(p => p.join(",")).join(" "), class: "rv-selection", "stroke-width": px(1.5) }));
    for (const p of points) nodes.push(svg("rect", { x: p[0] - px(4), y: p[1] - px(4), width: px(8), height: px(8), class: "rv-handle", "stroke-width": px(1.2) }));
  }
  if (state.snap) {
    const [x, y] = state.snap.point, r = px(6);
    const glyph = {
      Endpoint: () => svg("rect", { x: x - r, y: y - r, width: 2 * r, height: 2 * r }),
      Vertex: () => svg("rect", { x: x - r, y: y - r, width: 2 * r, height: 2 * r }),
      "Start point": () => svg("rect", { x: x - r, y: y - r, width: 2 * r, height: 2 * r }),
      Midpoint: () => svg("polygon", { points: `${x},${y - r} ${x + r},${y + r * .8} ${x - r},${y + r * .8}` }),
      Center: () => svg("circle", { cx: x, cy: y, r }),
      Intersection: () => svg("path", { d: `M${x - r} ${y - r}L${x + r} ${y + r}M${x + r} ${y - r}L${x - r} ${y + r}` }),
    }[state.snap.kind];
    if (glyph) { const node = glyph(); node.setAttribute("class", "rv-snap"); node.setAttribute("stroke-width", px(1.6)); nodes.push(node); }
  }
  viewer.live.replaceChildren(...nodes);
}

// Floating readout next to the cursor while drawing.
function hud(event) {
  const node = $("rv-hud");
  const draft = draftItem();
  if (!draft || !state.cursor || state.tool === "select") { node.hidden = true; return; }
  const scale = SCALED.has(draft.kind) || state.tool === "calibrate" ? scaleFor(draft.points) : null;
  const lines = [];
  const last = state.draft.at(-1);
  const length = d => scale ? G.formatQuantity(d * G.metresPerPoint(scale), "m", state.units) : d.toFixed(1) + " pt";
  if (last && state.tool !== "count") {
    lines.push(["Segment", length(G.dist(last, state.cursor))], ["Angle", G.heading(last, state.cursor).toFixed(1) + "°"]);
  }
  const kind = draft.kind;
  if (["polylength", "polyline"].includes(kind) && draft.points.length > 2) lines.push(["Total", length(G.pathLength(draft.points))]);
  if (["area", "volume", "perimeter", "polygon"].includes(kind) && draft.points.length > 2) {
    if (scale) {
      const [area] = G.quantity("area", draft.points, scale);
      lines.push(["Area", G.formatQuantity(area, "m²", state.units)], ["Perimeter", length(G.pathLength(draft.points, true))]);
      if (kind === "volume") {
        const [volume, unit] = G.quantity("volume", draft.points, scale, $("rv-depth").valueAsNumber * G.TO_METRES[$("rv-depth-unit").value]);
        if (unit) lines.push(["Volume", G.formatQuantity(volume, unit, state.units)]);
      }
    }
  }
  if (kind === "angular" && draft.points.length === 3) lines.push(["Angle", G.angleAt(...draft.points).toFixed(2) + "°"]);
  if (kind === "count") lines.push(["Count", String(state.draft.length)]);
  if (state.tool === "calibrate" && last) lines.splice(0, lines.length, ["Span", G.dist(last, state.cursor).toFixed(1) + " pt"]);
  if (scale && SCALED.has(kind)) lines.push(["Scale", scale.name]);
  if (state.snap) lines.push(["Snap", state.snap.kind]);
  if ((state.ortho || state.shift) && !state.snap && last) lines.push(["Ortho", "on"]);
  if (!lines.length) { node.hidden = true; return; }
  node.innerHTML = lines.map(([k, v]) => `<span>${escape(k)}</span><b>${escape(v)}</b>`).join("");
  const box = document.querySelector(".rv-canvas-wrap").getBoundingClientRect();
  const x = event.clientX - box.left + 18, y = event.clientY - box.top + 18;
  node.hidden = false;
  node.style.left = Math.min(x, box.width - node.offsetWidth - 6) + "px";
  node.style.top = Math.min(y, box.height - node.offsetHeight - 6) + "px";
}

// ---- properties panel -----------------------------------------------------------------------------------------
const STATUSES = ["Open", "In Review", "Resolved", "Rejected"];
const field = (label, control) => `<label class="rv-prop"><span>${label}</span>${control}</label>`;

function renderProps() {
  const body = $("rv-props-body");
  if (!state.job) { body.innerHTML = `<p class="rv-muted">Open a PDF to see properties.</p>`; return; }
  const item = itemById(state.selected);
  if (!item) { renderToolProps(body); return; }
  const style = styleOf(item);
  const info = KINDS[item.kind] || { label: item.kind };
  const scales = pageScales().filter(s => s.page === item.page);
  const quantity = item.unit ? G.formatQuantity(item.value, item.unit, state.units) : "";
  const date = value => value ? new Date(value * 1000).toLocaleString() : "—";
  body.innerHTML = `
    <div class="rv-prop-head"><b>${escape(info.label)}</b><span class="rv-muted">Page ${item.page + 1}</span></div>
    ${quantity ? `<div class="rv-quantity">${escape(quantity)}</div>` : ""}
    ${TEXT_KINDS.has(item.kind) ? field("Text", `<textarea data-prop="name" rows="3" maxlength="100">${escape(item.name)}</textarea>`)
      : field("Subject", `<input data-prop="name" maxlength="100" value="${escape(item.name)}">`)}
    ${SCALED.has(item.kind) ? field("Scale", `<select data-prop="scale_id">${scales.map(s => `<option value="${s.id}" ${s.id === item.scale_id ? "selected" : ""}>${escape(s.name)}</option>`).join("")}</select>`) : ""}
    ${item.kind === "volume" ? field("Depth", `<span class="rv-row"><input data-prop="depth" type="number" min="0" step="any" value="${item.depth}"><select data-prop="depth_unit">${["mm", "cm", "m", "in", "ft"].map(u => `<option ${u === item.depth_unit ? "selected" : ""}>${u}</option>`).join("")}</select></span>`) : ""}
    ${field("Status", `<select data-prop="status">${STATUSES.map(s => `<option ${s === (item.status || "Open") ? "selected" : ""}>${s}</option>`).join("")}</select>`)}
    ${field("Comment", `<textarea data-prop="comment" rows="3" maxlength="4000">${escape(item.comment)}</textarea>`)}
    <h3>Appearance</h3>
    <div class="rv-prop-grid">
      ${item.kind !== "highlight" ? field("Colour", `<input data-style="color" type="color" value="${style.color}">`) : ""}
      ${isClosed(item) ? field("Fill", `<input data-style="fill" type="color" value="${style.fill || style.color}">`) : ""}
      ${isClosed(item) ? field("Opacity", `<input data-style="opacity" type="range" min="0" max="1" step=".05" value="${style.opacity}">`) : ""}
      ${!["label", "count", "highlight"].includes(item.kind) ? field("Line width (pt)", `<input data-style="width" type="number" min=".25" max="20" step=".25" value="${style.width}">`) : ""}
      ${field("Text size (pt)", `<input data-style="font" type="number" min="4" max="96" step="1" value="${style.font}">`)}
    </div>
    ${isClosed(item) ? `<label class="rv-inline"><input data-style="nofill" type="checkbox" ${style.fill ? "" : "checked"}> No fill</label>` : ""}
    <dl class="rv-meta"><dt>Author</dt><dd>${escape(item.author || "—")}</dd><dt>Created</dt><dd>${date(item.created)}</dd><dt>Modified</dt><dd>${date(item.modified)}</dd></dl>
    <div class="rv-row"><button type="button" data-action="zoom">Zoom to</button><button type="button" data-action="default">Use as tool default</button><button type="button" data-action="delete" class="rv-danger">Delete</button></div>`;
  for (const control of body.querySelectorAll("[data-prop]")) {
    control.addEventListener("change", () => {
      const key = control.dataset.prop;
      let value = control.value;
      if (key === "name") {
        value = value.trim();
        if (!value) { control.value = item.name; return; }
        if (!TEXT_KINDS.has(item.kind)) store.set("trace-subject-" + item.kind, value);
      }
      if (key === "depth") { value = control.valueAsNumber; if (!(value > 0)) return; }
      updateItem(item.id, { [key]: value });
    });
  }
  for (const control of body.querySelectorAll("[data-style]")) {
    control.addEventListener("change", () => {
      const key = control.dataset.style;
      const next = { ...(item.style || {}) };
      if (key === "nofill") next.fill = control.checked ? null : (styleOf(item).color);
      else next[key] = control.type === "color" ? control.value : control.valueAsNumber;
      if (key === "fill") next.fill = control.value;
      updateItem(item.id, { style: Object.fromEntries(Object.entries(next).filter(([, v]) => v !== undefined)) });
    });
  }
  body.querySelector('[data-action="zoom"]').addEventListener("click", () => goTo(item));
  body.querySelector('[data-action="delete"]').addEventListener("click", deleteSelected);
  body.querySelector('[data-action="default"]').addEventListener("click", () => {
    store.set("trace-style-" + item.kind, item.style || {});
    toast("New " + info.label.toLowerCase() + " markups will use this style.", "info");
  });
}

function renderToolProps(body) {
  const tool = TOOLS[state.tool];
  const kind = tool.kind;
  const style = kind ? styleOf({ kind, style: toolStyle(kind) || {} }) : null;
  const scales = pageScales();
  const used = new Set(state.job.items.map(item => item.scale_id));
  body.innerHTML = `
    ${kind ? `<div class="rv-prop-head"><b>${escape(KINDS[kind].label)} tool</b></div>
      <p class="rv-muted">${escape(tool.hint)}</p>
      <div class="rv-prop-grid">
        ${field("Colour", `<input data-tool-style="color" type="color" value="${style.color}">`)}
        ${!["label", "count", "highlight"].includes(kind) ? field("Line width (pt)", `<input data-tool-style="width" type="number" min=".25" max="20" step=".25" value="${style.width}">`) : ""}
        ${field("Text size (pt)", `<input data-tool-style="font" type="number" min="4" max="96" value="${style.font}">`)}
      </div>` : `<p class="rv-muted">Select a markup to edit it, or pick a tool from the ribbon.</p>`}
    <h3>Scales on page ${state.page + 1}</h3>
    ${scales.length ? `<ul class="rv-scale-list">${scales.map(s => `<li><span>${escape(s.name)}${s.region ? " · region" : ""}</span>
      <button type="button" data-remove-scale="${s.id}" ${used.has(s.id) ? "disabled title='Measurements use this scale'" : ""}>Remove</button></li>`).join("")}</ul>`
      : `<p class="rv-muted">No scale yet. Use Measure › Set scale or Calibrate.</p>`}
    <h3>Reviewer</h3>
    ${field("Your name on new markups", `<input id="rv-author" maxlength="80" value="${escape(author())}">`)}`;
  for (const control of body.querySelectorAll("[data-tool-style]")) {
    control.addEventListener("change", () => {
      const next = { ...(toolStyle(kind) || {}), [control.dataset.toolStyle]: control.type === "color" ? control.value : control.valueAsNumber };
      store.set("trace-style-" + kind, next);
      drawLive();
    });
  }
  for (const button of body.querySelectorAll("[data-remove-scale]")) {
    button.addEventListener("click", () => commit(state.job.scales.filter(s => s.id !== button.dataset.removeScale), state.job.items));
  }
  body.querySelector("#rv-author").addEventListener("change", event => store.set("trace-author", event.target.value.trim()));
}

// ---- commands, ribbon, keyboard -------------------------------------------------------------------------------
function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem("trace-theme", theme); } catch { /* not remembered */ }
}

function togglePanel(name) {
  document.body.classList.toggle("rv-no-" + name);
  const shown = !document.body.classList.contains("rv-no-" + name);
  store.set("trace-panel-" + name, shown);
  document.querySelector(`[data-command="toggle-${name}"].rv-big`)?.setAttribute("aria-pressed", String(shown));
  requestAnimationFrame(() => viewer.apply());
}

const COMMANDS = {
  open: () => $("rv-file").click(),
  undo, redo, copy: copySelected, paste, delete: deleteSelected,
  fit: () => viewer.fit(), zoomin: () => viewer.zoomBy(1.25), zoomout: () => viewer.zoomBy(.8),
  scale: () => state.job && openScaleDialog({}),
  theme: () => setTheme((document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark" ? "light" : "dark"),
  shortcuts: () => $("rv-keys-dialog").showModal(),
  "toggle-pages": () => togglePanel("pages"), "toggle-props": () => togglePanel("props"), "toggle-dock": () => togglePanel("dock"),
};

document.addEventListener("click", event => {
  const command = event.target.closest("[data-command]");
  if (command && COMMANDS[command.dataset.command]) { COMMANDS[command.dataset.command](); return; }
  const tool = event.target.closest("button[data-tool]");  // the canvas also carries data-tool (for its cursor)
  if (tool && state.job) setTool(tool.dataset.tool);
  const tab = event.target.closest("[data-tab]");
  if (tab) {
    for (const button of document.querySelectorAll("[data-tab]")) button.setAttribute("aria-selected", String(button === tab));
    for (const panel of document.querySelectorAll("[data-panel]")) panel.hidden = panel.dataset.panel !== tab.dataset.tab;
    store.set("trace-tab", tab.dataset.tab);
  }
});

function setSnap(on) {
  state.snapOn = on;
  store.set("trace-snap", on);
  $("rv-snap").setAttribute("aria-pressed", String(on));
  if (!on) { state.snap = null; drawLive(); }
}
function setOrtho(on) {
  state.ortho = on;
  $("rv-ortho").setAttribute("aria-pressed", String(on));
}
$("rv-snap").addEventListener("click", () => setSnap(!state.snapOn));
$("rv-ortho").addEventListener("click", () => setOrtho(!state.ortho));
for (const input of document.querySelectorAll("[data-snap]")) {
  input.checked = !!(state.snapMask & Number(input.dataset.snap));
  input.addEventListener("change", () => {
    state.snapMask = [...document.querySelectorAll("[data-snap]")].reduce((m, i) => i.checked ? m | Number(i.dataset.snap) : m, 8);
    store.set("trace-snap-mask", state.snapMask);
  });
}

const units = $("rv-units");
units.replaceChildren(...Object.entries(G.UNIT_SYSTEMS).map(([key, system]) => new Option(system.label, key)));
units.value = state.units;
units.addEventListener("change", () => { state.units = units.value; store.set("trace-units", state.units); refresh(); });
for (const id of ["rv-depth", "rv-depth-unit"]) {
  const key = "trace-" + id;
  const saved = store.get(key, null);
  if (saved !== null) $(id).value = saved;
  $(id).addEventListener("change", () => store.set(key, $(id).value));
}

const typing = target => target.closest?.("input, textarea, select, [contenteditable]") && target.type !== "checkbox";
document.addEventListener("keydown", event => {
  if (dialog.open || $("rv-keys-dialog").open) return;
  if (typing(event.target)) { if (event.key === "Escape") event.target.blur(); return; }
  const key = event.key.toLowerCase();
  const ctrl = event.ctrlKey || event.metaKey;
  if (event.key === "Shift") { state.shift = true; drawLive(); }
  if (ctrl) {
    const action = { z: event.shiftKey ? redo : undo, y: redo, c: copySelected, v: paste }[key];
    if (action) { event.preventDefault(); action(); }
    return;
  }
  if (event.key === " ") { event.preventDefault(); viewer.spaceDown = true; $("rv-viewport").classList.add("rv-space"); return; }
  if (event.key === "Escape") { state.draft.length ? cancelDraft() : state.tool !== "select" ? setTool("select") : selectItem(null); return; }
  if (event.key === "Enter") { event.preventDefault(); finish(); return; }
  if (event.key === "Backspace") { event.preventDefault(); if (state.draft.length) { state.draft.pop(); drawLive(); } return; }
  if (event.key === "Delete") { deleteSelected(); return; }
  if (event.key === "F3") { event.preventDefault(); setSnap(!state.snapOn); return; }
  if (event.key === "F8") { event.preventDefault(); setOrtho(!state.ortho); return; }
  if (event.key === "PageDown" || event.key === "PageUp") {
    event.preventDefault();
    if (!state.job) return;
    const next = state.page + (event.key === "PageDown" ? 1 : -1);
    if (state.job.pages[next]) choosePage(next);
    return;
  }
  if (event.key === "?") { COMMANDS.shortcuts(); return; }
  if (key === "f") { viewer.fit(); return; }
  if (key === "+" || key === "=") { viewer.zoomBy(1.25); return; }
  if (key === "-") { viewer.zoomBy(.8); return; }
  if (KEYS[key] && state.job && !event.altKey) setTool(KEYS[key]);
});
document.addEventListener("keyup", event => {
  if (event.key === "Shift") { state.shift = false; drawLive(); }
  if (event.key === " ") { viewer.spaceDown = false; $("rv-viewport").classList.remove("rv-space"); }
});

// Dock height drag.
(() => {
  const handle = document.querySelector(".rv-dock-resize");
  const saved = store.get("trace-dock-height", null);
  if (saved) document.body.style.setProperty("--dock-h", saved + "px");
  handle.addEventListener("pointerdown", event => {
    handle.setPointerCapture(event.pointerId);
    const move = e => {
      const height = Math.max(90, Math.min(window.innerHeight * .7, window.innerHeight - e.clientY - 26));
      document.body.style.setProperty("--dock-h", height + "px");
    };
    const up = e => {
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", up);
      store.set("trace-dock-height", parseInt(getComputedStyle(document.body).getPropertyValue("--dock-h")));
      viewer.apply();
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", up);
  });
})();

// File open, drag-and-drop.
$("rv-file").addEventListener("change", event => { openFile(event.target.files[0]); event.target.value = ""; });
const wrap = document.querySelector(".rv-canvas-wrap");
wrap.addEventListener("dragover", event => { event.preventDefault(); wrap.classList.add("rv-drop"); });
wrap.addEventListener("dragleave", () => wrap.classList.remove("rv-drop"));
wrap.addEventListener("drop", event => {
  event.preventDefault();
  wrap.classList.remove("rv-drop");
  const file = [...event.dataTransfer.files].find(f => f.type === "application/pdf" || f.name.toLowerCase().endsWith(".pdf"));
  if (file) openFile(file); else toast("Drop a PDF file.");
});

// ---- start ----------------------------------------------------------------------------------------------------
for (const name of ["pages", "props", "dock"]) if (store.get("trace-panel-" + name, true) === false) togglePanel(name);
setSnap(state.snapOn);
document.querySelector(`[data-tab="${store.get("trace-tab", "home")}"]`)?.click();
setTool("select");
renderProps();
const params = new URLSearchParams(location.search);
if (params.get("job")) {
  $("rv-empty").hidden = true;
  $("rv-page-status").textContent = "Opening drawing…";
  request(API + "/" + encodeURIComponent(params.get("job")))
    .then(job => openJob(job, Number(params.get("page")) || 0))
    .catch(error => { $("rv-empty").hidden = false; $("rv-page-status").textContent = ""; toast(error.message); });
}
window.traceReview = { state, viewer };  // for debugging in the browser console
