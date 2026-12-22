// AJ358: Main page logic: upload and progress, the request list with search/filter, the detail panel, and reviewer actions.
const $ = (id) => document.getElementById(id);
const LABEL = { GREEN: "Verified resolved", RED: "Verified unresolved", YELLOW: "Needs human review", BLUE: "Unreadable / cannot interpret" };
const CHANGE_LABEL = { DELETED: "Deleted", MODIFIED: "Modified", ADDED: "Added", UNCLASSIFIED: "Unverified / other" };
const ACTION_LABEL = { DELETED: "Delete", MODIFIED: "Modify", ADDED: "Add", UNCLASSIFIED: "Other" };
const state = { job: null, reqs: [], sel: null, pair: 0, filters: new Set(["GREEN", "RED", "YELLOW", "BLUE"]), picked: new Set(), cacheBust: Date.now() };

// AJ359: Text from PDFs is untrusted. Everything inserted with innerHTML goes through esc() so a comment can never inject HTML.
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const markThumbSide = $("markup-thumb-side");
const markThumbnails = new PageThumbnails($("markup-pages"), showSheet);
markThumbSide.addEventListener("change", refreshThumbnails);

function refreshThumbnails() {
  if (!state.info) return;
  const side = markThumbSide.value;
  const pages = state.info[side + "_info"] || [];
  const base = "/api/jobs/" + state.job + "/sheets/" + side;
  markThumbnails.set(pages, page => base + "/" + page + ".png?thumbnail=true", activeSheet());
}

window.traceDrawingSources = () => {
  if (state.info?.state !== "done") return [];
  const pair = state.info.pairs?.find(candidate => candidate.index === state.pair);
  return ["marked", "updated"].filter(side => state.info[side + "_info"]?.length).map(side => ({
    id:state.job, side, page:(state.single?.side === side ? state.single.page : pair?.[side + "_page"]) ?? 0,
    preferred:side === markThumbSide.value,
    label:(side === "marked" ? "Marked PDF" : "Updated PDF") + " · " + state.info[side + "_name"]
  }));
};

function activeSheet() {
  const side = markThumbSide.value;
  if (state.single) return state.single.side === side ? state.single.page : null;
  return state.info.pairs?.find(pair => pair.index === state.pair)?.[side + "_page"];
}

function showPair(pair) {
  state.pair = pair;
  state.single = null;
  $("pairSel").value = pair;
  Viewer.setPages(state.job, pair);
  markThumbnails.active(activeSheet());
  drawAllBoxes();
  renderList();
}

function showSheet(page, side = markThumbSide.value) {
  const match = state.info.pairs?.find(pair => pair[side + "_page"] === page);
  if (match) {
    showPair(match.index);
    return;
  }
  state.pair = -1;
  state.single = { side, page };
  $("pairSel").value = "";
  const url = "/api/jobs/" + state.job + "/sheets/" + side + "/" + page + ".png";
  Viewer.setImages(side === "marked" ? url : null, side === "updated" ? url : null);
  markThumbnails.active(activeSheet());
  drawAllBoxes();
  renderList();
}

const showError = (msg) => { $("errorBox").textContent = msg || ""; $("errorBox").hidden = !msg; };

// ---------- Upload and progress ----------
$("btnStart").onclick = async () => {
  showError("");
  const m = $("fMarked").files[0], u = $("fUpdated").files[0];
  if (!m || !u) return showError("Please choose both the marked PDF and the updated PDF.");
  try {
    $("btnStart").disabled = true; $("workspace").hidden = true; $("downloads").hidden = true;
    const { job_id } = await API.upload(m, u);
    state.job = job_id;
    $("progressWrap").hidden = false;
    poll();
  } catch (e) { showError(e.message); $("btnStart").disabled = false; }
};

async function poll() {
  try {
    const j = await API.job(state.job);
    $("progressBar").style.width = (j.progress || 0) + "%";
    $("progressText").textContent = j.message || j.state;
    if (j.state === "error") { showError("Processing failed: " + j.error); $("btnStart").disabled = false; return; }
    if (j.state !== "done") return setTimeout(poll, 800);
    $("btnStart").disabled = false; $("progressWrap").hidden = true;
    await loadAll(j);
  } catch (e) { showError(e.message); $("btnStart").disabled = false; }
}

async function loadAll(j) {
  state.reqs = await API.requests(state.job);
  state.info = j;
  state.single = null;
  state.pair = (j.pairs && j.pairs.length) ? 0 : -1;
  window.dispatchEvent(new Event("trace-drawing-ready"));
  $("workspace").hidden = false; $("downloads").hidden = false;
  $("dlPdf").href = `/api/jobs/${state.job}/download/annotated.pdf`;
  // AJ360: the report link follows the format chosen in the dropdown (xlsx, pdf or csv).
  const setReportLink = () => { $("dlReport").href = `/api/jobs/${state.job}/download/report.${$("dlFormat").value}`; };
  $("dlFormat").onchange = setReportLink; setReportLink();
  $("pairSel").innerHTML = (j.pairs || []).map((p) => `<option value="${p.index}">Marked p${p.marked_page + 1} ↔ Updated p${p.updated_page + 1} (${esc(p.marked_drawing_number)})</option>`).join("");
  const warn = [];
  if ((j.unmatched_marked || []).length) warn.push("Unmatched marked pages: " + j.unmatched_marked.map((x) => x + 1).join(", "));
  if ((j.unmatched_updated || []).length) warn.push("Unmatched updated pages: " + j.unmatched_updated.map((x) => x + 1).join(", "));
  $("summary").innerHTML = `<b>${state.reqs.length}</b> requests · marks accounted ${j.marks_accounted}/${j.marks_total}` + (warn.length ? `<div class="muted">${esc(warn.join(" · "))}</div>` : "");
  refreshThumbnails();
  if (state.pair >= 0) showPair(state.pair);
  else if ((j[markThumbSide.value + "_info"] || []).length) showSheet(0);
  renderChips(); renderList(); drawAllBoxes();
}

$("pairSel").onchange = () => showPair(Number($("pairSel").value));
$("btnFit").onclick = () => Viewer.fit();
$("chkBoxes").onchange = drawAllBoxes;  // AJ361: unticked = clean updated drawing with no result boxes.
$("search").oninput = renderList;

// ---------- List ----------
function renderChips() {
  $("chips").innerHTML = Object.keys(LABEL).map((k) => {
    const n = state.reqs.filter((r) => r.final_status === k).length;
    return `<span class="chip ${k} ${state.filters.has(k) ? "" : "off"}" data-k="${k}" title="${LABEL[k]}">${k} ${n}</span>`;
  }).join("");
  document.querySelectorAll(".chip").forEach((c) => c.onclick = () => { const k = c.dataset.k; state.filters.has(k) ? state.filters.delete(k) : state.filters.add(k); renderChips(); renderList(); drawAllBoxes(); });
}
function visibleReqs() {
  const q = $("search").value.trim().toLowerCase();
  return state.reqs.filter((r) => state.filters.has(r.final_status) && (state.single ? state.single.side === "marked" && r.marked_page === state.single.page : (state.pair < 0 || r.pair_index === state.pair || r.pair_index < 0)) &&
    (!q || [r.id, r.comment_text, r.interpreted, r.original_value, r.requested_value, r.explanation, r.reason, r.evidence, r.found].join(" ").toLowerCase().includes(q)));
}
function renderList() {
  $("reqList").innerHTML = visibleReqs().map((r) => `<li class="${r.final_status} ${state.sel === r.id ? "sel" : ""}" data-id="${r.id}">
      <input type="checkbox" class="pick" ${state.picked.has(r.id) ? "checked" : ""}>
      <div class="t"><b>${r.id}</b><span class="badge ${r.final_status}">${r.final_status}</span>${r.override_status ? " ✎" : ""}
      <small>${esc(r.kind)}${r.ungrouped ? " · ungrouped mark" : ""}</small><small>${esc(r.comment_text || "(no readable text)")}</small></div></li>`).join("");
  document.querySelectorAll("#reqList li").forEach((li) => {
    li.onclick = (e) => { if (e.target.classList.contains("pick")) { e.target.checked ? state.picked.add(li.dataset.id) : state.picked.delete(li.dataset.id); $("btnMerge").disabled = state.picked.size < 2; return; } select(li.dataset.id); };
  });
  $("btnMerge").disabled = state.picked.size < 2;
}
$("btnMerge").onclick = async () => {
  try { await API.send(`/api/jobs/${state.job}/merge`, "POST", { request_ids: [...state.picked] }); state.picked.clear(); await refresh(); } catch (e) { showError(e.message); }
};
async function refresh(keep) {
  state.reqs = await API.requests(state.job); state.cacheBust = Date.now();
  renderChips(); renderList(); drawAllBoxes();
  const j = await API.job(state.job);
  $("summary").innerHTML = `<b>${state.reqs.length}</b> requests · marks accounted ${j.marks_accounted}/${j.marks_total}`;
  if (keep && state.reqs.find((r) => r.id === keep)) select(keep); else { state.sel = null; $("detail").innerHTML = '<p class="muted">Select a review request from the list.</p>'; }
}

// ---------- Boxes and jumping ----------
function approxRect(r) { return r.updated_rect.length ? r.updated_rect : (r.findings && r.findings.mapped_rect) || null; }
function drawAllBoxes() {
  const on = $("chkBoxes").checked, items = [], mk = [];
  for (const r of visibleReqs()) {
    if (r.pair_index !== state.pair) continue;
    const ur = approxRect(r);
    const selected = state.sel === r.id ? " sel" : "";
    const change = r.drawing_change || "UNCLASSIFIED", requested = r.requested_change || "UNCLASSIFIED";
    if (ur) items.push({ rect: ur, status: change, label: selected ? r.id + " · " + CHANGE_LABEL[change] : r.id,
      cls: (change === "UNCLASSIFIED" || !r.updated_rect.length ? "approx" : "") + selected });
    mk.push({ rect: r.target_rect.length ? r.target_rect : r.marked_rect, status: requested,
      label: selected ? r.id + " · " + ACTION_LABEL[requested] + " requested" : r.id, cls: "mk" + selected });
  }
  Viewer.drawBoxes($("boxesU"), on ? items : []);
  Viewer.drawBoxes($("boxesM"), mk);
}
function jump(r) {
  const m = r.target_rect.length ? r.target_rect : r.marked_rect;
  Viewer.center(m, approxRect(r));
}

// ---------- Detail panel ----------
async function select(rid) {
  state.sel = rid; renderList(); drawAllBoxes();
  const r = await API.request(state.job, rid);
  if (r.pair_index >= 0 && r.pair_index !== state.pair) showPair(r.pair_index);
  if (r.pair_index < 0 && (!state.single || state.single.page !== r.marked_page)) showSheet(r.marked_page, "marked");
  jump(r); renderDetail(r);
}
function renderDetail(r) {
  const st = r.final_status, blue = r.status === "BLUE" && !r.override_status;
  const crop = (f) => f ? `<img src="/api/jobs/${state.job}/${f}?t=${state.cacheBust}">` : '<div class="muted">no image</div>';
  $("detail").innerHTML = `
    <h3>${r.id} <span class="badge ${st}">${st} — ${LABEL[st]}</span></h3>
    ${r.override_status ? `<div class="card">Reviewer override by <b>${esc(r.reviewer_name)}</b> on ${esc(r.review_date)}: ${esc(r.override_reason)}<br>Machine verdict was <b>${r.status}</b>.</div>` : ""}
    <dl class="result-evidence">
      <dt>Requested</dt><dd>${esc(r.interpreted || r.comment_text || "Unreadable")}</dd>
      <dt>Found</dt><dd>${esc(r.found || "No verified finding")}</dd>
      <dt>Verdict detail</dt><dd>${esc(r.evidence || r.reason || r.explanation || "")}</dd>
    </dl>
    <div class="crops"><figure>${crop(r.crop_marked)}<figcaption>Marked PDF (client markup visible)</figcaption></figure>
      <figure>${crop(r.crop_updated)}<figcaption>Updated PDF, corresponding area</figcaption></figure></div>
    ${blue ? `<div class="blueBox"><b>Cannot interpret.</b> Interpreted request and verdict are intentionally blank.<br>
      <textarea id="fTrans" placeholder="Type what the markup says, then rerun"></textarea><button id="btnRerunT">Rerun with transcription</button></div>` : ""}
    <div class="row"><div><h4>Original tag/value</h4><input type="text" id="fOrig" value="${esc(r.original_value)}"></div>
      <div><h4>Requested tag/value</h4><input type="text" id="fReq" value="${esc(r.requested_value)}"></div></div>
    <button id="btnSave">Save edits &amp; rerun this request</button>
    <details><summary>Raw findings / coordinates</summary><pre>${esc(JSON.stringify({ marked_rect: r.marked_rect, target_rect: r.target_rect, updated_rect: r.updated_rect, ...r.findings }, null, 1))}</pre></details>
    <h4>Manual status override</h4>
    <div class="row"><select id="oStatus"><option value="">(clear override)</option>${Object.keys(LABEL).map((k) => `<option ${r.override_status === k ? "selected" : ""}>${k}</option>`).join("")}</select></div>
    <input type="text" id="oName" placeholder="Reviewer name" value="${esc(r.reviewer_name)}"><input type="text" id="oReason" placeholder="Reason" value="${esc(r.override_reason)}" style="margin-top:4px">
    <button id="btnOverride" style="margin-top:4px">Apply override</button>`;
  const act = (fn) => async () => { try { showError(""); await fn(); } catch (e) { showError(e.message); } };
  const rerun = (extra) => act(async () => { await API.send(`/api/jobs/${state.job}/requests/${r.id}`, "PATCH", { original_value: $("fOrig").value, requested_value: $("fReq").value, ...extra }); await refresh(r.id); });
  $("btnSave").onclick = rerun({});
  if (blue) $("btnRerunT").onclick = act(async () => { if (!$("fTrans").value.trim()) throw new Error("Type a transcription first."); await rerun({ transcription: $("fTrans").value })(); });
  $("btnOverride").onclick = act(async () => { await API.send(`/api/jobs/${state.job}/requests/${r.id}/override`, "POST", { status: $("oStatus").value, reviewer_name: $("oName").value, reason: $("oReason").value }); await refresh(r.id); });
}

// AJ362: Opening the page as /?job=<id> reloads an earlier job's results (jobs are kept in the database).
const _jobParam = new URLSearchParams(location.search).get("job");
if (_jobParam) { state.job = _jobParam; $("progressWrap").hidden = false; poll(); }
