// Alfred, small: the man on the app's emblem (bald crown, round glasses, moustache, bow tie) as a little
// butler who acts out what he is doing. Drawn in Canvas 2D so he is sharp at any size.
//
// Units: his head's radius is 1, the origin is between his feet, y points down. He is about 3.1 tall.
// In the closed notch only his head and shoulders show; the notch's edge cuts off the rest, so when it
// opens he is simply standing there.

export type BotMood =
  | "idle"
  | "greeting"
  | "listening"
  | "thinking"
  | "talking"
  | "approval"
  | "reminder"
  | "finished"
  | "music"
  | "reading"
  | "notes"
  | "muted"
  | "sleeping"
  | "dizzy"
  | "annoyed"
  | "love";

type Act = "watch" | "tie" | "glasses" | "towel";
type Prop = "none" | "towel" | "tray" | "bell" | "watch" | "book" | "pad" | "baton";
type Hand = "glove" | "point" | "flat";
type Eyes = "open" | "wide" | "down" | "happy" | "closed" | "line" | "spiral";
type XY = [number, number];

interface Pose {
  /** His right hand (on the left as you look at him) and his left hand */
  a: XY;
  b: XY;
  /** Drawn behind his body: a hand held behind the back */
  aBack?: boolean;
  bBack?: boolean;
  aHand?: Hand;
  bHand?: Hand;
  prop: Prop;
  eyes: Eyes;
  /** Inner ends of the brows: up is worried or kind, down is stern; and each brow's lift */
  brow?: number;
  lift?: XY;
  tilt?: number;
  /** Where he looks when he isn't following the pointer */
  look?: XY;
}

const POSES: Record<BotMood, Pose> = {
  idle: { a: [0.1, -0.8], b: [0.34, -0.62], bBack: true, prop: "towel", eyes: "open" },
  greeting: { a: [0.1, -0.8], b: [1.02, -1.92], bHand: "flat", prop: "towel", eyes: "happy", lift: [0.05, 0.05], tilt: 0.06 },
  listening: { a: [0.1, -0.8], b: [0.98, -1.98], bHand: "flat", prop: "towel", eyes: "wide", lift: [0.06, 0.06], tilt: 0.13 },
  thinking: { a: [-0.1, -1.24], b: [0.02, -0.8], aHand: "point", prop: "none", eyes: "open", lift: [0, 0.09], tilt: -0.05, look: [0.5, 0.55] },
  talking: { a: [0.1, -0.8], b: [0.98, -1.12], bHand: "flat", prop: "towel", eyes: "open", lift: [0.03, 0.03] },
  approval: { a: [-1.0, -1.2], b: [0.34, -0.62], aHand: "flat", bBack: true, prop: "tray", eyes: "wide", lift: [0.1, 0.02], tilt: 0.05 },
  reminder: { a: [0.1, -0.8], b: [0.98, -1.5], prop: "bell", eyes: "wide", lift: [0.06, 0.06] },
  finished: { a: [0.06, -1.0], b: [0.9, -0.62], aHand: "flat", bBack: true, prop: "none", eyes: "closed" },
  music: { a: [-0.86, -1.2], b: [0.98, -1.42], aHand: "flat", prop: "baton", eyes: "happy", lift: [0.05, 0.05] },
  reading: { a: [-0.38, -0.92], b: [0.38, -0.92], prop: "book", eyes: "down", look: [0, -0.42] },
  notes: { a: [-0.34, -0.9], b: [0.2, -0.98], bHand: "point", prop: "pad", eyes: "down", look: [0.05, -0.4] },
  muted: { a: [0.02, -1.5], b: [0.34, -0.62], aHand: "point", bBack: true, prop: "none", eyes: "open", lift: [0.06, 0.06] },
  sleeping: { a: [-0.14, -0.72], b: [0.14, -0.72], prop: "none", eyes: "closed", tilt: 0.12, look: [0.1, -0.5] },
  dizzy: { a: [-0.9, -0.95], b: [0.9, -0.95], prop: "none", eyes: "spiral", lift: [0.08, 0.02] },
  annoyed: { a: [0.3, -0.86], b: [-0.3, -0.98], prop: "none", eyes: "line", brow: -0.32, tilt: -0.06 },
  love: { a: [0.12, -1.04], b: [0.34, -0.62], aHand: "flat", bBack: true, prop: "none", eyes: "happy", brow: 0.12, lift: [0.05, 0.05], tilt: 0.08 },
};

// Small things he does when nobody needs him
const ACTS: Record<Act, { pose: Partial<Pose>; secs: number }> = {
  watch: { pose: { a: [-0.18, -0.98], prop: "watch", eyes: "down", look: [-0.25, -0.45] }, secs: 2.4 },
  tie: { pose: { a: [-0.2, -1.2], b: [0.2, -1.2], bBack: false, prop: "none", eyes: "open", look: [0, 0.18], lift: [0.05, 0.05] }, secs: 1.7 },
  glasses: { pose: { b: [0.52, -2.0], bBack: false, bHand: "point", eyes: "closed" }, secs: 1.2 },
  towel: { pose: { b: [0.16, -0.94], bBack: false, eyes: "down", look: [0.1, -0.4] }, secs: 1.5 },
};

const C = {
  skin: "#f1cba8",
  skinShade: "#d9a680",
  skinLight: "#fbe3cb",
  hair: "#9aa0ad",
  hairDark: "#767c8a",
  hairLight: "#c3c8d2",
  ink: "#2a2422",
  coat: "#323846",
  coatDark: "#1f232c",
  coatEdge: "#565e72",
  lapel: "#3b4150",
  trousers: "#454b5a",
  shoe: "#171920",
  shirt: "#f7f5f0",
  shirtShade: "#d9d6cf",
  glove: "#fdfcf9",
  gloveShade: "#c9c7c4",
  silver: "#dfe3ea",
  silverShade: "#9aa3b2",
};

const HEAD_Y = -2.1;
const SHOULDER_Y = -1.13;
const ARM = 0.54; // upper arm and forearm alike

interface Particle {
  kind: "z" | "heart" | "note" | "spark";
  x: number;
  y: number;
  vx: number;
  vy: number;
  life: number;
  max: number;
  seed: number;
}

export interface BotInput {
  mood: BotMood;
  lookX: number; // -1..1
  lookY: number; // -1..1, up is positive
  hovered: boolean;
  /** Bow tie and waistcoat (the persona's colour) */
  accent: string;
  talkLevel?: number;
}

/** Where he stands on the canvas: the point between his feet, and his head's radius, in px */
export interface Stand {
  x: number;
  y: number;
  r: number;
}

const near = (k: number, dt: number) => 1 - Math.pow(k, dt);
const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));

class Spring {
  v = 0;
  x: number;
  private k: number;
  private d: number;
  constructor(x: number, k = 170, d = 20) {
    this.x = x;
    this.k = k;
    this.d = d;
  }
  to(target: number, dt: number) {
    this.v += (this.k * (target - this.x) - this.d * this.v) * dt;
    this.x += this.v * dt;
    return this.x;
  }
  get still() {
    return Math.abs(this.v) < 0.5;
  }
}

export class ButlerBot {
  /** Reduced motion: he changes pose, but doesn't sway, fidget or bounce */
  calm = false;
  private t = 0;
  private mood: BotMood = "idle";
  private since = 0; // seconds in this mood
  private hand = { ax: new Spring(0.1), ay: new Spring(-0.8), bx: new Spring(0.34), by: new Spring(-0.62) };
  private aBack = false;
  private bBack = true;
  private yaw = 0;
  private pitch = 0;
  private tilt = new Spring(0, 90, 14);
  private brow = 0;
  private lift: XY = [0, 0];
  private lid = 1;
  private blinkAt = 1.6;
  private blinking = -1;
  private twice = false;
  private squash = new Spring(0, 130, 11);
  private bow = 0;
  private mouth = new Spring(0, 620, 30);
  private prop: Prop = "towel";
  private propK = 1;
  private act: Act | null = null;
  private actFor = 0;
  private nextAct = 7;
  private particles: Particle[] = [];
  private emit = 0;
  private stand: { x: Spring; y: Spring; r: Spring } | null = null;
  private pose: Pose = POSES.idle;
  private edge = 0.03; // the light edge of his coat: never thinner than it takes to show on black

  blink() {
    if (this.blinking < 0) this.blinking = 0;
  }

  squish(amount = 0.22) {
    if (!this.calm) this.squash.v -= amount * 12;
  }

  /** On his way from one place to another */
  get moving() {
    const s = this.stand;
    return !!s && !(s.x.still && s.y.still && s.r.still);
  }

  /** Doing something that deserves every frame */
  get busy() {
    return this.since < 1 || !!this.act || !["idle", "sleeping", "reading", "muted"].includes(this.mood);
  }

  update(dt: number, inp: BotInput, stand?: Stand) {
    dt = Math.min(dt, 0.05);
    // the springs are stiff: small steps keep them steady at low frame rates
    const steps = Math.max(1, Math.ceil(dt / 0.012));
    for (let i = 0; i < steps; i++) this.step(dt / steps, inp, stand);
  }

  private step(dt: number, inp: BotInput, stand?: Stand) {
    this.t += dt;
    this.since += dt;
    const t = this.t;
    if (inp.mood !== this.mood) {
      this.mood = inp.mood;
      this.since = 0;
      this.act = null;
      this.nextAct = t + 6 + Math.random() * 6;
      this.blink();
      if (inp.mood === "finished") this.burst("spark", 7);
    }

    if (stand) {
      if (!this.stand) this.stand = { x: new Spring(stand.x, 190, 21), y: new Spring(stand.y, 190, 21), r: new Spring(stand.r, 190, 23) };
      this.stand.x.to(stand.x, dt);
      this.stand.y.to(stand.y, dt);
      this.stand.r.to(stand.r, dt);
    }

    // ── Now and then, with nothing to do: his watch, his tie, his glasses ──
    if (this.act) {
      this.actFor += dt;
      if (this.actFor > ACTS[this.act].secs) {
        this.act = null;
        this.nextAct = t + 8 + Math.random() * 9;
      }
    } else if (this.mood === "idle" && !this.calm && t > this.nextAct) {
      const all = Object.keys(ACTS) as Act[];
      this.act = all[Math.floor(Math.random() * all.length)];
      this.actFor = 0;
    }
    const pose: Pose = this.act ? { ...POSES[this.mood], ...ACTS[this.act].pose } : POSES[this.mood];
    this.pose = pose;

    // ── Hands: the pose, plus what the hand is doing in it ──
    let [ax, ay] = pose.a;
    let [bx, by] = pose.b;
    if (!this.calm) {
      switch (this.mood) {
        case "greeting":
          bx += Math.sin(t * 11) * 0.13;
          break;
        case "listening":
          by += Math.sin(t * 2.4) * 0.02;
          break;
        case "talking": {
          const beat = Math.sin(t * 3.1) * 0.6 + Math.sin(t * 5.3) * 0.4;
          bx += beat * 0.08;
          by += -Math.abs(beat) * 0.16;
          break;
        }
        case "approval":
          ay += Math.sin(t * 2.6) * 0.025;
          break;
        case "reminder":
          bx += Math.sin(t * 24) * 0.05 * ring(t);
          break;
        case "music":
          bx += Math.sin(t * 3.4) * 0.16;
          by += Math.sin(t * 6.8) * 0.12;
          ax += Math.sin(t * 3.4 + 0.6) * 0.07;
          ay += Math.sin(t * 6.8 + 0.6) * 0.06;
          break;
        case "notes":
          bx += Math.sin(t * 9) * 0.07;
          by += Math.sin(t * 5.1) * 0.03;
          break;
        case "dizzy":
          ax += Math.sin(t * 6) * 0.08;
          bx += Math.sin(t * 6 + 2) * 0.08;
          break;
      }
      if (this.act === "tie") ax += Math.sin(t * 9) * 0.03;
      if (this.act === "towel") bx += Math.sin(t * 8) * 0.12;
    }
    this.hand.ax.to(ax, dt);
    this.hand.ay.to(ay, dt);
    this.hand.bx.to(bx, dt);
    this.hand.by.to(by, dt);
    // A hand passes behind his back only once it is down there
    this.aBack = !!pose.aBack && this.hand.ay.x > -1.05;
    this.bBack = !!pose.bBack && this.hand.by.x > -1.05;

    // ── What he holds: put away before the next thing comes out ──
    if (this.prop !== pose.prop) {
      this.propK -= dt * 9;
      if (this.propK <= 0) {
        this.propK = 0;
        this.prop = pose.prop;
      }
    } else this.propK = Math.min(1, this.propK + dt * 6);

    // ── Head ──
    let [lx, ly] = pose.look ?? [inp.lookX * 0.8, inp.lookY * 0.55];
    let tilt = pose.tilt ?? 0;
    if (!this.calm) {
      if (this.mood === "thinking") lx += Math.sin(t * 0.9) * 0.08;
      if (this.mood === "talking") ly += Math.sin(t * 4.4) * 0.05;
      if (this.mood === "reading") lx += (((t * 0.35) % 1) - 0.5) * 0.3; // along the line, and back for the next
      if (this.mood === "sleeping") ly -= 0.06 + Math.sin(t * 1.5) * 0.07;
      if (this.mood === "music") tilt += Math.sin(t * 3.4) * 0.09;
      if (this.mood === "dizzy") tilt += Math.sin(t * 5) * 0.14;
    }
    const k = near(0.0012, dt);
    this.yaw += (lx - this.yaw) * k;
    this.pitch += (ly - this.pitch) * k;
    this.tilt.to(tilt, dt);
    this.brow += ((pose.brow ?? 0.04) - this.brow) * k;
    const lift = pose.lift ?? [0, 0];
    this.lift = [this.lift[0] + (lift[0] - this.lift[0]) * k, this.lift[1] + (lift[1] - this.lift[1]) * k];

    // ── A proper bow when he has finished ──
    const p = this.mood === "finished" ? clamp(this.since / 1.5, 0, 1) : 0;
    const bow = Math.sin(Math.PI * Math.pow(p, 0.8)) * (this.calm ? 0.4 : 1);
    this.bow += (bow - this.bow) * near(0.00001, dt);

    // ── Blinks (every 2 to 5 seconds, now and then twice) ──
    if (this.blinking < 0 && t > this.blinkAt) {
      this.blinking = 0;
      this.twice = Math.random() < 0.2;
    }
    if (this.blinking >= 0) {
      this.blinking += dt;
      const b = this.blinking;
      this.lid = b < 0.07 ? 1 - b / 0.07 : b < 0.19 ? (b - 0.07) / 0.12 : 1;
      if (b >= 0.19) {
        this.blinking = -1;
        this.blinkAt = t + (this.twice ? 0.12 : 2.1 + Math.random() * 3.2);
      }
    }

    this.squash.to(0, dt);
    const open = this.mood === "talking" ? 0.12 + (inp.talkLevel ?? Math.abs(Math.sin(t * 12.7)) * 0.55 + Math.abs(Math.sin(t * 7.3)) * 0.35) : 0;
    this.mouth.to(open, dt);

    // ── Little things in the air ──
    this.emit += dt;
    if (this.mood === "sleeping" && this.emit > 1.3) this.burst("z", 1);
    if (this.mood === "love" && this.emit > 0.4) this.burst("heart", 1);
    if (this.mood === "music" && this.emit > 0.85) this.burst("note", 1);
    for (const q of this.particles) {
      q.life += dt;
      q.x += (q.vx + (q.kind === "spark" ? 0 : Math.sin(q.life * 3 + q.seed) * 0.12)) * dt;
      q.y += q.vy * dt;
      if (q.kind === "spark") q.vy += 1.6 * dt;
    }
    this.particles = this.particles.filter((q) => q.life < q.max);
  }

  private burst(kind: Particle["kind"], n: number) {
    this.emit = 0;
    if (this.calm) return;
    for (let i = 0; i < n; i++) {
      const s = Math.random() * 6;
      if (kind === "spark") {
        const a = -Math.PI * (0.12 + (0.76 * i) / Math.max(1, n - 1));
        this.particles.push({ kind, x: Math.cos(a) * 0.9, y: HEAD_Y + Math.sin(a) * 0.9, vx: Math.cos(a) * 0.9, vy: Math.sin(a) * 1.1, life: 0, max: 0.9, seed: s });
      } else if (kind === "z") this.particles.push({ kind, x: 0.75, y: HEAD_Y - 0.55, vx: 0.16, vy: -0.26, life: 0, max: 2.6, seed: s });
      else if (kind === "heart") this.particles.push({ kind, x: (Math.random() - 0.5) * 1.6, y: HEAD_Y - 0.6, vx: 0, vy: -0.45, life: 0, max: 1.4, seed: s });
      else this.particles.push({ kind, x: Math.random() < 0.5 ? -1.3 : 1.35, y: HEAD_Y + 0.1, vx: 0, vy: -0.42, life: 0, max: 1.9, seed: s });
    }
  }

  draw(ctx: CanvasRenderingContext2D, W: number, H: number, inp: BotInput) {
    const s = this.stand;
    const r = s ? s.r.x : Math.min(H / 3.5, W / 2.9);
    ctx.save();
    ctx.translate(s ? s.x.x : W / 2, s ? s.y.x : H - r * 0.16);
    ctx.scale(r, r);
    this.edge = Math.max(0.03, 0.75 / r);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    const t = this.t;
    const still = this.calm ? 0 : 1;

    // Something soft under his feet, so he stands on the edge and doesn't float
    ctx.fillStyle = "rgba(0,0,0,.34)";
    oval(ctx, 0, 0.02, 0.68, 0.075);

    const breath = Math.sin(t * (this.mood === "sleeping" ? 1.5 : 2)) * 0.012 * still;
    const sq = this.squash.x;
    const sway = this.mood === "music" ? Math.sin(t * 3.4) * 0.05 * still : 0;
    ctx.scale(1 - sq * 0.5, 1 + sq);

    this.legs(ctx, sway);
    ctx.translate(sway, 0);
    ctx.scale(1, 1 - this.bow * 0.09);

    if (this.aBack) this.arm(ctx, -1, inp.accent);
    if (this.bBack) this.arm(ctx, 1, inp.accent);
    this.body(ctx, inp.accent, breath);

    // Things held against his front go in front of the body, and under the hands
    if (this.prop === "book" || this.prop === "pad") this.held(ctx, inp.accent);
    const chinArm = this.mood === "thinking" || this.mood === "muted";
    if (!this.aBack && !chinArm) this.arm(ctx, -1, inp.accent);
    if (this.prop === "towel") this.held(ctx, inp.accent);

    ctx.save();
    ctx.translate(0, SHOULDER_Y + breath);
    ctx.rotate(this.tilt.x);
    ctx.translate(0, HEAD_Y - SHOULDER_Y + this.bow * 0.36);
    this.head(ctx, inp);
    ctx.restore();

    if (!this.bBack) this.arm(ctx, 1, inp.accent);
    if (!this.aBack && chinArm) this.arm(ctx, -1, inp.accent);
    if (this.prop !== "book" && this.prop !== "pad" && this.prop !== "towel") this.held(ctx, inp.accent);

    if (this.mood === "listening") {
      ctx.strokeStyle = inp.accent;
      ctx.lineWidth = 0.055;
      for (let i = 0; i < 2; i++) {
        const p = (t * 0.9 + i * 0.5) % 1;
        ctx.globalAlpha = (1 - p) * 0.9;
        ctx.beginPath();
        ctx.arc(1.08, HEAD_Y + 0.05, 0.22 + p * 0.3, -0.7, 0.7);
        ctx.stroke();
      }
      ctx.globalAlpha = 1;
    }
    if (this.mood === "thinking") {
      for (let i = 0; i < 3; i++) {
        ctx.globalAlpha = 0.3 + 0.7 * Math.max(0, Math.sin(t * 4.2 - i * 0.8));
        ctx.fillStyle = inp.accent;
        oval(ctx, 0.92 + i * 0.17, HEAD_Y - 0.72 - i * 0.13, 0.05 + i * 0.022, 0.05 + i * 0.022);
      }
      ctx.globalAlpha = 1;
    }
    this.air(ctx, inp.accent);
    ctx.restore();
  }

  // ── Legs and shoes ──
  private legs(ctx: CanvasRenderingContext2D, sway: number) {
    // coat tails, seen between and beside the legs
    ctx.fillStyle = C.coatDark;
    ctx.beginPath();
    ctx.moveTo(-0.44 + sway, -0.6);
    ctx.lineTo(-0.5, -0.17);
    ctx.quadraticCurveTo(-0.3, -0.08, -0.2, -0.2);
    ctx.lineTo(0, -0.44);
    ctx.lineTo(0.2, -0.2);
    ctx.quadraticCurveTo(0.3, -0.08, 0.5, -0.17);
    ctx.lineTo(0.44 + sway, -0.6);
    ctx.closePath();
    ctx.fill();
    for (const d of [-1, 1]) {
      const tap = this.mood === "music" && d > 0 && !this.calm ? Math.max(0, Math.sin(this.t * 6.8)) * 0.06 : 0;
      ctx.strokeStyle = C.trousers;
      ctx.lineWidth = 0.27;
      ctx.lineCap = "butt";
      ctx.beginPath();
      ctx.moveTo(d * 0.2 + sway, -0.58);
      ctx.lineTo(d * 0.21, -0.09);
      ctx.stroke();
      ctx.lineCap = "round";
      ctx.fillStyle = C.shoe;
      ctx.beginPath();
      ctx.moveTo(d * 0.06, 0);
      ctx.quadraticCurveTo(d * 0.06, -0.17, d * 0.24, -0.16);
      ctx.quadraticCurveTo(d * 0.46, -0.13 - tap, d * 0.47, -0.015 - tap);
      ctx.quadraticCurveTo(d * 0.46, 0.01, d * 0.06, 0);
      ctx.fill();
      ctx.strokeStyle = "rgba(255,255,255,.34)";
      ctx.lineWidth = 0.026;
      ctx.beginPath();
      ctx.moveTo(d * 0.27, -0.12 - tap * 0.5);
      ctx.lineTo(d * 0.37, -0.085 - tap * 0.9);
      ctx.stroke();
    }
  }

  // ── Tailcoat, shirt, waistcoat, bow tie ──
  private body(ctx: CanvasRenderingContext2D, accent: string, breath: number) {
    const top = SHOULDER_Y - 0.13 + breath;
    const coat = new Path2D();
    coat.moveTo(-0.2, top - 0.03);
    coat.bezierCurveTo(-0.46, top - 0.02, -0.6, top + 0.12, -0.6, top + 0.36);
    coat.bezierCurveTo(-0.62, top + 0.62, -0.55, -0.62, -0.5, -0.47);
    coat.quadraticCurveTo(0, -0.36, 0.5, -0.47);
    coat.bezierCurveTo(0.55, -0.62, 0.62, top + 0.62, 0.6, top + 0.36);
    coat.bezierCurveTo(0.6, top + 0.12, 0.46, top - 0.02, 0.2, top - 0.03);
    coat.closePath();
    ctx.fillStyle = C.coat;
    ctx.fill(coat);
    ctx.save();
    ctx.clip(coat);
    ctx.fillStyle = "rgba(0,0,0,.2)";
    ctx.fillRect(0.3, top - 0.2, 0.5, 1.4);

    // shirt in a deep V, as on the emblem, with the waistcoat closing it
    ctx.fillStyle = C.shirt;
    ctx.beginPath();
    ctx.moveTo(-0.27, top - 0.1);
    ctx.lineTo(0.27, top - 0.1);
    ctx.lineTo(0, -0.52);
    ctx.closePath();
    ctx.fill();
    ctx.fillStyle = accent;
    ctx.beginPath();
    ctx.moveTo(-0.185, -0.86);
    ctx.quadraticCurveTo(0, -0.69, 0.185, -0.86);
    ctx.lineTo(0.12, -0.42);
    ctx.lineTo(0, -0.36);
    ctx.lineTo(-0.12, -0.42);
    ctx.closePath();
    ctx.fill();
    ctx.fillStyle = "rgba(0,0,0,.42)";
    oval(ctx, 0, -0.67, 0.022, 0.022);
    oval(ctx, 0, -0.55, 0.022, 0.022);
    // lapels
    for (const d of [-1, 1]) {
      ctx.fillStyle = C.lapel;
      ctx.beginPath();
      ctx.moveTo(d * 0.25, top - 0.08);
      ctx.lineTo(d * 0.41, top + 0.13);
      ctx.lineTo(d * 0.31, top + 0.2);
      ctx.lineTo(d * 0.35, top + 0.29);
      ctx.lineTo(d * 0.05, -0.46);
      ctx.closePath();
      ctx.fill();
      ctx.strokeStyle = C.coatEdge;
      ctx.lineWidth = 0.022;
      ctx.stroke();
    }
    // pocket square
    ctx.fillStyle = C.shirt;
    ctx.beginPath();
    ctx.moveTo(0.4, -0.93);
    ctx.lineTo(0.45, -1.01);
    ctx.lineTo(0.5, -0.95);
    ctx.lineTo(0.55, -1.0);
    ctx.lineTo(0.56, -0.91);
    ctx.closePath();
    ctx.fill();
    ctx.restore();
    ctx.strokeStyle = C.coatEdge;
    ctx.lineWidth = this.edge;
    ctx.stroke(coat);
  }

  private bowTie(ctx: CanvasRenderingContext2D, accent: string) {
    const y = SHOULDER_Y + 0.045;
    for (const d of [-1, 1]) {
      ctx.fillStyle = "#20232b";
      ctx.beginPath();
      ctx.moveTo(d * 0.03, y);
      ctx.lineTo(d * 0.235, y - 0.105);
      ctx.quadraticCurveTo(d * 0.27, y, d * 0.235, y + 0.105);
      ctx.closePath();
      ctx.fill();
      ctx.strokeStyle = C.coatEdge;
      ctx.lineWidth = 0.02;
      ctx.stroke();
    }
    ctx.fillStyle = accent;
    rounded(ctx, -0.052, y - 0.058, 0.104, 0.116, 0.035);
    ctx.fill();
  }

  // ── An arm: shoulder, elbow, hand ──
  private arm(ctx: CanvasRenderingContext2D, side: -1 | 1, accent: string) {
    const back = side < 0 ? this.aBack : this.bBack;
    const sx = side * 0.45;
    const sy = SHOULDER_Y + 0.06;
    let hx = side < 0 ? this.hand.ax.x : this.hand.bx.x;
    let hy = side < 0 ? this.hand.ay.x : this.hand.by.x;
    // the hands stay on what they touch when he bows or nods
    const near_ = Math.hypot(hx - sx, hy - sy);
    const reach = ARM * 1.98;
    if (near_ > reach) {
      hx = sx + ((hx - sx) * reach) / near_;
      hy = sy + ((hy - sy) * reach) / near_;
    }
    const d = Math.max(0.12, Math.min(near_, reach));
    const h = Math.sqrt(Math.max(0, ARM * ARM - (d * d) / 4));
    const ux = (hx - sx) / d;
    const uy = (hy - sy) / d;
    // of the two ways an elbow could bend, the one that points out and down
    const e1: XY = [(sx + hx) / 2 - uy * h, (sy + hy) / 2 + ux * h];
    const e2: XY = [(sx + hx) / 2 + uy * h, (sy + hy) / 2 - ux * h];
    const score = (e: XY) => e[0] * side + e[1] * 0.75;
    const e = score(e1) > score(e2) ? e1 : e2;

    const line = () => {
      ctx.beginPath();
      ctx.moveTo(sx, sy);
      ctx.quadraticCurveTo(e[0] * 1.02, e[1], (e[0] + hx) / 2, (e[1] + hy) / 2);
      ctx.lineTo(hx - (hx - e[0]) * 0.2, hy - (hy - e[1]) * 0.2);
      ctx.stroke();
    };
    ctx.strokeStyle = C.coatEdge;
    ctx.lineWidth = 0.255 + this.edge * 2;
    line();
    ctx.strokeStyle = back ? C.coatDark : C.coat;
    ctx.lineWidth = 0.26;
    line();
    if (back) return;

    // cuff, with its link
    const fx = hx - e[0];
    const fy = hy - e[1];
    const fl = Math.hypot(fx, fy) || 1;
    const nx = fx / fl;
    const ny = fy / fl;
    ctx.strokeStyle = C.shirt;
    ctx.lineWidth = 0.23;
    ctx.lineCap = "butt";
    ctx.beginPath();
    ctx.moveTo(hx - nx * 0.17, hy - ny * 0.17);
    ctx.lineTo(hx - nx * 0.09, hy - ny * 0.09);
    ctx.stroke();
    ctx.lineCap = "round";
    ctx.fillStyle = accent;
    oval(ctx, hx - nx * 0.13, hy - ny * 0.13, 0.026, 0.026);

    // white glove
    const kind = (side < 0 ? this.pose.aHand : this.pose.bHand) ?? "glove";
    ctx.save();
    ctx.translate(hx, hy);
    ctx.fillStyle = C.glove;
    ctx.strokeStyle = C.gloveShade;
    ctx.lineWidth = 0.022;
    if (kind === "point") {
      // one finger, up: to the lips, to the chin, on the bridge of his glasses
      ctx.lineWidth = 0.125;
      ctx.beginPath();
      ctx.moveTo(-side * 0.01, 0);
      ctx.lineTo(-side * 0.035, -0.19);
      ctx.stroke();
      ctx.strokeStyle = C.glove;
      ctx.lineWidth = 0.09;
      ctx.stroke();
      ctx.strokeStyle = C.gloveShade;
      ctx.lineWidth = 0.022;
      disc(ctx, 0, 0.02, 0.138);
    } else if (kind === "flat") {
      const up = this.mood === "approval" ? -Math.PI / 2 : Math.atan2(ny, nx);
      ctx.rotate(up + Math.PI / 2);
      for (const [x, y, a] of [[-0.085, -0.17, -0.2], [0, -0.2, 0], [0.085, -0.17, 0.2]] as const) {
        ctx.save();
        ctx.translate(x, y);
        ctx.rotate(a);
        rounded(ctx, -0.045, -0.09, 0.09, 0.2, 0.045);
        ctx.fill();
        ctx.stroke();
        ctx.restore();
      }
      ctx.beginPath();
      ctx.ellipse(-side * 0.14, -0.02, 0.045, 0.095, -side * 0.7, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      disc(ctx, 0, 0, 0.135);
    } else {
      disc(ctx, 0, 0, 0.142);
      ctx.beginPath();
      ctx.arc(0.01, 0.01, 0.075, 0.2, 1.7);
      ctx.stroke();
    }
    ctx.restore();
  }

  // ── What he holds ──
  private held(ctx: CanvasRenderingContext2D, accent: string) {
    const k = this.propK;
    if (this.prop === "none" || k <= 0.01) return;
    const ax = this.hand.ax.x;
    const ay = this.hand.ay.x;
    const bx = this.hand.bx.x;
    const by = this.hand.by.x;
    const t = this.t;
    ctx.save();
    ctx.globalAlpha = Math.min(1, k * 1.5);
    switch (this.prop) {
      case "towel": {
        // a folded napkin over the forearm
        const x = ax - 0.27;
        const y = ay - 0.13;
        ctx.translate(x, y);
        ctx.scale(1, k);
        ctx.fillStyle = C.shirt;
        ctx.beginPath();
        ctx.moveTo(-0.13, -0.01);
        ctx.quadraticCurveTo(0, -0.07, 0.13, -0.01);
        ctx.lineTo(0.145, 0.4);
        ctx.lineTo(0.05, 0.44);
        ctx.lineTo(-0.05, 0.41);
        ctx.lineTo(-0.14, 0.45);
        ctx.closePath();
        ctx.fill();
        ctx.strokeStyle = C.shirtShade;
        ctx.lineWidth = 0.022;
        ctx.beginPath();
        ctx.moveTo(-0.045, 0.03);
        ctx.lineTo(-0.05, 0.4);
        ctx.moveTo(0.05, 0.03);
        ctx.lineTo(0.05, 0.42);
        ctx.stroke();
        ctx.strokeStyle = accent;
        ctx.lineWidth = 0.03;
        ctx.beginPath();
        ctx.moveTo(-0.135, 0.33);
        ctx.lineTo(-0.05, 0.3);
        ctx.lineTo(0.05, 0.32);
        ctx.lineTo(0.14, 0.29);
        ctx.stroke();
        break;
      }
      case "tray": {
        // a silver tray, and on it a card with the question
        ctx.translate(ax, ay - 0.2);
        ctx.scale(k, k);
        ctx.rotate(this.calm ? 0 : Math.sin(t * 2.6) * 0.03);
        ctx.fillStyle = C.silverShade;
        oval(ctx, 0, 0.035, 0.44, 0.085);
        ctx.fillStyle = C.silver;
        oval(ctx, 0, 0, 0.44, 0.08);
        ctx.strokeStyle = "#fff";
        ctx.lineWidth = 0.018;
        ctx.beginPath();
        ctx.ellipse(0, 0, 0.35, 0.052, 0, 0, Math.PI * 2);
        ctx.stroke();
        const hop = this.calm ? 0 : Math.abs(Math.sin(t * 2.6)) * 0.05;
        ctx.translate(0, -0.27 - hop);
        ctx.rotate(-0.07);
        ctx.fillStyle = "#fffaf0";
        rounded(ctx, -0.23, -0.24, 0.46, 0.46, 0.05);
        ctx.fill();
        ctx.fillStyle = "#b86a12";
        ctx.font = "800 0.4px Georgia, serif";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText("?", 0, 0.01);
        break;
      }
      case "bell": {
        ctx.translate(bx, by - 0.12);
        ctx.scale(k, k);
        ctx.rotate(this.calm ? 0.12 : 0.12 + Math.sin(t * 24) * 0.24 * ring(t));
        ctx.fillStyle = "#4a3524";
        rounded(ctx, -0.045, -0.16, 0.09, 0.2, 0.04);
        ctx.fill();
        ctx.translate(0, -0.18);
        ctx.fillStyle = accent;
        ctx.beginPath();
        ctx.moveTo(-0.07, 0);
        ctx.bezierCurveTo(-0.18, -0.06, -0.15, -0.24, -0.25, -0.31);
        ctx.quadraticCurveTo(0, -0.38, 0.25, -0.31);
        ctx.bezierCurveTo(0.15, -0.24, 0.18, -0.06, 0.07, 0);
        ctx.closePath();
        ctx.fill();
        ctx.fillStyle = "rgba(255,255,255,.4)";
        oval(ctx, -0.08, -0.2, 0.025, 0.075);
        ctx.fillStyle = "#5b4120";
        oval(ctx, 0, -0.35, 0.06, 0.045);
        break;
      }
      case "watch": {
        ctx.strokeStyle = accent;
        ctx.lineWidth = 0.024;
        ctx.beginPath();
        ctx.moveTo(ax, ay);
        ctx.quadraticCurveTo(0, ay + 0.32, 0.12, -0.67);
        ctx.stroke();
        ctx.translate(ax, ay - 0.14);
        ctx.scale(k, k);
        ctx.fillStyle = accent;
        oval(ctx, 0, 0, 0.17, 0.17);
        ctx.fillStyle = C.shirt;
        oval(ctx, 0, 0, 0.125, 0.125);
        ctx.strokeStyle = C.ink;
        ctx.lineWidth = 0.022;
        ctx.beginPath();
        ctx.moveTo(0.05, 0.02);
        ctx.lineTo(0, 0);
        ctx.lineTo(0, -0.085);
        ctx.stroke();
        break;
      }
      case "book": {
        ctx.translate(0, ay - 0.05);
        ctx.scale(k * 1.12, k * 1.2);
        for (const d of [-1, 1]) {
          ctx.fillStyle = "#8c3f3c";
          ctx.beginPath();
          ctx.moveTo(0, -0.17);
          ctx.lineTo(d * 0.46, -0.26);
          ctx.lineTo(d * 0.46, 0.17);
          ctx.lineTo(0, 0.25);
          ctx.closePath();
          ctx.fill();
          ctx.fillStyle = d < 0 ? "rgba(0,0,0,.12)" : "rgba(0,0,0,.24)";
          ctx.fill();
        }
        ctx.strokeStyle = accent;
        ctx.lineWidth = 0.04;
        ctx.beginPath();
        ctx.moveTo(0, -0.17);
        ctx.lineTo(0, 0.25);
        ctx.stroke();
        // the page he is turning
        const turn = (t % 6) / 0.7;
        if (turn < 1 && !this.calm) {
          const x = Math.cos(turn * Math.PI) * 0.42;
          ctx.fillStyle = "#fffaf0";
          ctx.beginPath();
          ctx.moveTo(0, -0.18);
          ctx.quadraticCurveTo(x * 0.5, -0.42, x, -0.34);
          ctx.lineTo(x, -0.26);
          ctx.lineTo(0, -0.1);
          ctx.closePath();
          ctx.fill();
        }
        break;
      }
      case "pad": {
        ctx.save();
        ctx.translate(0.02, ay - 0.02);
        ctx.rotate(-0.08);
        ctx.scale(k, k);
        ctx.fillStyle = "#fffaf0";
        rounded(ctx, -0.33, -0.2, 0.56, 0.42, 0.04);
        ctx.fill();
        ctx.fillStyle = accent;
        rounded(ctx, -0.33, -0.2, 0.56, 0.08, 0.03);
        ctx.fill();
        ctx.strokeStyle = "rgba(42,36,34,.45)";
        ctx.lineWidth = 0.022;
        ctx.beginPath();
        for (const y of [-0.04, 0.05, 0.14]) {
          ctx.moveTo(-0.26, y);
          ctx.lineTo(y > 0.1 ? -0.02 : 0.15, y);
        }
        ctx.stroke();
        ctx.restore();
        ctx.strokeStyle = C.ink;
        ctx.lineWidth = 0.045;
        ctx.beginPath();
        ctx.moveTo(bx - 0.1, by + 0.13);
        ctx.lineTo(bx + 0.12, by - 0.3);
        ctx.stroke();
        break;
      }
      case "baton": {
        ctx.strokeStyle = "#fffaf0";
        ctx.lineWidth = 0.034;
        ctx.beginPath();
        ctx.moveTo(bx + 0.04, by + 0.03);
        ctx.lineTo(bx - 0.18 + Math.sin(t * 3.4) * 0.12 * (this.calm ? 0 : 1), by - 0.52 * k);
        ctx.stroke();
        ctx.fillStyle = accent;
        oval(ctx, bx + 0.04, by + 0.03, 0.05, 0.05);
        break;
      }
    }
    ctx.restore();
  }

  // ── The head, around its own centre ──
  private head(ctx: CanvasRenderingContext2D, inp: BotInput) {
    const yaw = this.yaw;
    const pitch = this.pitch - this.bow * 0.9;
    const pose = this.pose;
    const t = this.t;

    // neck and collar
    ctx.fillStyle = C.skinShade;
    ctx.fillRect(-0.2, 0.7, 0.4, 0.28 - this.bow * 0.28);
    ctx.save();
    ctx.translate(0, SHOULDER_Y - HEAD_Y - this.bow * 0.36);
    ctx.fillStyle = C.shirt;
    ctx.beginPath();
    ctx.moveTo(-0.27, -0.21);
    ctx.lineTo(0, -0.02);
    ctx.lineTo(0.27, -0.21);
    ctx.lineTo(0.2, 0.03);
    ctx.lineTo(0, 0.02);
    ctx.lineTo(-0.2, 0.03);
    ctx.closePath();
    ctx.fill();
    ctx.translate(0, -SHOULDER_Y);
    this.bowTie(ctx, inp.accent);
    ctx.restore();

    // hair at the back and sides; the crown is bare, as on the emblem
    for (const d of [-1, 1]) {
      const x = d * 0.8 - yaw * 0.1;
      ctx.fillStyle = C.hairDark;
      oval(ctx, x, -0.1, 0.24, 0.42);
      ctx.fillStyle = C.hair;
      oval(ctx, x + d * 0.03, -0.22, 0.2, 0.3);
      oval(ctx, x + d * 0.05, 0.05, 0.16, 0.2);
    }
    // ears
    for (const d of [-1, 1]) {
      const x = d * 0.88 - yaw * 0.05;
      ctx.fillStyle = d > 0 ? C.skinShade : C.skin;
      oval(ctx, x, 0.08, 0.14, 0.2);
      ctx.fillStyle = "rgba(160,95,65,.4)";
      oval(ctx, x + d * 0.01, 0.09, 0.065, 0.11);
    }

    // skull: a high crown and a gentle jaw
    const skull = new Path2D();
    skull.moveTo(0, -0.98);
    skull.bezierCurveTo(0.58, -0.98, 0.88, -0.6, 0.87, -0.06);
    skull.bezierCurveTo(0.86, 0.5, 0.56, 0.88, 0, 0.88);
    skull.bezierCurveTo(-0.56, 0.88, -0.86, 0.5, -0.87, -0.06);
    skull.bezierCurveTo(-0.88, -0.6, -0.58, -0.98, 0, -0.98);
    ctx.fillStyle = C.skinShade;
    ctx.fill(skull);
    ctx.save();
    ctx.clip(skull);
    ctx.fillStyle = C.skin;
    oval(ctx, -0.13, -0.09, 0.9, 0.98);
    // light on the bare crown
    ctx.fillStyle = C.skinLight;
    ctx.save();
    ctx.translate(-0.3 + yaw * 0.05, -0.68 - pitch * 0.12);
    ctx.rotate(-0.5);
    oval(ctx, 0, 0, 0.25, 0.1);
    ctx.restore();
    // hair coming forward at the temples
    for (const d of [-1, 1]) {
      const x = d * 0.93 + yaw * 0.2; // at the front of the head, so it turns with the face
      ctx.fillStyle = C.hair;
      ctx.beginPath();
      ctx.moveTo(x, -0.74);
      ctx.quadraticCurveTo(x - d * 0.24, -0.5, x - d * 0.16, -0.18);
      ctx.quadraticCurveTo(x - d * 0.17, 0.02, x - d * 0.08, 0.2);
      ctx.lineTo(x + d * 0.4, 0.2);
      ctx.lineTo(x + d * 0.4, -0.74);
      ctx.closePath();
      ctx.fill();
      ctx.strokeStyle = C.hairLight;
      ctx.lineWidth = 0.03;
      ctx.beginPath();
      ctx.moveTo(x - d * 0.03, -0.56);
      ctx.quadraticCurveTo(x - d * 0.13, -0.4, x - d * 0.08, -0.16);
      ctx.stroke();
    }

    // ── Face: everything on it slides together as he turns ──
    const fx = yaw * 0.36;
    const fy = -pitch * 0.24;
    ctx.translate(fx, fy);
    const near_ = (d: number) => clamp(1 - Math.max(0, d * yaw) * 0.3, 0.6, 1); // the far side foreshortens

    // cheeks
    const warm = this.mood === "love" || this.mood === "finished" || this.mood === "greeting" || this.mood === "music" ? 0.5 : 0.24;
    ctx.fillStyle = `rgba(226,120,95,${warm})`;
    for (const d of [-1, 1]) oval(ctx, d * 0.47 * near_(d), 0.36, 0.15 * near_(d), 0.1);

    const eyeX = 0.31;
    const eyes = pose.eyes;
    for (const d of [-1, 1]) {
      const x = d * eyeX * near_(d);
      const w = near_(d);
      ctx.save();
      ctx.translate(x, 0.05);
      ctx.scale(w, 1);
      // lens
      ctx.fillStyle = "rgba(255,255,255,.4)";
      oval(ctx, 0, 0, 0.245, 0.245);
      ctx.strokeStyle = C.ink;
      ctx.fillStyle = C.ink;
      ctx.lineWidth = 0.062;
      const lid = eyes === "open" || eyes === "wide" ? this.lid : 1;
      if (eyes === "happy") {
        ctx.beginPath();
        ctx.arc(0, 0.055, 0.105, 1.1 * Math.PI, 1.9 * Math.PI);
        ctx.stroke();
      } else if (eyes === "closed" || lid < 0.18) {
        ctx.beginPath();
        ctx.arc(0, -0.05, 0.105, 0.14 * Math.PI, 0.86 * Math.PI);
        ctx.stroke();
      } else if (eyes === "down") {
        ctx.beginPath();
        ctx.arc(0, -0.01, 0.105, 0.05 * Math.PI, 0.95 * Math.PI);
        ctx.closePath();
        ctx.fill();
      } else if (eyes === "line") {
        ctx.beginPath();
        ctx.moveTo(-0.1, d * 0.012);
        ctx.lineTo(0.1, -d * 0.012);
        ctx.stroke();
      } else if (eyes === "spiral") {
        ctx.lineWidth = 0.03;
        ctx.beginPath();
        for (let i = 0; i < 50; i++) {
          const a = i * 0.33 + t * 7 * d;
          ctx.lineTo(Math.cos(a) * i * 0.0032, Math.sin(a) * i * 0.0032);
        }
        ctx.stroke();
      } else {
        const big = eyes === "wide" ? 1.14 : inp.hovered ? 1.07 : 1;
        const px = yaw * 0.05;
        const py = -pitch * 0.05;
        oval(ctx, px, py, 0.088 * big, 0.118 * big * lid);
        ctx.fillStyle = "#fff";
        oval(ctx, px - 0.028, py - 0.045 * lid, 0.03, 0.034 * lid);
      }
      // rim
      ctx.strokeStyle = "#3b3431";
      ctx.lineWidth = 0.04;
      ctx.beginPath();
      ctx.arc(0, 0, 0.245, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();

      // brow
      const i = d < 0 ? 0 : 1;
      ctx.save();
      ctx.translate(x, -0.28 - this.lift[i]);
      ctx.scale(w, 1);
      ctx.rotate(d * this.brow);
      ctx.strokeStyle = C.hairDark;
      ctx.lineWidth = 0.078;
      ctx.beginPath();
      ctx.moveTo(-0.15, 0.015);
      ctx.quadraticCurveTo(0, -0.06, 0.15, 0.015);
      ctx.stroke();
      ctx.restore();
    }
    // bridge, and the cord from one lens
    ctx.strokeStyle = "#3b3431";
    ctx.lineWidth = 0.04;
    ctx.beginPath();
    ctx.moveTo(-eyeX * near_(-1) + 0.245 * near_(-1), 0.03);
    ctx.quadraticCurveTo(0, -0.03, eyeX * near_(1) - 0.245 * near_(1), 0.03);
    ctx.stroke();
    ctx.strokeStyle = inp.accent;
    ctx.lineWidth = 0.022;
    ctx.beginPath();
    ctx.moveTo((eyeX + 0.235) * near_(1), 0.09);
    ctx.quadraticCurveTo((eyeX + 0.36) * near_(1), 0.42, (eyeX + 0.22) * near_(1), 0.95);
    ctx.stroke();

    // nose
    ctx.strokeStyle = "#c58d69";
    ctx.lineWidth = 0.05;
    ctx.beginPath();
    ctx.moveTo(-0.055 + yaw * 0.05, 0.25);
    ctx.quadraticCurveTo(yaw * 0.09, 0.33, 0.065 + yaw * 0.05, 0.24);
    ctx.stroke();

    // mouth, under the moustache
    const m = this.mouth.x;
    const glad = ["finished", "love", "greeting", "music"].includes(this.mood);
    if (m > 0.06) {
      ctx.fillStyle = "#7c3530";
      oval(ctx, 0, 0.545 + m * 0.03, 0.11, 0.035 + m * 0.085);
      ctx.fillStyle = "#e58f82";
      oval(ctx, 0, 0.575 + m * 0.07, 0.06, 0.02 + m * 0.025);
    } else {
      ctx.strokeStyle = "#8a4a3c";
      ctx.lineWidth = 0.045;
      ctx.beginPath();
      const bend = this.mood === "annoyed" ? -0.045 : glad ? 0.1 : 0.05;
      ctx.moveTo(-0.13, 0.54);
      ctx.quadraticCurveTo(0, 0.54 + bend, 0.13, 0.54);
      ctx.stroke();
    }
    // moustache
    const twitch = this.mood === "talking" ? m * 0.03 : 0;
    for (const d of [-1, 1]) {
      ctx.fillStyle = C.hairDark;
      ctx.beginPath();
      ctx.moveTo(0, 0.395 - twitch);
      ctx.bezierCurveTo(d * 0.12, 0.345 - twitch, d * 0.25, 0.42, d * 0.33, 0.4 + (glad ? -0.035 : 0));
      ctx.bezierCurveTo(d * 0.28, 0.53, d * 0.1, 0.52, 0, 0.47 - twitch);
      ctx.closePath();
      ctx.fill();
    }
    ctx.restore();

    // a thin darker edge, so he also stands out on a bright wallpaper
    ctx.strokeStyle = "rgba(92,56,38,.5)";
    ctx.lineWidth = 0.026;
    ctx.beginPath();
    ctx.rect(-1, -1.1, 2, 0.42); // the bare crown and the jaw; the sides are hair
    ctx.rect(-1, 0.22, 2, 0.8);
    ctx.clip();
    ctx.stroke(skull);
  }

  private air(ctx: CanvasRenderingContext2D, accent: string) {
    for (const p of this.particles) {
      ctx.save();
      ctx.translate(p.x, p.y);
      ctx.globalAlpha = Math.min(1, (1 - p.life / p.max) * 1.8) * Math.min(1, p.life * 6);
      if (p.kind === "z") {
        ctx.fillStyle = "#c9c4e8";
        ctx.font = `600 ${0.3 + p.life * 0.09}px Georgia, serif`;
        ctx.fillText("z", 0, 0);
      } else if (p.kind === "heart") {
        ctx.fillStyle = "#ec7a78";
        ctx.beginPath();
        ctx.moveTo(0, 0.1);
        ctx.bezierCurveTo(-0.24, -0.06, -0.1, -0.24, 0, -0.1);
        ctx.bezierCurveTo(0.1, -0.24, 0.24, -0.06, 0, 0.1);
        ctx.fill();
      } else if (p.kind === "note") {
        ctx.rotate(Math.sin(p.life * 3 + p.seed) * 0.25);
        ctx.fillStyle = accent;
        ctx.strokeStyle = accent;
        ctx.lineWidth = 0.045;
        oval(ctx, 0, 0, 0.09, 0.068);
        ctx.beginPath();
        ctx.moveTo(0.075, 0);
        ctx.lineTo(0.075, -0.3);
        ctx.quadraticCurveTo(0.12, -0.2, 0.2, -0.2);
        ctx.stroke();
      } else {
        ctx.fillStyle = accent;
        ctx.beginPath();
        for (let i = 0; i < 8; i++) {
          const a = (i / 8) * Math.PI * 2;
          const r = i % 2 ? 0.03 : 0.1;
          ctx.lineTo(Math.cos(a) * r, Math.sin(a) * r);
        }
        ctx.closePath();
        ctx.fill();
      }
      ctx.restore();
    }
  }
}

/** The bell: a good shake, then a pause */
const ring = (t: number) => (t % 1.7 < 0.9 ? 1 : 0.08);

function oval(ctx: CanvasRenderingContext2D, x: number, y: number, rx: number, ry: number) {
  ctx.beginPath();
  ctx.ellipse(x, y, Math.max(0.001, rx), Math.max(0.001, ry), 0, 0, Math.PI * 2);
  ctx.fill();
}

function disc(ctx: CanvasRenderingContext2D, x: number, y: number, r: number) {
  ctx.beginPath();
  ctx.arc(x, y, r, 0, Math.PI * 2);
  ctx.fill();
  ctx.stroke();
}

function rounded(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) {
  ctx.beginPath();
  ctx.roundRect(x, y, w, h, r);
}

/** What he should be doing, from what is going on: the same answer in the notch and in the app */
export function moodFor(s: {
  approval?: boolean;
  bell?: boolean;
  halted?: boolean;
  orb: "idle" | "listening" | "processing" | "speaking";
  finished?: boolean;
  greeting?: boolean;
  notes?: boolean;
  focus?: boolean;
  music?: boolean;
  sleepy?: boolean;
}): BotMood {
  if (s.approval) return "approval";
  if (s.bell) return "reminder";
  if (s.halted) return "muted";
  if (s.orb !== "idle") return ({ listening: "listening", processing: "thinking", speaking: "talking" } as const)[s.orb];
  if (s.finished) return "finished";
  if (s.greeting) return "greeting";
  if (s.notes) return "notes";
  if (s.focus) return "reading";
  if (s.music) return "music";
  return s.sleepy ? "sleeping" : "idle";
}
