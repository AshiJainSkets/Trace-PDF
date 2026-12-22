// AJ363: The synchronised viewer. One shared transform {s,x,y} drives both panes, so zoom and pan always stay together.
// AJ364: The page images are rendered at 1 px per PDF point, so a box in PDF points is simply positioned in CSS pixels.
const Viewer = (() => {
  const st = { s: 0.4, x: 10, y: 24, offU: [0, 0] };  // AJ365: offU shifts the updated pane when a mapped location differs from the marked one.
  const panes = { M: document.getElementById("paneM"), U: document.getElementById("paneU") };
  const stages = { M: document.getElementById("stageM"), U: document.getElementById("stageU") };
  const imgs = { M: document.getElementById("imgM"), U: document.getElementById("imgU") };
  let pageSize = [3370, 2384];

  function apply() {
    for (const k of ["M", "U"]) stages[k].style.setProperty("--inv", 1 / st.s);  // AJ366: lets CSS keep labels and borders the same on-screen size at any zoom.
    stages.M.style.transform = `translate(${st.x}px,${st.y}px) scale(${st.s})`;
    stages.U.style.transform = `translate(${st.x - st.offU[0] * st.s}px,${st.y - st.offU[1] * st.s}px) scale(${st.s})`;
  }
  function fit() {
    const r = panes.M.getBoundingClientRect();
    st.s = Math.min(r.width / pageSize[0], r.height / pageSize[1]) * 0.98;
    st.x = 4; st.y = 22; st.offU = [0, 0];
    apply();
  }
  function setImages(marked, updated) {
    const primary = marked ? imgs.M : imgs.U;
    for (const [img, url] of [[imgs.M, marked], [imgs.U, updated]]) {
      img.onload = img === primary && url ? () => {
        pageSize = [img.naturalWidth, img.naturalHeight];
        fit();
      } : null;
      img.hidden = !url;
      if (url) img.src = url;
      else img.removeAttribute("src");
    }
  }

  function setPages(jobId, pair) {
    const base = "/api/jobs/" + jobId + "/pages/" + pair;
    setImages(base + "/marked.png", base + "/updated.png");
  }
  function center(mrect, urect) {
    // AJ367: Zoom to ~1:1 and centre both panes on their own rectangles (the updated pane gets an offset if the spots differ).
    const r = panes.M.getBoundingClientRect();
    const mc = [(mrect[0] + mrect[2]) / 2, (mrect[1] + mrect[3]) / 2];
    const uc = urect ? [(urect[0] + urect[2]) / 2, (urect[1] + urect[3]) / 2] : mc;
    const size = Math.max(mrect[2] - mrect[0], mrect[3] - mrect[1], 150);
    st.s = Math.max(0.3, Math.min(2, Math.min(r.width, r.height) / (size * 2.2)));
    st.offU = [uc[0] - mc[0], uc[1] - mc[1]];
    st.x = r.width / 2 - mc[0] * st.s; st.y = r.height / 2 - mc[1] * st.s;
    apply();
  }
  function drawBoxes(el, items) {
    // AJ368: items = [{rect, status, label, cls}] in PDF points.
    el.innerHTML = "";
    for (const it of items) {
      const d = document.createElement("div");
      d.className = `box ${it.status} ${it.cls || ""}`;
      d.style.left = it.rect[0] + "px"; d.style.top = it.rect[1] + "px";
      d.style.width = (it.rect[2] - it.rect[0]) + "px"; d.style.height = (it.rect[3] - it.rect[1]) + "px";
      const label = document.createElement("span");
      label.textContent = it.label;
      d.appendChild(label);
      el.appendChild(d);
    }
  }
  // AJ369: Mouse wheel zooms around the cursor; dragging pans.
  for (const k of ["M", "U"]) {
    panes[k].addEventListener("wheel", (e) => {
      e.preventDefault();
      const r = panes[k].getBoundingClientRect(), px = e.clientX - r.left, py = e.clientY - r.top;
      const f = e.deltaY < 0 ? 1.15 : 1 / 1.15, ns = Math.max(0.05, Math.min(6, st.s * f));
      st.x = px - (px - st.x) * ns / st.s; st.y = py - (py - st.y) * ns / st.s; st.s = ns; apply();
    }, { passive: false });
    let drag = null;
    panes[k].addEventListener("mousedown", (e) => { drag = [e.clientX, e.clientY, st.x, st.y]; });
    window.addEventListener("mouseup", () => { drag = null; });
    window.addEventListener("mousemove", (e) => { if (drag) { st.x = drag[2] + e.clientX - drag[0]; st.y = drag[3] + e.clientY - drag[1]; apply(); } });
  }
  return { setPages, setImages, fit, center, drawBoxes, apply };
})();
