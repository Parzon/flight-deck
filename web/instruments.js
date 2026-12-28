// The drawn instruments. Each function takes numbers and returns an SVG string or updates one; none of them fetches.

const NS = "http://www.w3.org/2000/svg";
const LOAD_PIXELS = 1.3;            // horizon travel for one percent of GPU load
const clamp = (value, low, high) => Math.min(high, Math.max(low, value));

/** Create an SVG element with attributes and children. */
function draw(tag, attributes = {}, ...children) {
  const element = document.createElementNS(NS, tag);
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
  element.append(...children);
  return element;
}

/** The crossed-out box an aircraft shows when a source has failed. Hidden until needed. */
function failureFlag(x, y, width, height, label) {
  return draw("g", { class: "flag", visibility: "hidden" },
    draw("rect", { x, y, width, height, class: "flag-box" }),
    draw("line", { x1: x, y1: y, x2: x + width, y2: y + height, class: "flag-line" }),
    draw("line", { x1: x + width, y1: y, x2: x, y2: y + height, class: "flag-line" }),
    draw("rect", { x: x + width / 2 - label.length * 6 - 6, y: y + height / 2 - 13, width: label.length * 12 + 12, height: 25, class: "flag-box" }),
    draw("text", { x: x + width / 2, y: y + height / 2 + 6, class: "flag-text" }, label));
}

const setFlag = (flag, failed) => flag.setAttribute("visibility", failed ? "visible" : "hidden");

/** A moving vertical scale with a fixed reading window in the middle. */
class Tape {
  constructor(svg, { x, y, width, height, step, pixelsPerStep, minorTicks, max, side, label, unit, format, bands = [] }) {
    Object.assign(this, { step, pixelsPerStep, format, middle: y + height / 2 });
    const inner = side === "left" ? x + width : x;
    const outward = side === "left" ? -1 : 1;
    const clip = `clip-${label.replace(/\W/g, "")}`;
    svg.append(draw("clipPath", { id: clip }, draw("rect", { x, y, width: width + 12, height })));
    this.scale = draw("g", { class: "move" });
    const perUnit = pixelsPerStep / step;
    for (const { from, to, color } of bands) {
      this.scale.append(draw("rect", { x: side === "left" ? inner - 5 : inner, y: -to * perUnit, width: 5, height: (to - from) * perUnit, fill: color }));
    }
    for (let i = 0; i * step / minorTicks <= max + 1e-9; i += 1) {
      const major = i % minorTicks === 0;
      const at = -(i * pixelsPerStep) / minorTicks;
      this.scale.append(draw("line", { x1: inner, x2: inner + outward * (major ? 13 : 7), y1: at, y2: at, stroke: "var(--white)", "stroke-width": 1.5 }));
      if (major) {
        this.scale.append(draw("text", { x: inner + outward * 18, y: at + 5, class: "scale-text", "text-anchor": side === "left" ? "end" : "start" }, format(i * step / minorTicks)));
      }
    }
    const window = draw("g", {},
      draw("rect", { x: x - 1, y: this.middle - 18, width: width + 2, height: 36, fill: "#000", stroke: "var(--white)", "stroke-width": 1.5 }));
    this.value = draw("text", { x: x + width / 2, y: this.middle + 8, class: "value-text", "text-anchor": "middle" }, "");
    this.flag = failureFlag(x, y, width, height, label);
    svg.append(
      draw("rect", { x, y, width, height, fill: "#2a343c" }),
      draw("g", { "clip-path": `url(#${clip})` }, this.scale),
      window, this.value,
      draw("text", { x: x + width / 2, y: y - 9, class: "unit-text", "text-anchor": "middle" }, unit),
      this.flag);
    this.set(null);
  }

  set(value, color = "var(--green)") {
    setFlag(this.flag, value === null);
    if (value === null) return;
    this.scale.style.transform = `translate(0px, ${this.middle + (value / this.step) * this.pixelsPerStep}px)`;
    this.value.textContent = this.format(value, true);
    this.value.style.fill = color;
  }
}

/** Primary display: tokens per second, GPU load as the horizon, GPU memory, power, and the day as a heading strip. */
export class PrimaryDisplay {
  constructor(svg) {
    this.horizon = draw("g", { class: "move" },
      draw("rect", { x: -60, y: -700, width: 460, height: 700, fill: "var(--sky)" }),
      draw("rect", { x: -60, y: 0, width: 460, height: 700, fill: "var(--ground)" }),
      draw("line", { x1: -60, x2: 400, y1: 0, y2: 0, stroke: "var(--white)", "stroke-width": 2 }));
    for (let percent = 10; percent <= 100; percent += 10) {
      const half = percent % 20 === 0 ? 34 : 16;
      const at = -percent * LOAD_PIXELS;
      this.horizon.append(draw("line", { x1: 130 - half, x2: 130 + half, y1: at, y2: at, stroke: "var(--white)", "stroke-width": 1.5 }));
      if (percent % 20 === 0) {
        this.horizon.append(draw("text", { x: 130 - half - 6, y: at + 5, class: "scale-text", "text-anchor": "end" }, String(percent)),
          draw("text", { x: 130 + half + 6, y: at + 5, class: "scale-text" }, String(percent)));
      }
    }
    svg.append(
      draw("clipPath", { id: "clip-horizon" }, draw("rect", { x: 0, y: 0, width: 260, height: 300, rx: 26 })),
      draw("g", { transform: "translate(110 44)" },
        draw("g", { "clip-path": "url(#clip-horizon)" }, this.horizon),
        // the fixed aircraft symbol
        draw("path", { d: "M48 150h44v13M212 150h-44v13", fill: "none", stroke: "#000", "stroke-width": 9 }),
        draw("path", { d: "M48 150h44v13M212 150h-44v13", fill: "none", stroke: "var(--amber)", "stroke-width": 4.5 }),
        draw("rect", { x: 126, y: 146, width: 8, height: 8, fill: "var(--amber)", stroke: "#000" })),
      draw("text", { x: 240, y: 35, class: "unit-text", "text-anchor": "middle" }, "GPU load %"));
    this.horizonFlag = failureFlag(110, 44, 260, 300, "GPU");
    this.load = draw("text", { x: 240, y: 334, class: "value-text", "text-anchor": "middle", stroke: "#000", "stroke-width": 4, "paint-order": "stroke" }, "");
    svg.append(this.load, this.horizonFlag);

    this.speed = new Tape(svg, { x: 18, y: 44, width: 74, height: 300, step: 20, pixelsPerStep: 58, minorTicks: 2, max: 400, side: "left",
      label: "TOK", unit: "tokens/s", format: (v) => v.toFixed(0) });
    this.memory = new Tape(svg, { x: 388, y: 44, width: 74, height: 300, step: 4, pixelsPerStep: 44, minorTicks: 2, max: 48, side: "right",
      label: "VRAM", unit: "GPU GiB", format: (v, exact) => (exact ? v.toFixed(1) : v.toFixed(0)),
      bands: [{ from: 42, to: 45.6, color: "var(--amber)" }, { from: 45.6, to: 60, color: "var(--red)" }] });

    // heading strip: the last and next few hours, jobs as waypoints
    svg.append(draw("clipPath", { id: "clip-day" }, draw("rect", { x: 40, y: 372, width: 400, height: 74 })));
    this.day = draw("g", { class: "move" });
    for (let hour = -12; hour <= 48; hour += 1) {
      const at = hour * 50;
      this.day.append(draw("line", { x1: at, x2: at, y1: 402, y2: hour % 3 === 0 ? 416 : 410, stroke: "var(--white)", "stroke-width": 1.5 }));
      if (hour % 3 === 0) this.day.append(draw("text", { x: at, y: 433, class: "scale-text", "text-anchor": "middle" }, String(((hour % 24) + 24) % 24).padStart(2, "0")));
    }
    this.waypoints = draw("g", { class: "move" });
    svg.append(
      draw("rect", { x: 40, y: 372, width: 400, height: 74, fill: "#2a343c" }),
      draw("g", { "clip-path": "url(#clip-day)" }, this.day, this.waypoints),
      draw("path", { d: "M240 402l-8-14h16z", fill: "none", stroke: "var(--amber)", "stroke-width": 2.5 }),
      draw("text", { x: 240, y: 463, class: "unit-text", "text-anchor": "middle" }, "Hour of the day, with scheduled jobs"));
  }

  setGpu(gpu) {
    const known = gpu !== null && gpu.utilization_percent !== null;
    setFlag(this.horizonFlag, !known);
    this.load.textContent = known ? `${gpu.utilization_percent.toFixed(0)}%` : "";
    if (known) this.horizon.style.transform = `translate(0px, ${150 + clamp(gpu.utilization_percent, 0, 100) * LOAD_PIXELS}px)`;
    if (!gpu) { this.memory.set(null); return; }
    const share = gpu.memory_used_mib / gpu.memory_total_mib;
    this.memory.set(gpu.memory_used_mib / 1024, share > 0.95 ? "var(--red)" : share > 0.875 ? "var(--amber)" : "var(--green)");
  }

  setSpeed(tokensPerSecond) { this.speed.set(tokensPerSecond); }

  setDay(now, jobs) {
    const hours = now.getHours() + now.getMinutes() / 60 + now.getSeconds() / 3600;
    for (const strip of [this.day, this.waypoints]) strip.style.transform = `translate(${240 - hours * 50}px, 0px)`;
    this.waypoints.replaceChildren(...jobs.map(({ name, at }) => {
      const x = (hours + (at - now) / 3.6e6) * 50;
      return draw("g", {}, draw("path", { d: `M${x} 393l6 6-6 6-6-6z`, fill: "none", stroke: "var(--magenta)", "stroke-width": 2 }),
        draw("text", { x: x + 9, y: 387, "font-size": 11, fill: "var(--magenta)" }, name));
    }));
  }
}

/** One round engine gauge with a pointer, a digital value and coloured limits. */
class Dial {
  constructor(svg, { x, y, radius, max, caution, limit, label, unit, digits = 0 }) {
    Object.assign(this, { max, caution, limit, digits });
    const point = (share, r) => {
      const angle = ((share * 210) + 180) * Math.PI / 180;
      return [x + r * Math.cos(angle), y + r * Math.sin(angle)];
    };
    const arc = (from, to, r) => {
      const [x1, y1] = point(from, r); const [x2, y2] = point(to, r);
      return `M${x1} ${y1}A${r} ${r} 0 ${(to - from) * 210 > 180 ? 1 : 0} 1 ${x2} ${y2}`;
    };
    svg.append(
      draw("path", { d: arc(0, caution / max, radius), fill: "none", stroke: "var(--white)", "stroke-width": 2.5 }),
      draw("path", { d: arc(caution / max, limit / max, radius), fill: "none", stroke: "var(--amber)", "stroke-width": 4 }),
      draw("path", { d: arc(limit / max, 1, radius), fill: "none", stroke: "var(--red)", "stroke-width": 5 }));
    for (let i = 0; i <= 10; i += 1) {
      const [x1, y1] = point(i / 10, radius); const [x2, y2] = point(i / 10, radius - (i % 5 ? 6 : 11));
      svg.append(draw("line", { x1, y1, x2, y2, stroke: "var(--white)", "stroke-width": 1.5 }));
    }
    this.pointer = draw("line", { x1: x, y1: y, x2: x - radius + 9, y2: y, stroke: "var(--green)", "stroke-width": 3.5, class: "move" });
    this.pointer.style.transformOrigin = `${x}px ${y}px`;
    this.value = draw("text", { x: x - radius * 0.3, y: y + radius * 0.56, class: "value-text", "text-anchor": "middle" }, "");
    this.flag = failureFlag(x - radius, y - radius, radius * 2, radius * 1.72, label);
    svg.append(this.pointer, draw("circle", { cx: x, cy: y, r: 4, fill: "var(--white)" }),
      draw("rect", { x: x - radius * 0.3 - 33, y: y + radius * 0.56 - 22, width: 66, height: 29, fill: "none", stroke: "#74828d" }), this.value,
      draw("text", { x, y: y + radius * 0.98, class: "unit-text", "text-anchor": "middle" }, unit), this.flag);
    this.set(null);
  }

  set(value) {
    setFlag(this.flag, value === null);
    if (value === null) return;
    const color = value >= this.limit ? "var(--red)" : value >= this.caution ? "var(--amber)" : "var(--green)";
    this.pointer.style.transform = `rotate(${clamp(value / this.max, 0, 1) * 210}deg)`;
    this.pointer.style.stroke = color;
    this.value.textContent = value.toFixed(this.digits);
    this.value.style.fill = color;
  }
}

/** A labelled horizontal bar with a value, for quantities that are simply used or free. */
class Bar {
  constructor(svg, { x, y, width, label }) {
    Object.assign(this, { x, width });
    this.fill = draw("rect", { x, y: y + 6, width: 0, height: 7, fill: "var(--green)" });
    this.value = draw("text", { x: x + width, y, class: "scale-text", "text-anchor": "end", fill: "var(--green)" }, "");
    svg.append(draw("text", { x, y, class: "unit-text" }, label), draw("rect", { x, y: y + 6, width, height: 7, fill: "#2a343c" }), this.fill, this.value);
  }

  set(share, text, failed = false) {
    this.value.textContent = failed ? "XX" : text;
    const color = failed || share > 0.95 ? "var(--red)" : share > 0.85 ? "var(--amber)" : "var(--green)";
    this.value.style.fill = color; this.fill.style.fill = color;
    this.fill.setAttribute("width", failed ? 0 : clamp(share, 0, 1) * this.width);
  }
}

/** Engine display: temperature and power dials, and what the machine has left. */
export class EngineDisplay {
  constructor(svg) {
    this.temperature = new Dial(svg, { x: 92, y: 98, radius: 72, max: 100, caution: 84, limit: 90, label: "TEMP", unit: "GPU temperature °C" });
    this.power = new Dial(svg, { x: 262, y: 98, radius: 72, max: 330, caution: 302, limit: 320, label: "PWR", unit: "GPU power W" });
    this.processor = new Bar(svg, { x: 366, y: 32, width: 98, label: "CPU" });
    this.memory = new Bar(svg, { x: 366, y: 74, width: 98, label: "RAM" });
    this.disk = new Bar(svg, { x: 366, y: 116, width: 98, label: "Disk" });
    this.sessions = new Bar(svg, { x: 366, y: 158, width: 98, label: "Model" });
    svg.append(draw("line", { x1: 14, x2: 466, y1: 190, y2: 190, stroke: "#55636e" }));
    this.tokens = [["Local tokens today", 16], ["Claude tokens today", 250]].map(([label, x]) => {
      const value = draw("text", { x, y: 233, class: "value-text count" }, "");
      svg.append(draw("text", { x, y: 208, class: "unit-text" }, label), value);
      return value;
    });
    svg.append(draw("text", { x: 16, y: 262, class: "unit-text" }, "GPU memory by program"), draw("rect", { x: 16, y: 270, width: 448, height: 16, fill: "#2a343c" }));
    this.holders = draw("g");
    svg.append(this.holders);
  }

  setGpu(gpu) {
    this.temperature.set(gpu ? gpu.temperature_c : null);
    this.power.set(gpu ? gpu.power_watts : null);
    const shades = ["var(--green)", "var(--cyan)", "var(--white)", "var(--dim)"];
    let from = 16;
    this.holders.replaceChildren(...(gpu?.holders ?? []).slice(0, 4).flatMap(({ name, memory_mib: memory }, i) => {
      const width = (memory / gpu.memory_total_mib) * 448;
      const at = from;
      from += width;
      const label = `${name} ${(memory / 1024).toFixed(1)}`;
      const parts = [draw("rect", { x: at, y: 270, width: Math.max(1, width - 1.5), height: 16, fill: shades[i] })];
      if (width > label.length * 6) parts.push(draw("text", { x: at + 3, y: 301, "font-size": 11.5, fill: shades[i] }, label));
      return parts;
    }));
  }

  setHost(host) {
    if (!host) { for (const bar of [this.processor, this.memory, this.disk]) bar.set(0, "", true); return; }
    this.processor.set(host.load_1m / host.cores, `${host.load_1m.toFixed(1)}/${host.cores}`);
    this.memory.set(host.memory_used_mib / host.memory_total_mib, `${(host.memory_used_mib / 1024).toFixed(0)} GiB`);
    this.disk.set(1 - host.disk_free_gib / host.disk_total_gib, `${host.disk_free_gib.toFixed(0)} left`);
  }

  setModel(model) { this.sessions.set(model ? model.slots_busy / Math.max(1, model.slots_total) * 0.85 : 0, model ? `${model.slots_busy}/${model.slots_total}` : "", !model); }

  setTokens(local, claude) {
    [local, claude].forEach((count, i) => {
      this.tokens[i].textContent = count === null ? "XX" : count.toLocaleString("en");
      this.tokens[i].style.fill = count === null ? "var(--red)" : "var(--green)";
    });
  }
}
