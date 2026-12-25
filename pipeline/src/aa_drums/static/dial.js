/* A measure drawn as a circle: time runs clockwise and every voice becomes a polygon.
   After Godfried Toussaint, "The Geometry of Musical Rhythm". */
const VOICES = [
  { id: "cymbal", name: "Pratos", radius: 100, pieces: ["hihat_closed", "hihat_open", "crash", "ride"] },
  { id: "snare", name: "Caixa", radius: 74, pieces: ["snare"] },
  { id: "tom", name: "Tons", radius: 56, pieces: ["tom_high", "tom_mid", "tom_floor"] },
  { id: "kick", name: "Bumbo", radius: 38, pieces: ["kick"] },
];

const SVG_NS = "http://www.w3.org/2000/svg";
const POLYGONS = {
  2: "uma linha", 3: "um triângulo", 4: "um quadrado", 5: "um pentágono", 6: "um hexágono", 7: "um heptágono",
  8: "um octógono", 9: "um eneágono", 10: "um decágono", 11: "um hendecágono", 12: "um dodecágono", 13: "um tridecágono",
};

const gcd = (a, b) => (b ? gcd(b, a % b) : a);
const round = (n) => Math.round(n * 100) / 100;

function onCircle(turn, radius) {
  const angle = (turn - 0.25) * 2 * Math.PI;
  return [round(Math.cos(angle) * radius), round(Math.sin(angle) * radius)];
}

function node(name, attributes, parent) {
  const element = document.createElementNS(SVG_NS, name);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
  parent?.append(element);
  return element;
}

/** {kick: [0, 8], ...} by voice, from hits by instrument. */
function byVoice(hits) {
  const voices = {};
  for (const { id, pieces } of VOICES) {
    const slots = new Set(pieces.flatMap((piece) => hits[piece] || []));
    if (slots.size) voices[id] = [...slots].sort((a, b) => a - b);
  }
  return voices;
}

/** How the beats of a meter are felt: 7/8 is 2 + 2 + 3, 6/8 is 3 + 3, 5/4 is five ones. */
function beatGroups(meter) {
  const [count, unit] = meter.split("/").map(Number);
  if (unit === 4) return Array(count).fill(1);
  if (count % 3 === 0) return Array(count / 3).fill(3);
  const pairs = Math.floor(count / 2);
  return count % 2 ? [...Array(pairs - 1).fill(2), 3] : Array(pairs).fill(2);
}

/** Beat positions as fractions of a turn. */
function beatTurns(meter) {
  const groups = beatGroups(meter);
  const total = groups.reduce((a, b) => a + b, 0);
  let at = 0;
  return groups.map((size) => { const turn = at / total; at += size; return turn; });
}

/** One voice in numbers: the intervals between strokes, and the name of the figure if it has one. */
function describeRhythm(slots, total) {
  const unit = slots.reduce((acc, slot) => gcd(acc, slot - slots[0]), total) || total;
  const n = total / unit;
  const k = slots.length;
  const steps = slots.map((slot, i) => ((slots[(i + 1) % k] - slot + total) % total || total) / unit);
  let note = "";
  if (k > 2 && steps.every((s) => s === steps[0])) note = POLYGONS[k] ? `${POLYGONS[k].replace("um ", "")} regular` : "regular";
  else if (k > 1 && k < n) {
    // Maximally even sets are exactly the rotations of floor(i * n / k).
    const even = Array.from({ length: k }, (_, i) => Math.floor(((i + 1) * n) / k) - Math.floor((i * n) / k));
    const twice = [...even, ...even].join();
    if (`,${twice},`.includes(`,${steps.join()},`) && new Set(steps).size > 1) note = `E(${k},${n})`;
  }
  const equal = steps.every((s) => s === steps[0]);
  const text = k === 1 ? "1 toque" : equal ? (k === 2 ? "2 opostos" : `${k} iguais`) : steps.join(" + ");
  return { text, note };
}

class Dial {
  constructor(svg) {
    this.svg = svg;
    svg.setAttribute("viewBox", "-126 -126 252 252");
    svg.classList.add("dial");
    this.marks = [];
  }

  /** `beats` are fractions of a turn; `labels` numbers them around the circle. */
  draw({ slots, voices, beats, labels = true }) {
    this.svg.replaceChildren();
    this.marks = [];
    this.slots = slots;
    const base = node("g", { class: "dial-base" }, this.svg);
    for (const { id, radius } of VOICES) if (id !== "tom" || voices.tom) node("circle", { r: radius }, base);
    beats.forEach((turn, i) => {
      const [x, y] = onCircle(turn, 108);
      node("line", { x1: 0, y1: 0, x2: x, y2: y, class: "spoke" }, base);
      if (!labels) return;
      const [tx, ty] = onCircle(turn, 117);
      node("text", { x: tx, y: ty + 4.5 }, base).textContent = i + 1;
    });
    const ticks = slots > 32 ? slots / gcd(slots, 6) : slots;
    for (let i = 0; i < ticks; i++) {
      const [x1, y1] = onCircle(i / ticks, 105);
      const [x2, y2] = onCircle(i / ticks, 109);
      node("line", { x1, y1, x2, y2, class: "tick" }, base);
    }
    this.hand = node("line", { x1: 0, y1: 0, x2: 0, y2: -108, class: "hand" }, this.svg);
    for (const { id, radius } of VOICES) {
      const at = voices[id];
      if (!at?.length) continue;
      const group = node("g", { class: `voice ${id}` }, this.svg);
      const points = at.map((slot) => onCircle(slot / slots, radius));
      if (points.length > 1) node("polygon", { points: points.map((p) => p.join()).join(" "), pathLength: 1 }, group);
      at.forEach((slot, i) => {
        const place = node("g", { transform: `translate(${points[i].join()})` }, group);
        const mark = node("g", {}, place);
        // Same signs as on the staff: crosses are cymbals, round heads are drums.
        if (id === "cymbal") node("path", { d: "M-4-4 4 4M4-4-4 4" }, mark);
        else node("circle", { r: id === "kick" ? 5.5 : 4.8 }, mark);
        this.marks.push({ turn: slot / slots, mark });
      });
    }
  }

  /** Point the hand at `turn` (0 to 1); strokes light up as it passes. */
  move(turn, secondsPerTurn = 2) {
    this.hand?.setAttribute("transform", `rotate(${round(turn * 360)})`);
    for (const { turn: at, mark } of this.marks) {
      const since = ((turn - at + 1) % 1) * secondsPerTurn;
      mark.setAttribute("transform", `scale(${round(1 + 0.9 * Math.exp(-since * 9))})`);
    }
  }

  rest() {
    this.hand?.setAttribute("transform", "rotate(0)");
    for (const { mark } of this.marks) mark.removeAttribute("transform");
  }
}

/** A tiny figure of a measure, for the map of the song. */
function miniature(slots, voices) {
  const svg = node("svg", { viewBox: "-108 -108 216 216", class: "mini", "aria-hidden": "true" });
  node("circle", { r: 100, class: "rim" }, svg);
  for (const { id, radius } of VOICES) {
    const points = (voices[id] || []).map((slot) => onCircle(slot / slots, radius));
    if (points.length > 1) node("polygon", { points: points.map((p) => p.join()).join(" "), class: id }, svg);
    else if (points.length) node("circle", { cx: points[0][0], cy: points[0][1], r: 9, class: `${id} lone` }, svg);
  }
  return svg;
}

/** The polygon of a meter: one vertex per pulse, with the strong beats joined inside. */
function meterFigure(meter) {
  const [count] = meter.split("/").map(Number);
  const beats = beatTurns(meter);
  const pulses = Array.from({ length: count }, (_, i) => i);
  const strong = beats.map((turn) => Math.round(turn * count));
  return { slots: count, voices: { cymbal: pulses, kick: strong.length < count ? strong : [0] }, beats };
}
