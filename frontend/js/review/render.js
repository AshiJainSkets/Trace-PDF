// Draws saved markups and the live draft as SVG in PDF points. Stroke widths and text are paper sizes, so they
// scale with zoom like a printed markup (and need no redraw when panning or zooming).
import { svg } from "./viewer.js";
import { centroid, formatQuantity, dist } from "./geometry.js";

// label, default style, and how the geometry closes. "measure" kinds carry a quantity.
export const KINDS = {
  length:     { label: "Length",      color: "#e8590c", measure: true },
  polylength: { label: "Polylength",  color: "#e8590c", measure: true },
  area:       { label: "Area",        color: "#1971c2", fill: "#1971c2", opacity: .22, measure: true, closed: true },
  perimeter:  { label: "Perimeter",   color: "#2f9e44", measure: true, closed: true },
  volume:     { label: "Volume",      color: "#7048e8", fill: "#7048e8", opacity: .22, measure: true, closed: true },
  count:      { label: "Count",       color: "#c2255c", measure: true },
  dimension:  { label: "Dimension",   color: "#e8590c", measure: true },
  angular:    { label: "Angle",       color: "#0c8599", measure: true },
  radius:     { label: "Radius",      color: "#0c8599", measure: true },
  diameter:   { label: "Diameter",    color: "#0c8599", measure: true },
  coordinate: { label: "Spot",        color: "#0c8599", measure: true },
  label:      { label: "Text",        color: "#e03131", font: 12 },
  leader:     { label: "Callout",     color: "#e03131", font: 12 },
  cloud:      { label: "Cloud",       color: "#e03131", closed: true },
  rectangle:  { label: "Rectangle",   color: "#e03131", closed: true },
  ellipse:    { label: "Ellipse",     color: "#e03131", closed: true },
  polygon:    { label: "Polygon",     color: "#e03131", closed: true },
  polyline:   { label: "Polyline",    color: "#e03131" },
  arrow:      { label: "Arrow",       color: "#e03131" },
  highlight:  { label: "Highlight",   color: "#fab005", fill: "#fab005", opacity: .38, closed: true },
};

export function styleOf(item) {
  const base = KINDS[item.kind] || { color: "#e03131" };
  const style = item.style || {};
  return {
    color: style.color || base.color,
    fill: style.fill ?? base.fill ?? null,
    width: style.width ?? (item.kind === "highlight" ? 0 : 1.5),
    opacity: style.opacity ?? base.opacity ?? .2,
    font: style.font ?? base.font ?? 10,
  };
}

// Visible outline as a point list (rectangles and ellipses are stored as two opposite corners).
export function outline(item) {
  const p = item.points;
  if (p.length < 2) return p;
  if (["rectangle", "cloud", "highlight", "scale-region", "ellipse"].includes(item.kind)) {
    const [[x0, y0], [x1, y1]] = p;
    if (item.kind === "ellipse") {
      return Array.from({ length: 48 }, (_, i) => {
        const a = i * Math.PI / 24;
        return [(x0 + x1) / 2 + (x1 - x0) * Math.cos(a) / 2, (y0 + y1) / 2 + (y1 - y0) * Math.sin(a) / 2];
      });
    }
    // Clockwise on screen, so cloud scallops bulge outwards.
    const [l, r, t, b] = [Math.min(x0, x1), Math.max(x0, x1), Math.min(y0, y1), Math.max(y0, y1)];
    return [[l, t], [r, t], [r, b], [l, b]];
  }
  return p;
}

export const isClosed = item => !!KINDS[item.kind]?.closed || item.kind === "scale-region";

function cloudPath(points, bump) {
  const pts = [...points];
  // Make the loop clockwise on screen (positive shoelace with y down) so sweep-flag 1 bulges outwards.
  let sum = 0;
  for (let i = 0; i < pts.length; i++) { const a = pts[i], b = pts[(i + 1) % pts.length]; sum += a[0] * b[1] - b[0] * a[1]; }
  if (sum < 0) pts.reverse();
  let d = "M " + pts[0].join(" ");
  for (let i = 0; i < pts.length; i++) {
    const a = pts[i], b = pts[(i + 1) % pts.length];
    const n = Math.max(1, Math.round(dist(a, b) / bump));
    for (let j = 1; j <= n; j++) {
      const end = [a[0] + (b[0] - a[0]) * j / n, a[1] + (b[1] - a[1]) * j / n];
      const r = dist(a, b) / n / 2;
      d += ` A ${r} ${r} 0 0 1 ${end[0]} ${end[1]}`;
    }
  }
  return d + " Z";
}

function arrowHead(from, to, size, colour) {
  const angle = Math.atan2(to[1] - from[1], to[0] - from[0]);
  const wing = offset => [to[0] - size * Math.cos(angle + offset), to[1] - size * Math.sin(angle + offset)];
  return svg("polygon", { points: [to, wing(.42), wing(-.42)].map(p => p.join(",")).join(" "), fill: colour });
}

function label(text, [x, y], size, colour, anchor = "middle") {
  return svg("text", { x, y, "font-size": size, fill: colour, "text-anchor": anchor, "dominant-baseline": "middle",
    class: "rv-label" }, text);
}

function multiline(text, [x, y], size, colour) {
  const node = svg("text", { x, y, "font-size": size, fill: colour, class: "rv-label rv-note" });
  text.split("\n").forEach((line, i) => node.append(svg("tspan", { x, dy: i ? size * 1.2 : 0 }, line || " ")));
  return node;
}

// Text placed along the longest segment (lengths) or at the centre (areas).
function quantityAnchor(item, points) {
  if (isClosed(item)) return centroid(points);
  let best = 0, at = points[0];
  for (let i = 1; i < points.length; i++) {
    const d = dist(points[i - 1], points[i]);
    if (d >= best) { best = d; at = [(points[i - 1][0] + points[i][0]) / 2, (points[i - 1][1] + points[i][1]) / 2]; }
  }
  return at;
}

export function render(item, { units = "metric", draft = false, value, minWidth = 0 } = {}) {
  const style = styleOf(item);
  const colour = style.color;
  const g = svg("g", { "data-id": item.id, class: draft ? "rv-item rv-draft" : "rv-item" });
  const points = item.points;
  const shown = outline(item);
  const width = Math.max(style.width, minWidth, .01);  // minWidth keeps hairlines visible when zoomed out
  const text = value ?? (item.value !== undefined ? formatQuantity(item.value, item.unit, units) : "");

  if (item.kind === "count") {
    const r = Math.max(5, style.font * .75);
    points.forEach((p, i) => {
      g.append(svg("circle", { cx: p[0], cy: p[1], r, fill: colour, stroke: "#fff", "stroke-width": r * .18 }));
      g.append(svg("text", { x: p[0], y: p[1], "font-size": r * 1.05, fill: "#fff", "text-anchor": "middle",
        "dominant-baseline": "central", class: "rv-badge" }, String(i + 1)));
    });
    return g;
  }
  if (item.kind === "label") {
    if (points[0]) g.append(multiline(item.name || "Text", [points[0][0], points[0][1]], style.font, colour));
    return g;
  }
  if (item.kind === "coordinate") {
    const p = points[0];
    g.append(svg("circle", { cx: p[0], cy: p[1], r: 2.5, fill: colour }));
    g.append(label(`X ${p[0].toFixed(1)}  Y ${p[1].toFixed(1)} pt`, [p[0] + 5, p[1] - 6], style.font, colour, "start"));
    return g;
  }
  if (shown.length < 2) {
    if (points[0]) g.append(svg("circle", { cx: points[0][0], cy: points[0][1], r: 2, fill: colour }));
    return g;
  }
  const closed = isClosed(item) && shown.length > 2;
  const common = { stroke: colour, "stroke-width": width, "stroke-linejoin": "round", "stroke-linecap": "round",
    fill: closed && style.fill ? style.fill : "none", "fill-opacity": style.opacity };
  if (item.kind === "highlight") Object.assign(common, { stroke: "none", class: "rv-highlight" });
  if (item.kind === "scale-region") Object.assign(common, { stroke: "#9b5400", "stroke-dasharray": "6 4", fill: "none", "stroke-width": 1 });
  const shape = item.kind === "cloud" && shown.length > 2
    ? svg("path", { ...common, d: cloudPath(shown, Math.max(10, width * 8)) })
    : svg(closed ? "polygon" : "polyline", { ...common, points: shown.map(p => p.join(",")).join(" ") });
  if (draft) shape.setAttribute("stroke-dasharray", "6 4");
  g.append(shape);

  const head = Math.max(6, width * 5);
  if (item.kind === "arrow" || item.kind === "leader") g.append(arrowHead(points.at(-2), points.at(-1), head, colour));
  if (item.kind === "dimension") {
    g.append(arrowHead(points[0], points[1], head, colour), arrowHead(points[1], points[0], head, colour));
  }
  if (item.kind === "leader" && !draft) {
    g.append(multiline(item.name || "Callout", [points[0][0] - 2, points[0][1] - style.font * .4], style.font, colour));
  }
  if (item.kind === "angular" && points.length === 3) {
    const [a, v, b] = points;
    const r = Math.min(dist(a, v), dist(b, v)) * .3;
    const at = p => { const k = r / dist(p, v); return [v[0] + (p[0] - v[0]) * k, v[1] + (p[1] - v[1]) * k]; };
    const cross = (a[0] - v[0]) * (b[1] - v[1]) - (a[1] - v[1]) * (b[0] - v[0]);
    g.append(svg("path", { d: `M ${at(a).join(" ")} A ${r} ${r} 0 0 ${cross > 0 ? 1 : 0} ${at(b).join(" ")}`,
      fill: "none", stroke: colour, "stroke-width": width }));
  }
  if (text && KINDS[item.kind]?.measure) {
    const anchor = item.kind === "angular" ? points[1] : quantityAnchor(item, points);
    g.append(label(text, [anchor[0], anchor[1] - (closed ? 0 : style.font * .8)], style.font, colour));
  }
  return g;
}
