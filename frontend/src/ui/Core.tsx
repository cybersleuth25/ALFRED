import { useEffect, useRef } from 'react';
import { useReducedMotion } from 'motion/react';
import type { OrbState } from '../lib/useAlfred';

type Mode = OrbState | 'halted' | 'paused' | 'offline';

interface CoreProps {
  state: OrbState;
  halted: boolean;
  paused: boolean;
  connected: boolean;
  /** Persona accent, #rrggbb */
  color: string;
  /** Drawn for a thumbnail (the notch): fewer, heavier strokes that survive being scaled down */
  compact?: boolean;
  /** Out of sight: stop drawing until it's back */
  asleep?: boolean;
  className?: string;
}

const TAU = Math.PI * 2;
const BARS = 120;

// How lively the ring is, and how fast the outer arcs turn, in each mode
const ENERGY: Record<Mode, number> = { offline: 0.03, halted: 0.02, paused: 0.07, idle: 0.13, listening: 0.5, processing: 0.26, speaking: 0.95 };
const SPIN: Record<Mode, number> = { offline: 0.02, halted: 0, paused: 0.03, idle: 0.1, listening: 0.22, processing: 1.25, speaking: 0.38 };
const TEMPO: Record<Mode, number> = { offline: 0.4, halted: 0, paused: 0.3, idle: 1.1, listening: 3.2, processing: 2.2, speaking: 7 };

function rgba(hex: string, a: number) {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim());
  const n = m ? parseInt(m[1], 16) : 0x72c6d9;
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${Math.max(0, Math.min(1, a))})`;
}

/**
 * The assistant, drawn: a ring that idles, leans in when it listens, sweeps while it thinks
 * and moves with its own voice. One canvas, animated outside React, so it costs nothing to
 * the rest of the page. With reduced motion it is redrawn once per state change instead.
 */
export default function Core({ state, halted, paused, connected, color, compact = false, asleep = false, className = '' }: CoreProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const live = useRef({ state, halted, paused, connected, color });
  const redraw = useRef<(() => void) | null>(null);
  const reduce = useReducedMotion();

  useEffect(() => {
    live.current = { state, halted, paused, connected, color };
    redraw.current?.();
  }, [state, halted, paused, connected, color]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    let w = 0;
    let h = 0;
    let raf = 0;
    let energy = ENERGY.idle;
    let spin = 0;
    let phase = 0;
    let last = performance.now();

    const draw = (now: number) => {
      const dt = Math.min(0.05, Math.max(0, (now - last) / 1000));
      last = now;
      const s = live.current;
      const mode: Mode = !s.connected ? 'offline' : s.halted ? 'halted' : s.paused ? 'paused' : s.state;
      energy = reduce ? ENERGY[mode] : energy + (ENERGY[mode] - energy) * Math.min(1, dt * 5);
      spin += SPIN[mode] * dt;
      phase += TEMPO[mode] * dt;

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);
      const cx = w / 2;
      const cy = h / 2;
      const R = Math.min(w, h) / 2 - 4;
      if (R <= 12) return;
      const bars = compact ? 40 : BARS;
      const ticks = compact ? 24 : 72;
      const heavy = compact ? 2.2 : 1;
      const quiet = mode === 'halted' || mode === 'offline';
      const tint = quiet ? '#8b9096' : s.color;

      // Light at the centre, brighter the more he is doing
      const glow = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 0.66);
      glow.addColorStop(0, rgba(tint, 0.1 + energy * 0.2));
      glow.addColorStop(0.55, rgba(tint, 0.03 + energy * 0.05));
      glow.addColorStop(1, rgba(tint, 0));
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(cx, cy, R * 0.66, 0, TAU);
      ctx.fill();

      // Outer dial: 72 ticks, every sixth one long
      ctx.lineCap = 'round';
      for (let i = 0; i < ticks; i++) {
        const a = (i / ticks) * TAU + spin * 0.12;
        const long = i % 6 === 0;
        ctx.strokeStyle = rgba(tint, long ? 0.5 : 0.2);
        ctx.lineWidth = (long ? 1.4 : 1) * heavy;
        ctx.beginPath();
        ctx.moveTo(cx + Math.cos(a) * R, cy + Math.sin(a) * R);
        ctx.lineTo(cx + Math.cos(a) * (R - (long ? 11 : 5)), cy + Math.sin(a) * (R - (long ? 11 : 5)));
        ctx.stroke();
      }

      // Three arcs turning against each other; they race while he is thinking
      const arcs = [
        { r: 0.88, len: 0.95, dir: 1, width: 1.5, alpha: 0.7 },
        { r: 0.815, len: 0.34, dir: -1.7, width: 3.5, alpha: 0.9 },
        { r: 0.75, len: 1.7, dir: 0.62, width: 1, alpha: 0.4 },
      ];
      for (const arc of arcs) {
        const start = spin * arc.dir + arc.r * 9;
        ctx.strokeStyle = rgba(tint, arc.alpha * (quiet ? 0.5 : 1));
        ctx.lineWidth = arc.width * heavy;
        ctx.beginPath();
        ctx.arc(cx, cy, R * arc.r, start, start + arc.len);
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(cx, cy, R * arc.r, start + Math.PI, start + Math.PI + arc.len * 0.6);
        ctx.stroke();
      }

      // The voice ring: bars around a circle, mirrored left and right like a spoken waveform
      const r0 = R * 0.5;
      const reach = R * 0.17;
      for (let i = 0; i < bars; i++) {
        const a = (i / bars) * TAU - Math.PI / 2;
        const j = (i <= bars / 2 ? i : bars - i) * (BARS / bars);
        let level: number;
        if (mode === 'speaking') {
          level = Math.abs(Math.sin(j * 0.37 + phase) * Math.sin(j * 0.11 - phase * 0.61)) * 0.8 + Math.abs(Math.sin(j * 1.7 + phase * 2.3)) * 0.2;
        } else if (mode === 'listening') {
          level = Math.sin(j * 0.21 - phase) * 0.5 + 0.5;
        } else if (mode === 'processing') {
          const d = Math.abs(((a - spin * 3.2) % TAU + TAU) % TAU - Math.PI) / Math.PI; // 1 at the sweep, 0 opposite
          level = Math.pow(d, 6);
        } else {
          level = (Math.sin(phase * 0.8) * 0.5 + 0.5) * 0.6 + 0.2;
        }
        const len = 2 + reach * energy * level;
        ctx.strokeStyle = rgba(tint, 0.28 + 0.6 * energy * level);
        ctx.lineWidth = 1.6 * heavy;
        ctx.beginPath();
        ctx.moveTo(cx + Math.cos(a) * r0, cy + Math.sin(a) * r0);
        ctx.lineTo(cx + Math.cos(a) * (r0 + len), cy + Math.sin(a) * (r0 + len));
        ctx.stroke();
      }

      // Inner rim
      ctx.strokeStyle = rgba(tint, 0.34);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.arc(cx, cy, R * 0.44, 0, TAU);
      ctx.stroke();
    };

    const frame = (now: number) => {
      raf = requestAnimationFrame(frame);
      if (now - last >= 11) draw(now); // 72 a second is plenty on a faster screen
    };
    const resize = () => {
      // Layout size, not the on-screen box: the notch scales this canvas with a transform, and a
      // size measured while it was shrunk to a dot would leave it blank once it grows
      w = canvas.clientWidth;
      h = canvas.clientHeight;
      canvas.width = Math.max(1, Math.round(w * dpr));
      canvas.height = Math.max(1, Math.round(h * dpr));
      if (reduce) draw(performance.now());
    };
    const observer = new ResizeObserver(resize);
    observer.observe(canvas);
    resize();

    if (reduce) {
      redraw.current = () => draw(performance.now());
    } else if (!asleep) {
      raf = requestAnimationFrame(frame);
    }
    // No point animating a tab nobody is looking at
    const onVisibility = () => {
      if (reduce || asleep) return;
      cancelAnimationFrame(raf);
      if (!document.hidden) {
        last = performance.now();
        raf = requestAnimationFrame(frame);
      }
    };
    document.addEventListener('visibilitychange', onVisibility);

    return () => {
      cancelAnimationFrame(raf);
      observer.disconnect();
      document.removeEventListener('visibilitychange', onVisibility);
      redraw.current = null;
    };
  }, [reduce, compact, asleep]);

  return <canvas ref={canvasRef} aria-hidden className={`block h-full w-full ${className}`} />;
}
