// Bottom Markups list: sortable, filterable table of every markup and measurement, inline status, grouped totals.
import { KINDS } from "./render.js";
import { formatQuantity } from "./geometry.js";

const $ = id => document.getElementById(id);
const STATUSES = ["Open", "In Review", "Resolved", "Rejected"];
const ADDITIVE = new Set(["length", "polylength", "area", "perimeter", "volume", "count"]);

export class Dock {
  constructor({ select, status }) {
    this.handlers = { select, status };
    this.sort = { key: "index", dir: 1 };
    for (const id of ["rv-filter", "rv-filter-status", "rv-filter-type", "rv-filter-scope", "rv-show-totals"]) {
      $(id).addEventListener("input", () => this.draw());
    }
    document.querySelector("#rv-table thead").addEventListener("click", event => {
      const key = event.target.closest("th")?.dataset.sort;
      if (!key) return;
      this.sort = { key, dir: this.sort.key === key ? -this.sort.dir : 1 };
      this.draw();
    });
    $("rv-table").querySelector("tbody").addEventListener("click", event => {
      if (event.target.closest("select")) return;
      const row = event.target.closest("tr[data-id]");
      if (row) this.handlers.select(row.dataset.id);
    });
    $("rv-table").querySelector("tbody").addEventListener("change", event => {
      const select = event.target.closest("select[data-status]");
      if (select) this.handlers.status(select.dataset.status, select.value);
    });
  }

  refresh(job, page, selected, units) {
    Object.assign(this, { job, page, selected, units });
    this.draw();
  }

  rows() {
    const query = $("rv-filter").value.trim().toLowerCase();
    const status = $("rv-filter-status").value, type = $("rv-filter-type").value;
    const pageOnly = $("rv-filter-scope").value === "page";
    const scales = new Map(this.job.scales.map(scale => [scale.id, scale.name]));
    return this.job.items.map((item, index) => ({
      item, index: index + 1, page: item.page + 1, kind: KINDS[item.kind]?.label || item.kind, name: item.name,
      value: item.value ?? null, scale: scales.get(item.scale_id) || "", status: item.status || "Open",
      author: item.author || "", created: item.created || 0, comment: item.comment || "",
    })).filter(row =>
      (!pageOnly || row.item.page === this.page) && (!status || row.status === status)
      && (!type || (type === "measure") === !!KINDS[row.item.kind]?.measure)
      && (!query || [row.name, row.comment, row.author, row.kind].join(" ").toLowerCase().includes(query)));
  }

  draw() {
    if (!this.job) return;
    const rows = this.rows();
    const { key, dir } = this.sort;
    rows.sort((a, b) => (a[key] > b[key] ? 1 : a[key] < b[key] ? -1 : a.index - b.index) * dir);
    for (const th of document.querySelectorAll("#rv-table th")) {
      th.setAttribute("aria-sort", th.dataset.sort === key ? (dir > 0 ? "ascending" : "descending") : "none");
    }
    const body = $("rv-table").querySelector("tbody");
    body.replaceChildren(...rows.map(row => {
      const tr = document.createElement("tr");
      tr.dataset.id = row.item.id;
      if (row.item.id === this.selected) tr.setAttribute("aria-selected", "true");
      const cells = [row.index, row.page, row.kind, row.name, formatQuantity(row.value, row.item.unit, this.units), row.scale,
        null, row.author, row.created ? new Date(row.created * 1000).toLocaleDateString() : "", row.comment];
      cells.forEach((text, i) => {
        const td = document.createElement("td");
        if (i === 6) {
          const select = document.createElement("select");
          select.dataset.status = row.item.id;
          select.className = "rv-status-" + row.status.replace(" ", "-").toLowerCase();
          select.setAttribute("aria-label", "Status of " + row.name);
          select.append(...STATUSES.map(s => new Option(s, s, false, s === row.status)));
          td.append(select);
        } else {
          td.textContent = text;
          if (i === 4) td.className = "rv-num";
          if (i === 2) td.style.setProperty("--kind", KINDS[row.item.kind]?.color || "#888");
          if (i === 2) td.classList.add("rv-kind");
        }
        tr.append(td);
      });
      return tr;
    }));
    $("rv-dock-empty").hidden = rows.length > 0;
    $("rv-dock-count").textContent = rows.length + " of " + this.job.items.length;

    const showTotals = $("rv-show-totals").checked;
    $("rv-totals").hidden = !showTotals;
    $("rv-table").hidden = showTotals;
    if (!showTotals) return;
    const totals = new Map();
    for (const row of rows) {
      if (!ADDITIVE.has(row.item.kind) || row.value === null) continue;
      const group = JSON.stringify([row.name.toLowerCase(), row.item.kind]);
      const total = totals.get(group) || { name: row.name, kind: row.kind, unit: row.item.unit, value: 0, count: 0 };
      total.value += row.value;
      total.count += 1;
      totals.set(group, total);
    }
    $("rv-totals").querySelector("tbody").replaceChildren(...[...totals.values()].map(total => {
      const tr = document.createElement("tr");
      for (const [i, text] of [total.name, total.kind, formatQuantity(total.value, total.unit, this.units), total.count].entries()) {
        const td = document.createElement("td");
        td.textContent = text;
        if (i === 2) td.className = "rv-num";
        tr.append(td);
      }
      return tr;
    }));
    $("rv-dock-empty").hidden = totals.size > 0;
  }
}
