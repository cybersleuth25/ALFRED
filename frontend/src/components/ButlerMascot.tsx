import React, { useEffect, useRef, useState } from "react";
import { ButlerBot, type BotMood } from "../mascot/butlerBot";

interface ButlerMascotProps {
  mood: BotMood;
  /** Canvas size in CSS px (the body is ~68% of this) */
  size: number;
  accent?: string;
  /** Hover / click / triple-click reactions */
  interactive?: boolean;
  className?: string;
  style?: React.CSSProperties;
  onClick?: () => void;
  /** Bump this to make him squish (e.g. landing from a hop) */
  bump?: number;
}

// Window-wide pointer so he watches you anywhere on the page
const pointer = { x: -1, y: -1 };
if (typeof window !== "undefined") {
  window.addEventListener("pointermove", (e) => {
    pointer.x = e.clientX;
    pointer.y = e.clientY;
  }, { passive: true });
}

export const ButlerMascot: React.FC<ButlerMascotProps> = ({ mood, size, accent = "#d4a956", interactive = false, className = "", style, onClick, bump = 0 }) => {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const live = useRef({ mood, accent, hovered: false, override: null as BotMood | null, overrideUntil: 0, clicks: [] as number[], hoverSince: 0, lastLove: 0 });
  const botRef = useRef<ButlerBot | null>(null);

  useEffect(() => {
    live.current.mood = mood;
    live.current.accent = accent;
  }, [mood, accent]);

  useEffect(() => {
    if (bump) botRef.current?.squish(0.3);
  }, [bump]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const bot = new ButlerBot();
    botRef.current = bot;
    const ctx = canvas.getContext("2d")!;
    let raf = 0;
    let last = performance.now();

    const frame = (now: number) => {
      raf = requestAnimationFrame(frame);
      const dt = (now - last) / 1000;
      last = now;
      if (document.hidden) return;

      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const cssW = canvas.clientWidth;
      const cssH = canvas.clientHeight;
      if (!cssW || !cssH) return;
      if (canvas.width !== Math.round(cssW * dpr) || canvas.height !== Math.round(cssH * dpr)) {
        canvas.width = Math.round(cssW * dpr);
        canvas.height = Math.round(cssH * dpr);
      }

      const L = live.current;
      const t = now / 1000;
      // Hovering patiently for ~1.9 s earns some love (at most every 6 s)
      if (interactive && L.hovered && L.hoverSince && t - L.hoverSince > 1.9 && t - L.lastLove > 6 && !L.override) {
        L.override = "love";
        L.overrideUntil = t + 1.6;
        L.lastLove = t;
      }
      if (L.override && t > L.overrideUntil) L.override = null;
      const effMood = L.override ?? L.mood;

      const rect = canvas.getBoundingClientRect();
      const cx = rect.left + rect.width / 2;
      const cy = rect.top + rect.height / 2;
      const lookX = pointer.x < 0 ? 0 : Math.tanh((pointer.x - cx) / 260);
      const lookY = pointer.y < 0 ? 0 : -Math.tanh((pointer.y - cy) / 200);

      const input = { mood: effMood, lookX, lookY, hovered: L.hovered, accent: L.accent };
      const rollYaw = bot.update(dt, input);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, cssW, cssH);
      bot.draw(ctx, cssW, cssH, input, rollYaw);
    };
    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
  }, [interactive]);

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
      className={className}
      style={{ width: size, height: size, display: "block", cursor: interactive || onClick ? "pointer" : undefined, ...style }}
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

const OUT_MOODS: Record<string, BotMood> = { approval: "approval", sentry: "listening", reminder: "talking" };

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
  const [side, setSide] = useState(() => Math.min(window.innerWidth, window.innerHeight) || 96);
  const wrapRef = useRef<HTMLDivElement>(null);
  const activeUntil = useRef(0); // only stream frames while he's out (or about to be)

  useEffect(() => {
    for (const el of [document.documentElement, document.body, document.getElementById("root")]) {
      if (!el) continue;
      el.style.background = "transparent";
      el.style.margin = "0";
      el.style.overflow = "hidden";
    }
    const onResize = () => setSide(Math.min(window.innerWidth, window.innerHeight));
    window.addEventListener("resize", onResize);
    const w = butlerWindow();
    w.__butler = {
      set: (reason, acc) => {
        activeUntil.current = Infinity;
        setMood(OUT_MOODS[reason] ?? "approval");
        if (acc) setAccent(acc);
      },
      land: () => setBump((b) => b + 1),
      home: () => {
        activeUntil.current = performance.now() + 1500;
        setMood("idle");
      },
    };
    return () => {
      window.removeEventListener("resize", onResize);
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

  return (
    <div ref={wrapRef} style={{ width: side, height: side }}>
      <ButlerMascot mood={mood} size={side} accent={accent} bump={bump} />
    </div>
  );
};

export default ButlerMascot;
