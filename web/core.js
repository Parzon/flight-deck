// The core: a globe of points that shows what the orchestrator is doing. Nothing in it moves without a reason:
// its colour is the state, its turning is the model's speed, its ripples are pieces of text arriving, and the
// outer arc is the load of the GPU.

const POINTS = 1500;
const GOLDEN = Math.PI * (3 - Math.sqrt(5));
const COLORS = { idle: [79, 216, 238], thinking: [238, 123, 240], speaking: [69, 224, 106], problem: [255, 176, 46], off: [87, 99, 108] };
const calm = matchMedia("(prefers-reduced-motion: reduce)");

const sphere = Array.from({ length: POINTS }, (_, i) => {
  const y = 1 - (i / (POINTS - 1)) * 2;
  const r = Math.sqrt(1 - y * y);
  return [Math.cos(GOLDEN * i) * r, y, Math.sin(GOLDEN * i) * r];
});

export class Core {
  constructor(canvas) {
    this.canvas = canvas;
    this.context = canvas.getContext("2d");
    this.state = "idle";
    this.color = [...COLORS.idle];
    this.load = null;
    this.speed = 0;
    this.turn = 0;
    this.energy = 0;
    this.ripples = [];
    this.running = false;
  }

  /** idle, thinking, speaking, problem or off */
  setState(state) { this.state = state; if (calm.matches) this.drawOnce(); }

  setMachine(loadPercent, tokensPerSecond) { this.load = loadPercent; this.speed = tokensPerSecond ?? 0; if (calm.matches) this.drawOnce(); }

  /** A piece of text has arrived. */
  pulse(size = 1) {
    if (this.ripples.length < 6) this.ripples.push({ age: 0, size: Math.min(1, 0.35 + size / 60) });
  }

  start() {
    if (this.running) return;
    this.running = true;
    if (calm.matches) { this.drawOnce(); return; }
    let last = performance.now();
    const frame = (now) => {
      if (!this.running) return;
      this.step(Math.min(0.05, (now - last) / 1000));
      last = now;
      this.draw();
      requestAnimationFrame(frame);
    };
    requestAnimationFrame(frame);
  }

  stop() { this.running = false; }

  drawOnce() { this.color = [...COLORS[this.state]]; this.draw(); }

  step(dt) {
    const aim = { idle: 0.12, thinking: 0.75, speaking: 0.5, problem: 0.05, off: 0 }[this.state];
    this.energy += (aim - this.energy) * Math.min(1, dt * 2.5);
    this.turn += dt * (0.12 + this.energy * 0.9 + Math.min(1, this.speed / 150) * 0.5) * (this.state === "off" ? 0 : 1);
    this.color = this.color.map((part, i) => part + (COLORS[this.state][i] - part) * Math.min(1, dt * 4));
    this.ripples = this.ripples.map((r) => ({ ...r, age: r.age + dt * 0.9 })).filter((r) => r.age < 1);
  }

  draw() {
    const { canvas, context: c } = this;
    const scale = Math.min(2, devicePixelRatio || 1);
    const size = canvas.clientWidth;
    if (!size) return;
    if (canvas.width !== Math.round(size * scale)) canvas.width = canvas.height = Math.round(size * scale);
    c.setTransform(scale, 0, 0, scale, 0, 0);
    c.clearRect(0, 0, size, size);
    const middle = size / 2;
    const radius = size * 0.33;
    const rgb = this.color.map(Math.round).join(",");
    const glow = c.createRadialGradient(middle, middle, 0, middle, middle, radius * 1.35);
    glow.addColorStop(0, `rgba(${rgb},${0.16 + this.energy * 0.16})`);
    glow.addColorStop(1, `rgba(${rgb},0)`);
    c.fillStyle = glow;
    c.fillRect(0, 0, size, size);
    this.drawGlobe(middle, radius, rgb);
    this.drawRings(middle, size, rgb);
  }

  drawGlobe(middle, radius, rgb) {
    const c = this.context;
    const [sin, cos] = [Math.sin(this.turn), Math.cos(this.turn)];
    const tilt = 0.38;
    const [st, ct] = [Math.sin(tilt), Math.cos(tilt)];
    for (const [x0, y0, z0] of sphere) {
      let swell = 1 + this.energy * 0.09 * Math.sin(y0 * 7 + this.turn * 5) * Math.sin(x0 * 5 - this.turn * 3);
      for (const { age, size } of this.ripples) {
        const distance = Math.abs((1 - y0) / 2 - age);
        if (distance < 0.09) swell += size * 0.16 * (1 - distance / 0.09) * (1 - age);
      }
      const x1 = x0 * cos + z0 * sin;
      const z1 = z0 * cos - x0 * sin;
      const y = y0 * ct - z1 * st;
      const depth = (y0 * st + z1 * ct + 1) / 2;                          // 0 is far, 1 is near
      const dot = (0.45 + depth * 1.3) * Math.max(0.62, radius / 78);
      c.fillStyle = `rgba(${rgb},${0.1 + depth * depth * 0.85})`;
      c.fillRect(middle + x1 * radius * swell - dot / 2, middle + y * radius * swell - dot / 2, dot, dot);
    }
  }

  drawRings(middle, size, rgb) {
    const c = this.context;
    const from = Math.PI * 0.75;
    const span = Math.PI * 1.5;
    const outer = size * 0.455;
    c.lineWidth = 1;
    for (let i = 0; i <= 50; i += 1) {                                    // a scale from 0 to 100 percent
      const angle = from + (span * i) / 50;
      const long = i % 10 === 0;
      c.strokeStyle = `rgba(${rgb},${long ? 0.8 : 0.3})`;
      c.beginPath();
      c.moveTo(middle + Math.cos(angle) * outer, middle + Math.sin(angle) * outer);
      c.lineTo(middle + Math.cos(angle) * (outer + (long ? 9 : 5)), middle + Math.sin(angle) * (outer + (long ? 9 : 5)));
      c.stroke();
    }
    if (this.load !== null) {
      c.lineWidth = 3;
      c.strokeStyle = `rgba(${rgb},.95)`;
      c.beginPath();
      c.arc(middle, middle, outer - 5, from, from + (span * Math.max(0, Math.min(100, this.load))) / 100);
      c.stroke();
    }
  }
}
