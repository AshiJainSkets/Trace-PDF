// Page canvas: a whole-page raster plus a sharp crop of the visible area, with SVG markup layers on top, all
// sitting in one transformed "stage" in PDF points. Panning only changes the CSS transform (no redraw), so large
// ARCH E / A0 sheets stay smooth. Only the small "live" layer (handles, snap glyph, rubber band) is redrawn on zoom.
const SVG = "http://www.w3.org/2000/svg";

export class Viewer {
  constructor(viewport, handlers) {
    this.viewport = viewport;
    this.handlers = handlers;            // { down, move, up, leave, dblclick, context, zoomed }
    this.view = { x: 0, y: 0, scale: 1 };
    this.panTool = false;
    this.ready = false;
    viewport.innerHTML = `<div class="rv-stage" hidden><img class="rv-preview" alt="" draggable="false">
      <img class="rv-detail" alt="" draggable="false" hidden>
      <svg class="rv-svg" aria-hidden="true"><g class="rv-marks"></g><g class="rv-live"></g></svg></div>`;
    this.stage = viewport.querySelector(".rv-stage");
    this.preview = viewport.querySelector(".rv-preview");
    this.detail = viewport.querySelector(".rv-detail");
    this.svg = viewport.querySelector(".rv-svg");
    this.marks = viewport.querySelector(".rv-marks");
    this.live = viewport.querySelector(".rv-live");

    new ResizeObserver(() => this.fitMode ? this.fit() : this.apply()).observe(viewport);
    viewport.addEventListener("wheel", event => {
      if (!this.ready) return;
      event.preventDefault();
      const box = viewport.getBoundingClientRect();
      const step = Math.exp(-Math.sign(event.deltaY) * Math.min(Math.abs(event.deltaY), 120) / 520);
      this.zoomBy(step, event.clientX - box.left, event.clientY - box.top);
    }, { passive: false });
    viewport.addEventListener("pointerdown", event => this.pointerDown(event));
    viewport.addEventListener("pointermove", event => this.pointerMove(event));
    viewport.addEventListener("pointerup", event => this.pointerUp(event));
    viewport.addEventListener("pointercancel", () => { this.drag = null; this.scheduleDetail(); });
    viewport.addEventListener("pointerleave", () => handlers.leave?.());
    viewport.addEventListener("dblclick", event => this.ready && handlers.dblclick?.(this.toPage(event), event));
    viewport.addEventListener("contextmenu", event => {
      event.preventDefault();
      if (this.ready && !this.rightPanned) handlers.context?.(this.toPage(event), event);
      this.rightPanned = false;
    });
  }

  open(page, url, detailUrl) {
    this.clearDetail();
    Object.assign(this, { page, detailUrl, ready: false, fitMode: true, focusPoints: null });
    this.stage.hidden = true;
    this.stage.style.width = page.width + "px";
    this.stage.style.height = page.height + "px";
    this.svg.setAttribute("viewBox", `0 0 ${page.width} ${page.height}`);
    this.marks.replaceChildren();
    this.live.replaceChildren();
    return new Promise((resolve, reject) => {
      this.preview.onload = () => {
        this.ready = true;
        this.stage.hidden = false;
        this.fit();
        if (this.focusPoints) this.focus(this.focusPoints);
        resolve();
      };
      this.preview.onerror = () => reject(new Error("Could not render this page."));
      this.preview.src = url;
    });
  }

  toPage(event) {
    const box = this.viewport.getBoundingClientRect();
    return [(event.clientX - box.left - this.view.x) / this.view.scale, (event.clientY - box.top - this.view.y) / this.view.scale];
  }

  toScreen([x, y]) {
    return [x * this.view.scale + this.view.x, y * this.view.scale + this.view.y];
  }

  // Pan: middle button, right-drag, Space held (spaceDown set by the app) or the Hand tool.
  pointerDown(event) {
    if (!this.ready) return;
    const pan = event.button === 1 || event.button === 2 || (event.button === 0 && (this.panTool || this.spaceDown));
    if (event.button === 0 || pan) this.viewport.setPointerCapture(event.pointerId);
    if (pan) {
      event.preventDefault();
      this.drag = { id: event.pointerId, x: event.clientX, y: event.clientY, startX: event.clientX, startY: event.clientY, button: event.button };
      this.viewport.classList.add("rv-panning");
      return;
    }
    if (event.button === 0) this.handlers.down?.(this.toPage(event), event);
  }

  pointerMove(event) {
    if (!this.ready) return;
    const drag = this.drag;
    if (drag?.id === event.pointerId) {
      this.view.x += event.clientX - drag.x;
      this.view.y += event.clientY - drag.y;
      drag.x = event.clientX;
      drag.y = event.clientY;
      this.fitMode = false;
      this.apply(false);
      return;
    }
    this.handlers.move?.(this.toPage(event), event);
  }

  pointerUp(event) {
    const drag = this.drag;
    if (drag?.id === event.pointerId) {
      this.drag = null;
      this.viewport.classList.remove("rv-panning");
      // A right-button drag pans; a right click without movement still opens the finish/context action.
      if (drag.button === 2) this.rightPanned = Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) > 4;
      this.scheduleDetail();
      return;
    }
    if (this.ready && event.button === 0) this.handlers.up?.(this.toPage(event), event);
  }

  fit() {
    if (!this.ready || this.viewport.clientWidth < 2) return;
    const { clientWidth: w, clientHeight: h } = this.viewport;
    const scale = Math.min((w - 40) / this.page.width, (h - 40) / this.page.height);
    this.view = { x: (w - this.page.width * scale) / 2, y: (h - this.page.height * scale) / 2, scale };
    this.fitMode = true;
    this.apply();
  }

  focus(points) {
    this.focusPoints = points;
    if (!this.ready || !points.length) return;
    const xs = points.map(p => p[0]), ys = points.map(p => p[1]);
    const [left, right, top, bottom] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    const { clientWidth: w, clientHeight: h } = this.viewport;
    const scale = Math.min(w / Math.max(60, right - left + 80), h / Math.max(60, bottom - top + 80), 6);
    this.view = { x: w / 2 - (left + right) * scale / 2, y: h / 2 - (top + bottom) * scale / 2, scale };
    this.fitMode = false;
    this.focusPoints = null;
    this.apply();
  }

  zoomBy(factor, x = this.viewport.clientWidth / 2, y = this.viewport.clientHeight / 2) {
    if (!this.ready) return;
    const fitScale = Math.min(this.viewport.clientWidth / this.page.width, this.viewport.clientHeight / this.page.height);
    const scale = Math.max(fitScale * .2, Math.min(24, this.view.scale * factor));
    const ratio = scale / this.view.scale;
    this.view = { x: x - (x - this.view.x) * ratio, y: y - (y - this.view.y) * ratio, scale };
    this.fitMode = false;
    this.apply();
  }

  apply(zoomChanged = true) {
    if (!this.ready) return;
    const { x, y, scale } = this.view;
    this.stage.style.transform = `translate(${x}px,${y}px) scale(${scale})`;
    if (zoomChanged && !this.zoomFrame) {
      this.zoomFrame = requestAnimationFrame(() => { this.zoomFrame = 0; this.handlers.zoomed?.(this.view.scale); });
    }
    this.scheduleDetail();
  }

  // ---- sharp crop of the visible area (same API as Overlay Pages) ----
  clearDetail() {
    clearTimeout(this.detailTimer);
    this.detailRequest?.abort();
    if (this.detailObject) URL.revokeObjectURL(this.detailObject);
    Object.assign(this, { detailObject: null, cachedDetail: null, detailKey: null });
    this.detail.hidden = true;
    this.detail.removeAttribute("src");
  }

  scheduleDetail() {
    clearTimeout(this.detailTimer);
    if (this.ready && !this.drag) this.detailTimer = setTimeout(() => this.refreshDetail(), 160);
  }

  async refreshDetail() {
    const { x, y, scale } = this.view;
    const desired = scale * Math.min(devicePixelRatio || 1, 2);
    if (desired <= this.preview.naturalWidth / this.page.width * 1.15) return;
    const { clientWidth: w, clientHeight: h } = this.viewport;
    const maxX = Math.ceil(this.page.width), maxY = Math.ceil(this.page.height);
    const visible = [Math.max(0, Math.floor(-x / scale)), Math.max(0, Math.floor(-y / scale)),
      Math.min(maxX, Math.ceil((w - x) / scale)), Math.min(maxY, Math.ceil((h - y) / scale))];
    if (visible[0] >= visible[2] || visible[1] >= visible[3]) return;
    const pad = Math.ceil(64 / scale);
    const box = [Math.max(0, visible[0] - pad), Math.max(0, visible[1] - pad), Math.min(maxX, visible[2] + pad), Math.min(maxY, visible[3] + pad)];
    const [left, top, right, bottom] = box;
    const a = right - left, b = bottom - top;
    const options = [2, 3, 4, 6, 8, 12, 16, 24].filter(v => Math.max(a, b) * v <= 4096 && a * b * v * v <= 12000000);
    const density = options.find(v => v >= desired) ?? options.at(-1);
    const cached = this.cachedDetail;
    if (!density || (cached?.density >= density && cached.box.every((v, i) => i < 2 ? v <= visible[i] : v >= visible[i]))) return;
    const key = [...box, density].join("/");
    if (key === this.detailKey) return;
    this.detailKey = key;
    this.detailRequest?.abort();
    const controller = this.detailRequest = new AbortController();
    try {
      const response = await fetch(this.detailUrl + "?" + new URLSearchParams({ left, top, right, bottom, scale: density }), { signal: controller.signal });
      if (!response.ok) return;
      const image = URL.createObjectURL(await response.blob());
      if (controller.signal.aborted) { URL.revokeObjectURL(image); return; }
      if (this.detailObject) URL.revokeObjectURL(this.detailObject);
      this.detailObject = image;
      this.cachedDetail = { box, density };
      this.detail.onload = () => {
        Object.assign(this.detail.style, { left: left + "px", top: top + "px",
          width: this.detail.naturalWidth / density + "px", height: this.detail.naturalHeight / density + "px" });
        this.detail.hidden = false;
      };
      this.detail.src = image;
    } catch {
      // The whole-page preview stays usable when a sharp crop is unavailable.
    }
  }
}

export function svg(tag, attributes = {}, text) {
  const node = document.createElementNS(SVG, tag);
  for (const [key, value] of Object.entries(attributes)) if (value !== undefined && value !== null) node.setAttribute(key, value);
  if (text !== undefined) node.textContent = text;
  return node;
}
