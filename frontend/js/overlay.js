// AJ#: Drive the overlay upload, independent sheet selection, layers and manual alignment controls.
const byId = (id) => document.getElementById(id);
const thumbSide = byId("overlay-thumb-side");
const thumbnails = new PageThumbnails(byId("overlay-pages"), (page) => {
  if (thumbSide.value === "earlier") {
    earlierPage.value = page;
    selectEarlier();
  } else {
    revisedPage.value = page;
    loadPair();
  }
});

function refreshThumbnails() {
  if (!state.job) return;
  const side = thumbSide.value;
  const base = "/api/overlay/jobs/" + encodeURIComponent(state.job.id);
  thumbnails.set(state.job[side + "_pages"], (page) => base + "/layers/" + side + "/" + page + ".png?thumbnail=true",
    Number((side === "earlier" ? earlierPage : revisedPage).value));
}

thumbSide.addEventListener("change", refreshThumbnails);
const form = byId("revision-form");
const earlierPage = byId("earlier-page");
const revisedPage = byId("revised-page");
const workspace = byId("overlay-workspace");
const createButton = byId("create-overlay");
const fields = {
  x: byId("align-x"),
  y: byId("align-y"),
  angle: byId("align-angle"),
  scale: byId("align-scale"),
};
const adjustments = new Map();
const state = { job: null, pairKey: "", work: null, jobVersion: 0, renderVersion: 0, manual: null };
window.traceDrawingSources = () => {
  if (state.job?.state !== "done") return [];
  return ["earlier", "revised"].map(side => ({
    id:state.job.id, side, page:Number((side === "earlier" ? earlierPage : revisedPage).value),
    preferred:side === thumbSide.value,
    label:(side === "earlier" ? "Earlier PDF" : "Revised PDF") + " · " + state.job[side + "_name"]
  }));
};
const viewer = new OverlayViewer(byId("overlay-canvas"), adjustPosition, loadDetail);

const defaults = (auto) => ({ x: 0, y: 0, angle: 0, scale: 100, auto });

function reportError(message) {
  byId("overlay-error").textContent = message;
  byId("overlay-error").hidden = !message;
}

function resetJob() {
  state.jobVersion += 1;
  state.renderVersion += 1;
  state.work?.abort();
  state.job = null;
  state.manual = null;
  adjustments.clear();
  viewer.clear();
  workspace.hidden = true;
  createButton.disabled = true;
  reportError("");
  return state.jobVersion;
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const body = new FormData();
  body.append("earlier", byId("earlier-file").files[0]);
  body.append("revised", byId("revised-file").files[0]);
  const version = resetJob();
  byId("job-message").textContent = "Uploading revisions…";
  try {
    const { job_id: id } = await API.json("/api/overlay/jobs", { method: "POST", body });
    if (version !== state.jobVersion) return;
    const url = new URL(location.href);
    url.searchParams.set("job", id);
    history.replaceState(null, "", url);
    await poll(id, version);
  } catch (error) {
    if (version === state.jobVersion) jobError(error);
  }
});

async function poll(id, version) {
  try {
    const job = await API.json("/api/overlay/jobs/" + encodeURIComponent(id));
    if (version !== state.jobVersion) return;
    byId("job-message").textContent = job.message;
    if (job.state === "error") {
      jobError(new Error(job.message));
    } else if (job.state === "done") {
      openJob(job);
    } else {
      setTimeout(() => poll(id, version), 800);
    }
  } catch (error) {
    if (version === state.jobVersion) jobError(error);
  }
}

function jobError(error) {
  byId("job-message").textContent = "Choose two PDFs to try again.";
  reportError(error.message);
  createButton.disabled = false;
}

function pageLabel(page) {
  const detail = page.drawing_number || page.title;
  return "Page " + (page.page + 1) + (detail ? " · " + detail : "");
}

function fillSheets(select, pages) {
  select.replaceChildren(...pages.map((page) => new Option(pageLabel(page), page.page)));
}

function matchFor(earlier) {
  return state.job.matches.find((match) => match.earlier_page === earlier);
}

function openJob(job) {
  state.job = job;
  byId("job-message").textContent =
    job.earlier_name + " (" + job.earlier_pages.length + " pages) / " +
    job.revised_name + " (" + job.revised_pages.length + " pages) · " + job.matches.length + " suggested pairs";
  fillSheets(earlierPage, job.earlier_pages);
  fillSheets(revisedPage, job.revised_pages);
  const match = job.matches[0];
  earlierPage.value = match?.earlier_page ?? 0;
  revisedPage.value = match?.revised_page ?? 0;
  const unmatched = [];
  if (job.unmatched_earlier.length) unmatched.push("Earlier: " + job.unmatched_earlier.map((page) => page + 1).join(", "));
  if (job.unmatched_revised.length) unmatched.push("Revised: " + job.unmatched_revised.map((page) => page + 1).join(", "));
  byId("unmatched-message").textContent = "Unmatched pages — " + unmatched.join(" · ");
  byId("unmatched-message").hidden = !unmatched.length;
  workspace.hidden = false;
  window.dispatchEvent(new Event("trace-drawing-ready"));
  refreshThumbnails();
  createButton.disabled = false;
  loadPair();
}

function selectEarlier() {
  const match = matchFor(Number(earlierPage.value));
  if (match) revisedPage.value = match.revised_page;
  loadPair();
}
earlierPage.addEventListener("change", selectEarlier);
revisedPage.addEventListener("change", loadPair);
for (const [id, step] of [["previous-sheet", -1], ["next-sheet", 1]]) {
  byId(id).addEventListener("click", () => {
    earlierPage.selectedIndex += step;
    selectEarlier();
  });
}

async function loadRaster(url, color, signal) {
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error("A sheet image could not be loaded. Select the sheets again to retry.");
  const bitmap = await createImageBitmap(await response.blob());
  try {
    return OverlayViewer.tint(bitmap, color);
  } finally {
    bitmap.close();
  }
}

async function loadLayer(base, side, page, color, signal) {
  const image = await loadRaster(base + "/layers/" + side + "/" + page.page + ".png", color, signal);
  return { ...page, image, color, detailUrl: base + "/detail/" + side + "/" + page.page + ".png" };
}

function loadDetail(page, box, scale, signal) {
  const [left, top, right, bottom] = box;
  const query = new URLSearchParams({ left, top, right, bottom, scale });
  return loadRaster(page.detailUrl + "?" + query, page.color, signal);
}

async function loadPair() {
  const version = ++state.renderVersion;
  state.work?.abort();
  state.work = new AbortController();
  const { signal } = state.work;
  const earlier = Number(earlierPage.value);
  const revised = Number(revisedPage.value);
  thumbnails.active(thumbSide.value === "earlier" ? earlier : revised);
  byId("previous-sheet").disabled = earlierPage.selectedIndex === 0;
  byId("next-sheet").disabled = earlierPage.selectedIndex === earlierPage.options.length - 1;
  const base = "/api/overlay/jobs/" + encodeURIComponent(state.job.id);
  const match = matchFor(earlier);
  const suggested = match?.revised_page === revised;
  const pairMessage = byId("pair-message");
  pairMessage.textContent = suggested
    ? (match.by_number ? "Matched by drawing number." : "Suggested sheet match · " + Math.round(match.score * 100) + "% match score. Check the drawing numbers.")
    : "Manual sheet pairing. Check that these pages show the same drawing.";
  pairMessage.dataset.warning = String(!suggested);
  byId("alignment-message").textContent = "Checking alignment…";
  byId("alignment-message").dataset.warning = "false";
  const message = byId("drawing-message");
  message.textContent = "Loading sheet images…";
  message.hidden = false;
  state.manual = null;
  enableAlignment(false, false);
  viewer.clear();
  reportError("");

  try {
    const [oldLayer, newLayer, alignment] = await Promise.all([
      loadLayer(base, "earlier", state.job.earlier_pages[earlier], [189, 54, 83], signal),
      loadLayer(base, "revised", state.job.revised_pages[revised], [32, 125, 180], signal),
      API.json(base + "/alignment/" + earlier + "/" + revised, { signal }).catch(() => null),
    ]);
    if (version !== state.renderVersion) return;

    state.pairKey = earlier + "/" + revised;
    state.manual = adjustments.get(state.pairKey) || defaults(Boolean(alignment?.ok && suggested));
    state.autoAvailable = Boolean(alignment?.ok);
    syncInputs();
    enableAlignment(true, state.autoAvailable);
    const status = byId("alignment-message");
    if (alignment?.ok) {
      status.textContent = "Automatic alignment available · " + Math.round(alignment.score * 100) + "% linework agreement.";
    } else {
      status.textContent = "Automatic alignment was inconclusive. Adjust the revised layer by eye.";
    }
    status.dataset.warning = String(!alignment?.ok);
    viewer.show(oldLayer, newLayer, alignment?.matrix, viewSettings());
    message.hidden = true;
  } catch (error) {
    if (version !== state.renderVersion) return;
    message.textContent = "Sheet images unavailable";
    byId("alignment-message").textContent = "Alignment unavailable until images load.";
    reportError(error.message);
  }
}

function enableAlignment(ready, automatic) {
  byId("use-auto").disabled = !automatic;
  for (const element of [...Object.values(fields), byId("drag-revised"), byId("reset-alignment")]) {
    element.disabled = !ready;
  }
}

function syncInputs() {
  for (const [name, field] of Object.entries(fields)) {
    field.value = Math.round(state.manual[name] * 10) / 10;
  }
  byId("use-auto").checked = state.manual.auto;
}

function viewSettings() {
  const drag = byId("drag-revised").checked;
  byId("viewer-help").textContent = drag ? "Scroll to zoom · Drag the revised layer to align" : "Scroll to zoom · Drag to pan";
  return {
    ...state.manual,
    drag,
    showEarlier: byId("show-earlier").checked,
    showRevised: byId("show-revised").checked,
    earlierOpacity: Number(byId("earlier-opacity").value),
    revisedOpacity: Number(byId("revised-opacity").value),
  };
}

function refreshControls() {
  if (!state.manual) return;
  adjustments.set(state.pairKey, state.manual);
  viewer.update(viewSettings());
}

function clamp(value, field) {
  return Math.max(Number(field.min), Math.min(Number(field.max), value));
}

function adjustPosition(dx, dy) {
  state.manual.x = clamp(state.manual.x + dx, fields.x);
  state.manual.y = clamp(state.manual.y + dy, fields.y);
  syncInputs();
  refreshControls();
}

for (const [name, field] of Object.entries(fields)) {
  field.addEventListener("input", () => {
    if (!Number.isFinite(field.valueAsNumber)) return;
    state.manual[name] = clamp(field.valueAsNumber, field);
    refreshControls();
  });
  field.addEventListener("change", syncInputs);
}
byId("use-auto").addEventListener("change", (event) => {
  state.manual.auto = event.target.checked;
  refreshControls();
});
byId("drag-revised").addEventListener("change", refreshControls);
byId("reset-alignment").addEventListener("click", () => {
  const match = matchFor(Number(earlierPage.value));
  state.manual = defaults(state.autoAvailable && match?.revised_page === Number(revisedPage.value));
  byId("drag-revised").checked = false;
  syncInputs();
  refreshControls();
  viewer.fit();
});
for (const side of ["earlier", "revised"]) {
  byId("show-" + side).addEventListener("change", refreshControls);
  const slider = byId(side + "-opacity");
  slider.addEventListener("input", () => {
    byId(side + "-value").value = slider.value + "%";
    refreshControls();
  });
}
byId("overlay-fit").addEventListener("click", () => viewer.fit());
byId("overlay-minus").addEventListener("click", () => viewer.zoom(1 / 1.25));
byId("overlay-plus").addEventListener("click", () => viewer.zoom(1.25));

const savedJob = new URLSearchParams(location.search).get("job");
if (savedJob) {
  const version = resetJob();
  byId("job-message").textContent = "Opening saved overlay…";
  poll(savedJob, version);
}
