import { useEffect, useState, type ReactNode } from 'react';
import { motion, useReducedMotion } from 'motion/react';
import { Coffee, Lock, LockOpen, Play, Stop } from '@phosphor-icons/react';
import type { FocusState } from '../../lib/useAlfred';
import PageHeader from '../../ui/PageHeader';

interface FocusStats {
  total_sessions: number;
  total_hours: number;
  avg_focus_score: number;
  total_distractions: number;
  total_pomodoros: number;
  longest_session_min: number;
}

interface HeatmapCell {
  hour: number;
  distractions: number;
  active: boolean;
}

interface FocusPanelProps {
  focusState: FocusState | null;
}

const PHASE_SECONDS: Record<string, number> = { focus: 25 * 60, short_break: 5 * 60, long_break: 15 * 60 };
const PHASE_LABEL: Record<string, string> = { focus: 'Focus block', short_break: 'Short break', long_break: 'Long break' };

function mmss(sec: number) {
  return `${String(Math.floor(sec / 60)).padStart(2, '0')}:${String(Math.floor(sec % 60)).padStart(2, '0')}`;
}

function elapsed(start: number) {
  if (!start) return '0m';
  const s = Math.max(0, Math.floor(Date.now() / 1000 - start));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return h ? `${h}h ${m}m` : `${m}m`;
}

function Ring({ frac, isBreak, children }: { frac: number; isBreak: boolean; children: ReactNode }) {
  const size = 360;
  const r = 168;
  const c = 2 * Math.PI * r;
  // 60 minute-ticks around the dial, like a kitchen timer
  const ticks = Array.from({ length: 60 }, (_, i) => i);
  return (
    <div className="core-halo relative mx-auto aspect-square w-full max-w-[360px]">
      <svg viewBox={`0 0 ${size} ${size}`} className="absolute inset-0 h-full w-full -rotate-90" aria-hidden>
        {ticks.map((i) => {
          const a = (i / 60) * Math.PI * 2;
          const long = i % 5 === 0;
          const r1 = 150;
          const r2 = long ? 140 : 145;
          return (
            <line
              key={i}
              x1={180 + Math.cos(a) * r1}
              y1={180 + Math.sin(a) * r1}
              x2={180 + Math.cos(a) * r2}
              y2={180 + Math.sin(a) * r2}
              stroke={i / 60 < frac ? (isBreak ? 'var(--ok)' : 'var(--accent)') : 'var(--surface-3)'}
              strokeWidth={long ? 1.6 : 1}
              strokeLinecap="round"
            />
          );
        })}
        <circle cx="180" cy="180" r={r} fill="none" stroke="var(--surface-3)" strokeWidth="2" />
        <circle
          cx="180"
          cy="180"
          r={r}
          fill="none"
          stroke={isBreak ? 'var(--ok)' : 'var(--accent)'}
          strokeWidth="2.5"
          strokeLinecap="round"
          strokeDasharray={c}
          strokeDashoffset={c * (1 - frac)}
          style={{ transition: 'stroke-dashoffset 1s linear' }}
        />
      </svg>
      <div className="absolute inset-0 grid place-items-center text-center">{children}</div>
    </div>
  );
}

export default function FocusPanel({ focusState }: FocusPanelProps) {
  const reduce = useReducedMotion();
  const [stats, setStats] = useState<FocusStats | null>(null);
  const [heatmap, setHeatmap] = useState<HeatmapCell[]>([]);
  const [camAvailable, setCamAvailable] = useState(false);
  const [lockdown, setLockdown] = useState(false);
  const [toggling, setToggling] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const load = async () => {
      try {
        const [s, h, cam, st] = await Promise.all([
          fetch('/api/focus/stats').then((r) => r.json()),
          fetch('/api/focus/heatmap').then((r) => r.json()),
          fetch('/api/camera/status').then((r) => r.json()),
          fetch('/api/focus/status').then((r) => r.json()),
        ]);
        if (s?.stats) setStats(s.stats);
        if (h?.heatmap) setHeatmap(h.heatmap);
        setCamAvailable(cam?.available === true);
        setLockdown(st?.lockdown === true);
      } catch {
        return;
      }
    };
    load();
    const id = window.setInterval(load, 30000);
    return () => window.clearInterval(id);
    // also right after a session starts or ends, so today's numbers aren't up to 30 s stale
  }, [focusState?.active]);

  const toggle = async () => {
    setToggling(true);
    setError(null);
    try {
      const r = await fetch('/api/focus/toggle', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'toggle' }),
      });
      if (!r.ok) throw new Error();
    } catch {
      setError("Couldn't reach the focus engine. Is Alfred running?");
    } finally {
      window.setTimeout(() => setToggling(false), 900);
    }
  };

  const takeBreak = () => fetch('/api/focus/break', { method: 'POST' }).catch(() => undefined);

  const toggleLockdown = async () => {
    try {
      const r = await fetch('/api/focus/lockdown', { method: 'POST' });
      const d = await r.json();
      if (typeof d.lockdown === 'boolean') setLockdown(d.lockdown);
      else setError(d.error || "Lockdown didn't change.");
    } catch {
      setError("Couldn't reach the focus engine. Is Alfred running?");
    }
  };

  const active = focusState?.active ?? false;
  const phase = focusState?.phase ?? 'idle';
  const remaining = focusState?.remaining ?? 0;
  const cycle = focusState?.cycle ?? 0;
  const distractions = focusState?.distractions ?? 0;
  const total = PHASE_SECONDS[phase] ?? 0;
  const isBreak = phase !== 'focus';
  const goal = focusState?.daily_goal || 240;
  const done = focusState?.daily_progress || 0;

  return (
    <div className="h-full max-w-[1300px] overflow-y-auto px-12 py-10">
      <PageHeader title="Focus" lede="Twenty-five minute blocks with short breaks between them. Every time you drift to something else, it's counted." />

      <div className="grid grid-cols-1 items-start gap-14 lg:grid-cols-[minmax(0,1fr)_340px]">
        <motion.div initial={reduce ? false : { opacity: 0, scale: 0.98 }} animate={{ opacity: 1, scale: 1 }} transition={{ duration: 0.6, ease: [0.16, 1, 0.3, 1] }}>
          {active ? (
            <Ring frac={total ? Math.min(1, Math.max(0, remaining / total)) : 0} isBreak={isBreak}>
              <div>
                <p className="text-[14px] text-ink-2">
                  {PHASE_LABEL[phase] ?? 'Focus'} {phase === 'focus' && <span className="tnum">{cycle + 1}</span>}
                </p>
                <p className="tnum mt-1 text-[76px] font-extralight leading-none tracking-[-0.06em] text-ink">{mmss(remaining)}</p>
                <div className="mt-5 flex justify-center gap-2" aria-label={`${cycle % 4} of 4 blocks before a long break`}>
                  {[0, 1, 2, 3].map((i) => (
                    <span key={i} className={`h-1.5 w-6 rounded-full ${i < cycle % 4 ? 'bg-accent' : 'bg-line-strong'}`} />
                  ))}
                </div>
              </div>
            </Ring>
          ) : (
            <Ring frac={Math.min(1, done / goal)} isBreak={false}>
              <div>
                <p className="text-[14px] text-ink-2">Today so far</p>
                <p className="tnum mt-1 text-[76px] font-extralight leading-none tracking-[-0.06em] text-ink">{done}</p>
                <p className="mt-2 text-[14px] text-ink-3">of {goal} minutes</p>
              </div>
            </Ring>
          )}

          <div className="mt-10 flex flex-wrap justify-center gap-2">
            {active ? (
              <>
                {phase === 'focus' && (
                  <button onClick={takeBreak} className="press inline-flex items-center gap-2 rounded-full border border-line-strong px-4 py-2.5 text-[14px] text-ink hover:bg-surface">
                    <Coffee size={16} /> Take a break
                  </button>
                )}
                <button
                  onClick={toggleLockdown}
                  className={`press inline-flex items-center gap-2 rounded-full border px-4 py-2.5 text-[14px] ${lockdown ? 'border-transparent bg-warn/15 text-warn' : 'border-line-strong text-ink hover:bg-surface'}`}
                >
                  {lockdown ? <LockOpen size={16} /> : <Lock size={16} />}
                  {lockdown ? 'Lift lockdown' : 'Lock distractions'}
                </button>
                <button onClick={toggle} disabled={toggling} className="press inline-flex items-center gap-2 rounded-full border border-line-strong px-4 py-2.5 text-[14px] text-ink-2 hover:text-danger disabled:opacity-60">
                  <Stop size={16} weight="fill" /> End session
                </button>
              </>
            ) : (
              <button onClick={toggle} disabled={toggling} className="press inline-flex items-center gap-2 rounded-full bg-accent px-6 py-3 text-[15px] font-medium text-accent-ink disabled:opacity-60">
                <Play size={16} weight="fill" /> {toggling ? 'Starting' : 'Start a focus block'}
              </button>
            )}
          </div>
          {error && (
            <p role="alert" className="mt-4 text-center text-[13px] text-danger">
              {error}
            </p>
          )}
        </motion.div>

        <div className="flex flex-col gap-8">
          {active && (
            <section className="grid grid-cols-3 gap-4">
              <div>
                <p className="text-[12px] text-ink-3">Elapsed</p>
                <p className="tnum mt-1 text-[22px] text-ink">{elapsed(focusState?.session_start ?? 0)}</p>
              </div>
              <div>
                <p className="text-[12px] text-ink-3">Drifted</p>
                <p className={`tnum mt-1 text-[22px] ${distractions === 0 ? 'text-ok' : distractions <= 3 ? 'text-warn' : 'text-danger'}`}>{distractions}</p>
              </div>
              <div>
                <p className="text-[12px] text-ink-3">Blocks</p>
                <p className="tnum mt-1 text-[22px] text-ink">{cycle}</p>
              </div>
            </section>
          )}

          {active && camAvailable && (
            <div className="overflow-hidden rounded-[16px] border border-line bg-sunken">
              <img src="/api/camera/feed" alt="Webcam, used to notice when you look away" className="aspect-video w-full object-cover" />
            </div>
          )}

          <section className={active ? 'border-t border-line pt-6' : ''}>
            <h2 className="text-[15px] font-medium text-ink">Today, hour by hour</h2>
            {heatmap.length ? (
              <>
                <div className="mt-4 grid grid-cols-[repeat(24,minmax(0,1fr))] gap-[3px]">
                  {heatmap.map((c) => (
                    <span
                      key={c.hour}
                      title={`${String(c.hour).padStart(2, '0')}:00, ${c.active ? `${c.distractions} distractions` : 'no session'}`}
                      className="h-8 rounded-[4px]"
                      style={{
                        background: !c.active
                          ? 'var(--surface-2)'
                          : c.distractions === 0
                            ? 'var(--accent)'
                            : c.distractions <= 3
                              ? 'color-mix(in oklab, var(--accent) 55%, var(--surface-2))'
                              : 'color-mix(in oklab, var(--danger) 60%, var(--surface-2))',
                      }}
                    />
                  ))}
                </div>
                <div className="tnum mt-2 flex justify-between font-mono text-[11px] text-ink-3">
                  <span>00</span>
                  <span>06</span>
                  <span>12</span>
                  <span>18</span>
                  <span>23</span>
                </div>
              </>
            ) : (
              <p className="mt-2 text-[14px] text-ink-3">Nothing logged today yet.</p>
            )}
          </section>

          <section className="border-t border-line pt-6">
            <h2 className="text-[15px] font-medium text-ink">All time</h2>
            {stats && stats.total_sessions > 0 ? (
              <dl className="mt-4 grid grid-cols-2 gap-x-6 gap-y-5">
                {[
                  ['Hours focused', String(stats.total_hours)],
                  ['Sessions', String(stats.total_sessions)],
                  ['Average score', `${stats.avg_focus_score}`],
                  ['Longest session', `${stats.longest_session_min} min`],
                  ['Blocks', String(stats.total_pomodoros)],
                  ['Distractions', String(stats.total_distractions)],
                ].map(([k, v]) => (
                  <div key={k}>
                    <dt className="text-[12px] text-ink-3">{k}</dt>
                    <dd className="tnum mt-1 text-[20px] text-ink">{v}</dd>
                  </div>
                ))}
              </dl>
            ) : (
              <p className="mt-2 text-[14px] text-ink-3">Your first session will show up here.</p>
            )}
            {focusState?.streak ? <p className="mt-5 text-[14px] text-ink-2">{focusState.streak}-day streak. Keep it going.</p> : null}
          </section>
        </div>
      </div>
    </div>
  );
}
