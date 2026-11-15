import { useEffect, useRef } from 'react';
import type { OrbState } from '../lib/useAlfred';

interface VoiceLineProps {
  state: OrbState;
  halted: boolean;
  color: string;
  className?: string;
}

interface Shape {
  amp: number; // px at the centre of the line
  speed: number;
  jitter: number; // 0..1, listening noise
  pulse: number; // 0..1, the travelling "thinking" highlight
  glow: number; // stroke alpha
}

// Each state reads differently at a glance: a resting line, a nervous one, a thought
// travelling along it, and a full voice.
const SHAPES: Record<OrbState | 'halted', Shape> = {
  idle: { amp: 2.5, speed: 0.35, jitter: 0, pulse: 0, glow: 0.38 },
  listening: { amp: 9, speed: 1.1, jitter: 1, pulse: 0, glow: 0.85 },
  processing: { amp: 2, speed: 0.6, jitter: 0, pulse: 1, glow: 0.5 },
  speaking: { amp: 24, speed: 2.1, jitter: 0.25, pulse: 0, glow: 1 },
  halted: { amp: 0, speed: 0, jitter: 0, pulse: 0, glow: 0.22 },
};

function hexToRgb(hex: string): [number, number, number] {
  const h = hex.replace('#', '');
  const v = h.length === 3 ? h.split('').map((c) => c + c).join('') : h.padEnd(6, '0');
  return [parseInt(v.slice(0, 2), 16), parseInt(v.slice(2, 4), 16), parseInt(v.slice(4, 6), 16)];
}

/** Alfred's presence: one hairline across the stage that breathes, listens, thinks and speaks. */
export default function VoiceLine({ state, halted, color, className = '' }: VoiceLineProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const target = useRef<Shape>(SHAPES.idle);
  const rgb = useRef(hexToRgb(color));

  useEffect(() => {
    target.current = SHAPES[halted ? 'halted' : state];
  }, [state, halted]);

  useEffect(() => {
    rgb.current = hexToRgb(color);
  }, [color]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)');
    const cur: Shape = { ...SHAPES.idle };
    let raf = 0;
    let t = 0;
    let last = performance.now();

    const draw = (now: number) => {
      raf = requestAnimationFrame(draw);
      if (document.hidden) return;
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      const still = reduce.matches;

      // Ease toward the target shape so state changes morph instead of snapping
      const k = still ? 1 : 1 - Math.exp(-dt * 5);
      for (const key of Object.keys(cur) as (keyof Shape)[]) cur[key] += (target.current[key] - cur[key]) * k;
      t += still ? 0 : dt * (0.4 + cur.speed);

      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = canvas.clientWidth;
      const h = canvas.clientHeight;
      if (!w || !h) return;
      if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);

      const mid = h / 2;
      const [r, g, b] = rgb.current;
      // A syllable envelope so speech has phrasing, not a constant hum
      const syllable = 0.5 + 0.5 * Math.abs(Math.sin(t * 2.9) * Math.sin(t * 1.3 + 0.8));

      const yAt = (x: number, phase: number) => {
        const u = x / w;
        const taper = Math.pow(Math.sin(Math.PI * u), 1.6);
        const wave =
          Math.sin(u * 9 + t * 2.2 + phase) * 0.6 +
          Math.sin(u * 23 - t * 3.1 + phase * 2) * 0.28 +
          Math.sin(u * 41 + t * 5.3) * 0.12;
        const noise = cur.jitter * (Math.sin(u * 97 + t * 13) * Math.sin(u * 61 - t * 9.7)) * 0.9;
        const env = cur.amp * (cur.jitter > 0.5 ? 1 : 0.35 + 0.65 * syllable);
        return mid + taper * env * (wave + noise);
      };

      const stroke = (phase: number, alpha: number, width: number) => {
        ctx.beginPath();
        for (let x = 0; x <= w; x += 2) {
          const y = yAt(x, phase);
          if (x === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        ctx.strokeStyle = `rgba(${r},${g},${b},${alpha})`;
        ctx.lineWidth = width;
        ctx.stroke();
      };

      // Two ghost strands give the voice some body when it's loud
      const body = Math.min(1, cur.amp / 24);
      if (body > 0.05) {
        stroke(1.7, 0.16 * body, 1);
        stroke(-2.3, 0.1 * body, 1);
      }
      stroke(0, cur.glow, 1.5);

      // Thinking: a bright segment travelling left to right
      if (cur.pulse > 0.02) {
        const span = Math.max(90, w * 0.12);
        const px = ((t * 0.55) % 1.3) * (w + span * 2) - span;
        const grad = ctx.createLinearGradient(px - span, 0, px + span, 0);
        grad.addColorStop(0, `rgba(${r},${g},${b},0)`);
        grad.addColorStop(0.5, `rgba(${r},${g},${b},${0.95 * cur.pulse})`);
        grad.addColorStop(1, `rgba(${r},${g},${b},0)`);
        ctx.beginPath();
        for (let x = Math.max(0, px - span); x <= Math.min(w, px + span); x += 2) {
          const y = yAt(x, 0);
          if (x <= Math.max(0, px - span)) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        ctx.strokeStyle = grad;
        ctx.lineWidth = 2;
        ctx.stroke();
      }
    };

    raf = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(raf);
  }, []);

  return <canvas ref={canvasRef} aria-hidden className={`block w-full ${className}`} />;
}
