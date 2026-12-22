// AJ#: Tint clean page rasters and draw the registered revisions in visible PDF coordinates.
class OverlayViewer {
  constructor(canvas, adjust, loadDetail) {
    this.canvas = canvas;
    this.context = canvas.getContext("2d");
    this.adjust = adjust;
    this.loadDetail = loadDetail;
    this.pages = null;
    this.settings = null;
    this.view = { x: 0, y: 0, zoom: 1 };
    this.frame = 0;
    this.drag = null;
    this.fitMode = true;

    new ResizeObserver(() => {
      if (this.fitMode && this.pages) this.fit();
      else this.schedule();
    }).observe(canvas);
    canvas.addEventListener("wheel", (event) => {
      if (!this.pages) return;
      event.preventDefault();
      this.zoom(event.deltaY < 0 ? 1.15 : 1 / 1.15, event.offsetX, event.offsetY);
    }, { passive: false });

    canvas.addEventListener("pointerdown", (event) => {
      if (!this.pages || this.drag || event.button !== 0) return;
      canvas.setPointerCapture(event.pointerId);
      this.drag = { id: event.pointerId, x: event.clientX, y: event.clientY };
    });
    canvas.addEventListener("pointermove", (event) => this.move(event));
    for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) {
      canvas.addEventListener(type, (event) => {
        if (this.drag?.id === event.pointerId) {
          this.drag = null;
          this.schedule();
        }
      });
    }
  }

  static tint(bitmap, color) {
    const layer = document.createElement("canvas");
    layer.width = bitmap.width;
    layer.height = bitmap.height;
    const context = layer.getContext("2d", { willReadFrequently: true });
    context.drawImage(bitmap, 0, 0);
    const image = context.getImageData(0, 0, layer.width, layer.height);
    for (let i = 0; i < image.data.length; i += 4) {
      const luminance = .2126 * image.data[i] + .7152 * image.data[i + 1] + .0722 * image.data[i + 2];
      image.data[i] = color[0];
      image.data[i + 1] = color[1];
      image.data[i + 2] = color[2];
      image.data[i + 3] = 255 - luminance;
    }
    context.putImageData(image, 0, 0);
    return layer;
  }

  clear() {
    clearTimeout(this.detailTimer);
    for (const page of Object.values(this.pages || {})) page.pending?.abort();
    this.pages = null;
    this.drag = null;
    this.schedule();
  }

  show(earlier, revised, matrix, settings) {
    this.pages = { earlier, revised };
    this.matrix = matrix;
    this.update(settings);
    this.fit();
  }

  update(settings) {
    this.settings = settings;
    this.canvas.dataset.align = String(settings.drag);
    this.schedule();
  }

  revisedTransform() {
    const { x, y, angle, scale, auto } = this.settings;
    const { width, height } = this.pages.earlier;
    const centreX = width / 2;
    const centreY = height / 2;
    const correction = new DOMMatrix()
      .translate(x + centreX, y + centreY)
      .rotate(angle)
      .scale(scale / 100)
      .translate(-centreX, -centreY);
    if (!auto || !this.matrix) return correction;

    // The server maps earlier to revised. The earlier sheet is fixed on the canvas.
    const [[a, c, e], [b, d, f]] = this.matrix;
    return correction.multiply(new DOMMatrix([a, b, c, d, e, f]).inverse());
  }

  fit() {
    if (!this.pages || this.canvas.clientWidth < 2 || this.canvas.clientHeight < 2) return;
    this.fitMode = true;
    const transform = this.revisedTransform();
    const { earlier, revised } = this.pages;
    const revisedCorners = [
      [0, 0], [revised.width, 0], [0, revised.height], [revised.width, revised.height],
    ].map(([x, y]) => transform.transformPoint({ x, y }));
    const xs = [0, earlier.width, ...revisedCorners.map((point) => point.x)];
    const ys = [0, earlier.height, ...revisedCorners.map((point) => point.y)];
    const left = Math.min(...xs);
    const top = Math.min(...ys);
    const width = Math.max(...xs) - left;
    const height = Math.max(...ys) - top;
    const availableWidth = Math.max(1, this.canvas.clientWidth - 36);
    const availableHeight = Math.max(1, this.canvas.clientHeight - 36);
    const zoom = Math.min(availableWidth / width, availableHeight / height, 5);
    this.view = {
      zoom,
      x: (this.canvas.clientWidth - width * zoom) / 2 - left * zoom,
      y: (this.canvas.clientHeight - height * zoom) / 2 - top * zoom,
    };
    this.schedule();
  }

  zoom(multiplier, x = this.canvas.clientWidth / 2, y = this.canvas.clientHeight / 2) {
    if (!this.pages) return;
    this.fitMode = false;
    const zoom = Math.max(Math.min(.015, this.view.zoom), Math.min(12, this.view.zoom * multiplier));
    const ratio = zoom / this.view.zoom;
    this.view = { zoom, x: x - (x - this.view.x) * ratio, y: y - (y - this.view.y) * ratio };
    this.schedule();
  }

  move(event) {
    if (this.drag?.id !== event.pointerId) return;
    const dx = event.clientX - this.drag.x;
    const dy = event.clientY - this.drag.y;
    this.drag.x = event.clientX;
    this.drag.y = event.clientY;
    if (this.settings.drag) {
      this.adjust(dx / this.view.zoom, dy / this.view.zoom);
    } else {
      this.fitMode = false;
      this.view.x += dx;
      this.view.y += dy;
      this.schedule();
    }
  }

  schedule() {
    if (this.frame) return;
    this.frame = requestAnimationFrame(() => {
      this.frame = 0;
      this.draw();
      this.scheduleDetail();
    });
  }

  draw() {
    const { canvas, context } = this;
    const density = Math.min(devicePixelRatio || 1, 2);
    const width = Math.round(canvas.clientWidth * density);
    const height = Math.round(canvas.clientHeight * density);
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
    context.resetTransform();
    context.clearRect(0, 0, width, height);
    if (!this.pages || !width || !height) return;

    const { earlier, revised } = this.pages;
    const { x, y, zoom } = this.view;
    const transform = this.revisedTransform();
    context.setTransform(density * zoom, 0, 0, density * zoom, density * x, density * y);
    context.globalCompositeOperation = "source-over";
    context.globalAlpha = 1;
    context.fillStyle = "white";
    context.fillRect(0, 0, earlier.width, earlier.height);
    context.save();
    context.transform(transform.a, transform.b, transform.c, transform.d, transform.e, transform.f);
    context.fillRect(0, 0, revised.width, revised.height);
    context.restore();

    context.globalCompositeOperation = "multiply";
    if (this.settings.showEarlier) this.drawLayer(earlier, this.settings.earlierOpacity);
    if (this.settings.showRevised) {
      context.transform(transform.a, transform.b, transform.c, transform.d, transform.e, transform.f);
      this.drawLayer(revised, this.settings.revisedOpacity);
    }
  }

  drawLayer(page, opacity) {
    const ctx = this.context;
    ctx.globalAlpha = opacity / 100;
    const detail = page.detail;
    if (!detail) {
      ctx.drawImage(page.image, 0, 0, page.width, page.height);
      return;
    }
    const [left, top, right, bottom] = detail.box;
    ctx.save();
    ctx.beginPath();
    ctx.rect(0, 0, page.width, page.height);
    ctx.clip();
    ctx.save();
    ctx.beginPath();
    ctx.rect(0, 0, page.width, page.height);
    ctx.rect(left, top, right - left, bottom - top);
    ctx.clip("evenodd");
    ctx.drawImage(page.image, 0, 0, page.width, page.height);
    ctx.restore();
    ctx.drawImage(detail.image, left, top, detail.image.width / detail.scale, detail.image.height / detail.scale);
    ctx.restore();
  }

  scheduleDetail() {
    clearTimeout(this.detailTimer);
    if (!this.pages || this.drag) return;
    this.detailTimer = setTimeout(() => {
      if (this.settings.showEarlier && this.settings.earlierOpacity > 0) {
        this.refreshDetail(this.pages.earlier, new DOMMatrix());
      }
      if (this.settings.showRevised && this.settings.revisedOpacity > 0) {
        this.refreshDetail(this.pages.revised, this.revisedTransform());
      }
    }, 180);
  }

  detailRegion(page, transform) {
    const { x, y, zoom } = this.view;
    const inverse = transform.inverse();
    const { clientWidth, clientHeight } = this.canvas;
    const corners = [[0, 0], [clientWidth, 0], [0, clientHeight], [clientWidth, clientHeight]]
      .map(([cx, cy]) => inverse.transformPoint({ x: (cx - x) / zoom, y: (cy - y) / zoom }));
    const xs = corners.map(point => point.x);
    const ys = corners.map(point => point.y);
    const pageWidth = Math.ceil(page.width);
    const pageHeight = Math.ceil(page.height);
    const visible = [
      Math.max(0, Math.floor(Math.min(...xs))), Math.max(0, Math.floor(Math.min(...ys))),
      Math.min(pageWidth, Math.ceil(Math.max(...xs))), Math.min(pageHeight, Math.ceil(Math.max(...ys))),
    ];
    const [left, top, right, bottom] = visible;
    if (right <= left || bottom <= top) return null;

    const padding = Math.ceil(48 / zoom);
    const box = [
      Math.max(0, left - padding), Math.max(0, top - padding),
      Math.min(pageWidth, right + padding), Math.min(pageHeight, bottom + padding),
    ];
    const width = box[2] - box[0];
    const height = box[3] - box[1];
    const desired = zoom * Math.min(devicePixelRatio || 1, 2) * Math.hypot(transform.a, transform.b);
    const preview = Math.min(page.image.width / page.width, page.image.height / page.height);
    if (desired <= preview * 1.15) return null;

    const scales = [2, 3, 4, 6, 8, 12, 16, 24].filter(scale =>
      width * scale <= 4096 && height * scale <= 4096 && width * height * scale * scale <= 12_000_000
    );
    const scale = scales.find(value => value >= desired) ?? scales.at(-1);
    return scale ? { visible, box, scale } : null;
  }

  async refreshDetail(page, transform) {
    const region = this.detailRegion(page, transform);
    if (!region) return;
    const { visible, box, scale } = region;
    if (page.detail?.scale >= scale && page.detail.box.every((edge, i) =>
      i < 2 ? edge <= visible[i] : edge >= visible[i]
    )) return;

    const key = [...box, scale].join("/");
    if (page.detailKey === key) return;
    page.pending?.abort();
    const request = new AbortController();
    page.pending = request;
    page.detailKey = key;
    try {
      const image = await this.loadDetail(page, box, scale, request.signal);
      if (!request.signal.aborted) {
        page.detail = { image, box, scale };
        this.schedule();
      }
    } catch {
      // Keep the preview visible when a detail request fails.
    }
  }
}
