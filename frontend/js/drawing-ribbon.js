// "Drawing" entry on Markup Comparison and Overlay Pages: opens the selected comparison sheet in the Review &
// Takeoff workspace in its own window, so the comparison stays exactly where it was.
(() => {
  const nav = document.querySelector(".tool-links");
  if (!nav) return;
  const wrap = document.createElement("span");
  wrap.className = "drawing-nav";
  wrap.innerHTML = `<button type="button" class="drawing-nav-button" aria-haspopup="menu" aria-expanded="false">Drawing ▾</button>
    <div class="drawing-menu" role="menu" hidden></div>`;
  nav.querySelector('a[href="/"]').after(wrap);
  const button = wrap.querySelector("button"), menu = wrap.querySelector("div");

  async function open(source) {
    const tab = window.open("", "_blank");  // opened inside the click so it is not treated as a pop-up
    try {
      const response = await fetch("/api/takeoff/jobs/source/" + encodeURIComponent(source.id) + "/" + source.side, { method: "POST" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Could not open this drawing.");
      tab.location = "/review.html?" + new URLSearchParams({ job: data.id, page: source.page });
    } catch (error) {
      tab?.close();
      alert(error.message);
    }
  }

  function toggle(show) {
    menu.hidden = !show;
    button.setAttribute("aria-expanded", String(show));
    if (!show) return;
    // The comparison scripts supply their PDFs once a job has finished loading.
    const sources = window.traceDrawingSources?.() || [];
    menu.replaceChildren(...sources.map(source => {
      const item = document.createElement("button");
      item.type = "button";
      item.setAttribute("role", "menuitem");
      item.textContent = source.label + " · page " + (source.page + 1);
      item.addEventListener("click", () => { toggle(false); open(source); });
      return item;
    }));
    const blank = document.createElement("a");
    blank.href = "/review.html";
    blank.target = "_blank";
    blank.setAttribute("role", "menuitem");
    blank.textContent = "Open a PDF in Review & Takeoff…";
    menu.append(blank);
  }
  button.addEventListener("click", () => toggle(menu.hidden));
  document.addEventListener("click", event => { if (!wrap.contains(event.target)) toggle(false); });
  document.addEventListener("keydown", event => { if (event.key === "Escape") toggle(false); });
})();
