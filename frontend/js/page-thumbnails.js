// AJ#: Shared, lazy-loading PDF page strip.
class PageThumbnails {
  constructor(element, choose) {
    this.root = element;
    this.choose = choose;
    this.buttons = new Map();
    this.list = element.querySelector(".pdf-pages-list");
    this.jump = element.querySelector(".pdf-pages-jump");
    this.jump.addEventListener("submit", (event) => {
      event.preventDefault();
      const input = this.jump.elements.page;
      const page = Number(input.value) - 1;
      if (this.buttons.has(page)) {
        this.choose(page);
        input.value = "";
      }
    });
  }

  set(pages, imageUrl, selected) {
    this.buttons.clear();
    this.list.replaceChildren();
    this.jump.hidden = pages.length < 2;
    this.jump.elements.page.max = pages.length;
    const rows = document.createDocumentFragment();
    for (const info of pages) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "pdf-page";
      const name = "Page " + (info.page + 1);
      const detail = info.drawing_number || (info.label !== String(info.page + 1) && info.label) || "";
      button.setAttribute("aria-label", detail ? name + ", " + detail : name);
      const image = document.createElement("img");
      image.src = imageUrl(info.page);
      image.loading = "lazy";
      image.decoding = "async";
      image.alt = "";
      const label = document.createElement("span");
      label.textContent = name;
      button.append(image, label);
      button.addEventListener("click", () => this.choose(info.page));
      this.buttons.set(info.page, button);
      rows.append(button);
    }
    this.list.append(rows);
    this.active(null);
    this.active(selected);
  }

  active(page) {
    this.current?.removeAttribute("aria-current");
    this.current = this.buttons.get(page);
    if (!this.current) return;
    this.current.setAttribute("aria-current", "page");
    const target = this.current.getBoundingClientRect();
    const list = this.list.getBoundingClientRect();
    if (target.top < list.top) this.list.scrollTop += target.top - list.top;
    else if (target.bottom > list.bottom) this.list.scrollTop += target.bottom - list.bottom;
  }
}
