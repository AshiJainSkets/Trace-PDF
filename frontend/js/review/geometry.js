// Pure drawing maths for the Review workspace: PDF points in, numbers and strings out. No DOM here, so
// tools/check_geometry.mjs can run it under Node.
export const METRES_PER_PAPER_POINT = 0.0254 / 72;
export const TO_METRES = { mm: .001, cm: .01, m: 1, in: .0254, ft: .3048 };
export const SNAP_NAMES = { 1: "Endpoint", 2: "Midpoint", 4: "Center", 8: "Start point", 16: "Vertex", 32: "Intersection" };

export const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
export const same = (a, b) => a[0] === b[0] && a[1] === b[1];

export function pathLength(points, closed = false) {
  let total = 0;
  for (let i = 1; i < points.length; i++) total += dist(points[i - 1], points[i]);
  return closed && points.length > 2 ? total + dist(points.at(-1), points[0]) : total;
}

export function polygonArea(points) {
  let sum = 0;
  for (let i = 0; i < points.length; i++) {
    const [ax, ay] = points[i], [bx, by] = points[(i + 1) % points.length];
    sum += ax * by - bx * ay;
  }
  return Math.abs(sum) / 2;
}

export function centroid(points) {
  const xs = points.map(p => p[0]), ys = points.map(p => p[1]);
  return [(Math.min(...xs) + Math.max(...xs)) / 2, (Math.min(...ys) + Math.max(...ys)) / 2];
}

// Heading in degrees, counter-clockwise from +X as a drafter reads it (PDF y grows downwards).
export const heading = (a, b) => (Math.atan2(a[1] - b[1], b[0] - a[0]) * 180 / Math.PI + 360) % 360;

export function angleAt(a, vertex, b) {
  const u = [a[0] - vertex[0], a[1] - vertex[1]], w = [b[0] - vertex[0], b[1] - vertex[1]];
  return Math.atan2(Math.abs(u[0] * w[1] - u[1] * w[0]), u[0] * w[0] + u[1] * w[1]) * 180 / Math.PI;
}

// Shift / F8: lock the rubber band to 0°, 45° or 90° steps, keeping the cursor's projected length.
export function ortho(from, to) {
  const step = Math.PI / 4;
  const angle = Math.round(Math.atan2(to[1] - from[1], to[0] - from[0]) / step) * step;
  const length = (to[0] - from[0]) * Math.cos(angle) + (to[1] - from[1]) * Math.sin(angle);
  return [from[0] + length * Math.cos(angle), from[1] + length * Math.sin(angle)];
}

// targets are [x, y, kindBits] from /snap; mask picks the enabled kinds. Ties go to the first (stronger) bit.
export function nearestSnap(point, targets, mask, radius) {
  let best = null, limit = radius;
  for (const target of targets) {
    if (!(target[2] & mask)) continue;
    const gap = Math.hypot(target[0] - point[0], target[1] - point[1]);
    if (gap < limit) { limit = gap; best = target; }
  }
  if (!best) return null;
  const bit = [32, 1, 16, 8, 2, 4].find(value => best[2] & mask & value);
  return { point: [best[0], best[1]], kind: SNAP_NAMES[bit] };
}

export function segmentDistance(point, a, b) {
  const x = b[0] - a[0], y = b[1] - a[1];
  const t = Math.max(0, Math.min(1, ((point[0] - a[0]) * x + (point[1] - a[1]) * y) / (x * x + y * y || 1)));
  return dist(point, [a[0] + t * x, a[1] + t * y]);
}

export function insidePolygon(point, polygon) {
  let inside = false;
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
    const [xi, yi] = polygon[i], [xj, yj] = polygon[j];
    if ((yi > point[1]) !== (yj > point[1]) && point[0] < (xj - xi) * (point[1] - yi) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

export function selfIntersects(points) {
  const n = points.length;
  const cross = (a, b, c) => (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
  for (let i = 0; i < n; i++) {
    for (let j = i + 2; j < n; j++) {
      if (i === 0 && j === n - 1) continue;
      const [a, b, c, d] = [points[i], points[(i + 1) % n], points[j], points[(j + 1) % n]];
      if (cross(a, b, c) * cross(a, b, d) < 0 && cross(c, d, a) * cross(c, d, b) < 0) return true;
    }
  }
  return false;
}

// ---- Scales -------------------------------------------------------------------------------------------------
const ARCH = [["1/16", 192], ["3/32", 128], ["1/8", 96], ["3/16", 64], ["1/4", 48], ["3/8", 32], ["1/2", 24],
  ["3/4", 16], ["1", 12], ["1 1/2", 8], ["3", 4]];
export const PRESET_SCALES = [
  { group: "Architectural", items: ARCH.map(([paper, ratio]) => [paper + '" = 1\'-0"', ratio]) },
  { group: "Engineering", items: [10, 20, 30, 40, 50, 60, 100].map(feet => ['1" = ' + feet + "'", feet * 12]) },
  { group: "Metric", items: [1, 2, 5, 10, 20, 25, 50, 75, 100, 200, 250, 500, 1000, 1250, 2500].map(n => ["1:" + n, n]) },
];

const number = text => {
  // "1 1/2", "3/16", "0.25"
  let total = 0;
  for (const part of text.trim().split(/\s+/)) {
    const [top, bottom] = part.split("/");
    const value = bottom === undefined ? Number(top) : Number(top) / Number(bottom);
    if (!Number.isFinite(value)) return NaN;
    total += value;
  }
  return total;
};

function inches(text) {
  // 1'-0", 1', 6", 2'6", 1.5 ft, 10 in
  const clean = text.trim().toLowerCase().replace(/ft|feet|foot/g, "'").replace(/in(ch(es)?)?/g, '"').replace(/\s*-\s*/g, " ");
  const match = clean.match(/^(?:([\d.\s/]+)')?\s*(?:([\d.\s/]+)")?$/);
  if (!match || (!match[1] && !match[2])) return NaN;
  return (match[1] ? number(match[1]) * 12 : 0) + (match[2] ? number(match[2]) : 0);
}

// Real length per paper length, from "1:100", "1/4\" = 1'-0\"" or "1\" = 20'". Returns null when unreadable.
export function parseRatio(text) {
  const metric = text.trim().match(/^1\s*:\s*([\d.]+)$/);
  if (metric) return Number(metric[1]) > 0 ? Number(metric[1]) : null;
  const sides = text.split("=");
  if (sides.length !== 2) return null;
  const ratio = inches(sides[1]) / inches(sides[0]);
  return Number.isFinite(ratio) && ratio > 0 ? ratio : null;
}

export const metresPerPoint = scale => scale.metres_per_point
  ?? (scale.ratio ? scale.ratio * METRES_PER_PAPER_POINT : scale.distance * TO_METRES[scale.unit] / dist(...scale.points));

// ---- Units --------------------------------------------------------------------------------------------------
export const UNIT_SYSTEMS = {
  metric: { label: "Metric (m)", m: ["m", 1], "m²": ["m²", 1], "m³": ["m³", 1] },
  "metric-mm": { label: "Metric (mm)", m: ["mm", 1000], "m²": ["m²", 1], "m³": ["m³", 1] },
  imperial: { label: "Imperial (ft-in)", m: ["ft", 1 / .3048], "m²": ["ft²", 1 / .3048 ** 2], "m³": ["yd³", 1 / .9144 ** 3], feetInches: true },
  "imperial-in": { label: "Imperial (in)", m: ["in", 1 / .0254], "m²": ["ft²", 1 / .3048 ** 2], "m³": ["ft³", 1 / .3048 ** 3] },
};

export function feetInches(feet) {
  const sign = feet < 0 ? "-" : "";
  let eighths = Math.round(Math.abs(feet) * 96);
  const whole = Math.floor(eighths / 96);
  eighths -= whole * 96;
  const inch = Math.floor(eighths / 8);
  let fraction = eighths % 8, bottom = 8;
  while (fraction && fraction % 2 === 0) { fraction /= 2; bottom /= 2; }
  return sign + whole + "'-" + inch + (fraction ? " " + fraction + "/" + bottom : "") + '"';
}

const decimals = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2, minimumFractionDigits: 2 });
const integer = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 });

// value is stored SI ("m", "m²", "m³") or a pass-through unit ("ea", "°", "pt").
export function formatQuantity(value, unit, system = "metric") {
  if (value === undefined || value === null || !unit) return "";
  if (unit === "ea") return integer.format(value) + " ea";
  if (unit === "°") return decimals.format(value) + "°";
  const units = UNIT_SYSTEMS[system] || UNIT_SYSTEMS.metric;
  if (!units[unit]) return decimals.format(value) + " " + unit;
  const [label, factor] = units[unit];
  if (unit === "m" && units.feetInches) return feetInches(value * factor);
  return (label === "mm" ? integer : decimals).format(value * factor) + " " + label;
}

// Client-side preview of what core/takeoff.py will calculate. Server values stay authoritative once saved.
export function quantity(kind, points, scale, depthMetres) {
  if (kind === "count") return [points.length, "ea"];
  if (kind === "angular") return points.length === 3 ? [angleAt(...points), "°"] : [null, ""];
  if (!scale) return [null, ""];
  const ratio = metresPerPoint(scale);
  if (["length", "polylength", "dimension", "radius", "diameter"].includes(kind)) return [pathLength(points) * ratio, "m"];
  if (kind === "perimeter") return [pathLength(points, true) * ratio, "m"];
  if (kind === "area" || kind === "volume") {
    const area = polygonArea(points) * ratio ** 2;
    if (kind === "area") return [area, "m²"];
    return depthMetres ? [area * depthMetres, "m³"] : [null, ""];
  }
  return [null, ""];
}
