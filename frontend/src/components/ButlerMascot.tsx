import React, { useEffect, useRef, useState } from "react";
import { ButlerBot, type BotMood, type Stand } from "../mascot/butlerBot";

interface ButlerMascotProps {
  mood: BotMood;
  /** Canvas size in CSS px */
  width: number;
  height: number;
  /** Where he stands on it and how big he is; he walks there when it changes. Left out, he fills the canvas. */
  stand?: Stand;
  accent?: string;
  /** Hover / click / triple-click reactions */
  interactive?: boolean;
  /** Nobody can see him: stop drawing */
  asleep?: boolean;
  className?: string;
  style?: React.CSSProperties;
  onClick?: () => void;
  /** Bump this to make him squish (e.g. landing from a hop) */
  bump?: number;
}

// Page-wide pointer so he watches you anywhere on it. The desktop windows are only as big as he is, so
// desktop_island.py tells them where the pointer is on the rest of the screen.
const pointer = { x: 0, y: 0, known: false };
const pointAt = (x: number, y: number) => {
  pointer.x = x;
  pointer.y = y;
  pointer.known = true;
};
if (typeof window !== "undefined") {
  window.addEventListener("pointermove", (e) => pointAt(e.clientX, e.clientY), { passive: true });
  (window as Window & { __alfredPointer?: typeof pointAt }).__alfredPointer = pointAt;
}

export const ButlerMascot: React.FC<ButlerMascotProps> = ({ mood, width, height, stand, accent = "#d4a956", interactive = false, asleep = false, className = "", style, onClick, bump = 0 }) => {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const live = useRef({ mood, accent, stand, interactive, asleep, asleepSince: 0, hovered: false, override: null as BotMood | null, overrideUntil: 0, clicks: [] as number[], hoverSince: 0, lastLove: 0 });
  const botRef = useRef<ButlerBot | null>(null);
  const wake = useRef<() => void>(() => undefined);

  useEffect(() => {
    const L = live.current;
    if (asleep && !L.asleep) L.asleepSince = performance.now();
    if (!interactive) L.hovered = false;
    const changed = L.mood !== mood || L.stand?.r !== stand?.r || L.stand?.y !== stand?.y || L.asleep !== asleep;
    Object.assign(L, { mood, accent, stand, interactive, asleep });
    if (changed) wake.current();
  });

  useEffect(() => {
    if (bump) botRef.current?.squish(0.3);
  }, [bump]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const bot = new ButlerBot();
    botRef.current = bot;
    const ctx = canvas.getContext("2d")!;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)");
    let raf = 0;
    let nap = 0;
    let last = performance.now();
    // The notch is there all day, so he is drawn only as often as it shows: every frame while he moves about or is
    // large, about twenty a second when small, and not at all while nobody can see him
    const next = (wait: number) => {
      if (wait < 17) raf = requestAnimationFrame(frame);
      else nap = window.setTimeout(() => (raf = requestAnimationFrame(frame)), wait - 12);
    };
    wake.current = () => {
      cancelAnimationFrame(raf);
      window.clearTimeout(nap);
      raf = requestAnimationFrame(frame);
    };

    const frame = (now: number) => {
      const L = live.current;
      if (document.hidden || (L.asleep && now - L.asleepSince > 700)) {
        last = now;
        next(1000);
        return;
      }
      next(bot.moving || L.hovered ? 0 : (L.stand?.r ?? 40) < 20 ? 50 : bot.busy ? 0 : 33);
      const dt = (now - last) / 1000;
      last = now;

      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const cssW = canvas.clientWidth;
      const cssH = canvas.clientHeight;
      if (!cssW || !cssH) return;
      if (canvas.width !== Math.round(cssW * dpr) || canvas.height !== Math.round(cssH * dpr)) {
        canvas.width = Math.round(cssW * dpr);
        canvas.height = Math.round(cssH * dpr);
      }

      const t = now / 1000;
      // Hovering patiently for ~1.9 s earns some love (at most every 6 s)
      if (L.interactive && L.hovered && L.hoverSince && t - L.hoverSince > 1.9 && t - L.lastLove > 6 && !L.override) {
        L.override = "love";
        L.overrideUntil = t + 1.6;
        L.lastLove = t;
      }
      if (L.override && t > L.overrideUntil) L.override = null;

      const rect = canvas.getBoundingClientRect();
      const headX = rect.left + (L.stand?.x ?? cssW / 2);
      const headY = rect.top + (L.stand ? L.stand.y - 2.1 * L.stand.r : cssH * 0.35);
      const input = {
        mood: L.override ?? L.mood,
        lookX: pointer.known ? Math.tanh((pointer.x - headX) / 260) : 0,
        lookY: pointer.known ? -Math.tanh((pointer.y - headY) / 200) : 0,
        hovered: L.hovered,
        accent: L.accent,
      };
      bot.calm = still.matches;
      bot.update(dt, input, L.stand);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, cssW, cssH);
      bot.draw(ctx, cssW, cssH, input);
    };
    raf = requestAnimationFrame(frame);
    return () => {
      cancelAnimationFrame(raf);
      window.clearTimeout(nap);
    };
  }, []);

  const handleEnter = () => {
    if (!interactive) return;
    live.current.hovered = true;
    live.current.hoverSince = performance.now() / 1000;
    botRef.current?.blink();
  };
  const handleLeave = () => {
    live.current.hovered = false;
    live.current.hoverSince = 0;
  };
  const handleClick = () => {
    onClick?.();
    if (!interactive) return;
    const L = live.current;
    const t = performance.now() / 1000;
    L.hoverSince = t;
    L.clicks = [...L.clicks.filter((c) => t - c < 0.8), t];
    botRef.current?.squish();
    if (L.clicks.length >= 3) {
      L.clicks = [];
      L.override = "dizzy";
      L.overrideUntil = t + 3.3;
    } else if (L.override !== "dizzy") {
      L.override = "annoyed";
      L.overrideUntil = t + 0.8;
    }
  };

  return (
    <canvas
      ref={canvasRef}
      aria-hidden
      className={className}
      style={{ width, height, display: "block", cursor: interactive || onClick ? "pointer" : undefined, ...style }}
      onPointerEnter={handleEnter}
      onPointerLeave={handleLeave}
      onClick={handleClick}
    />
  );
};

// ── Desktop butler (?mode=mascot) ──
// desktop_island.py hosts this page in a hidden window and paints his frames into a
// per-pixel-alpha layered window (WebView2 itself can't be see-through: window regions and
// colour keys leave a dark fill), so on the desktop only the butler shows.

interface MascotBridge {
  frame?: (bgraBase64: string, w: number, h: number) => Promise<unknown> | void;
}
type ButlerWindow = Window & {
  pywebview?: { api?: MascotBridge };
  __butler?: { set: (reason: string, accent?: string) => void; land: () => void; home: () => void };
};
const butlerWindow = () => window as ButlerWindow;

const OUT_MOODS: Record<string, BotMood> = { approval: "approval", sentry: "reminder", reminder: "reminder" };

/** The canvas as premultiplied, top-down BGRA in base64 — what UpdateLayeredWindow wants. */
function canvasToBgra(canvas: HTMLCanvasElement): { data: string; w: number; h: number } | null {
  const ctx = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  if (!ctx || !w || !h) return null;
  const src = ctx.getImageData(0, 0, w, h).data;
  const out = new Uint8Array(src.length);
  for (let i = 0; i < src.length; i += 4) {
    const a = src[i + 3];
    out[i] = (src[i + 2] * a + 127) / 255;
    out[i + 1] = (src[i + 1] * a + 127) / 255;
    out[i + 2] = (src[i] * a + 127) / 255;
    out[i + 3] = a;
  }
  let bin = "";
  for (let i = 0; i < out.length; i += 0x8000) bin += String.fromCharCode(...out.subarray(i, i + 0x8000));
  return { data: btoa(bin), w, h };
}

export const DesktopButler: React.FC = () => {
  const [mood, setMood] = useState<BotMood>("idle");
  const [accent, setAccent] = useState("#d4a956");
  const [bump, setBump] = useState(0);
  const [out, setOut] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);
  const activeUntil = useRef(0); // only stream frames while he's out (or about to be)

  useEffect(() => {
    for (const el of [document.documentElement, document.body, document.getElementById("root")]) {
      if (!el) continue;
      el.style.background = "transparent";
      el.style.margin = "0";
      el.style.overflow = "hidden";
    }
    const w = butlerWindow();
    w.__butler = {
      set: (reason, acc) => {
        activeUntil.current = Infinity;
        setMood(OUT_MOODS[reason] ?? "approval");
        setOut(true);
        if (acc) setAccent(acc);
      },
      land: () => setBump((b) => b + 1),
      home: () => {
        activeUntil.current = performance.now() + 1500;
        setMood("idle");
        setOut(false);
      },
    };
    return () => {
      delete w.__butler;
    };
  }, []);

  // Stream his frames (~25 fps) to the layered window; one in flight at a time
  useEffect(() => {
    let pending = false;
    const id = window.setInterval(() => {
      const api = butlerWindow().pywebview?.api;
      const canvas = wrapRef.current?.querySelector("canvas");
      if (pending || !api?.frame || !canvas || performance.now() > activeUntil.current) return;
      const f = canvasToBgra(canvas);
      if (!f) return;
      pending = true;
      Promise.resolve(api.frame(f.data, f.w, f.h)).finally(() => {
        pending = false;
      });
    }, 40);
    return () => window.clearInterval(id);
  }, []);

  // The window he is drawn in comes out a little smaller than asked for, so his size is his own
  const side = 150;
  // As small as in the notch when he leaves it and when he goes back in, full size while he's out
  const stand = out ? { x: side / 2, y: side - 8, r: side / 3.55 } : { x: side / 2, y: side / 2 + 24, r: 11.6 };
  return (
    <div ref={wrapRef} style={{ width: side, height: side }}>
      <ButlerMascot mood={mood} width={side} height={side} stand={stand} accent={accent} bump={bump} asleep={!out} />
    </div>
  );
};

export default ButlerMascot;
