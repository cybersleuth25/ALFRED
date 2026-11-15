import { useEffect, useRef, useState, type ReactNode } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { AppWindow, ArrowSquareOut, CaretDown, CheckCircle, Heartbeat, Pause, Play, Record, SpeakerHigh, SpeakerSlash, XCircle } from '@phosphor-icons/react';
import { PERSONAS, accentFor, personaLabel, type Health, type MeetingStatus, type OrbState, type Persona } from '../lib/useAlfred';
import { NAV, type View } from './nav';

function Popover({ open, onClose, label, align, children }: { open: boolean; onClose: () => void; label: string; align: 'left' | 'right'; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const reduce = useReducedMotion();
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose();
    };
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    // Deferred so the click that opened it doesn't close it again
    const id = window.setTimeout(() => window.addEventListener('pointerdown', onDown), 0);
    window.addEventListener('keydown', onKey);
    return () => {
      window.clearTimeout(id);
      window.removeEventListener('pointerdown', onDown);
      window.removeEventListener('keydown', onKey);
    };
  }, [open, onClose]);
  return (
    <AnimatePresence>
      {open && (
        <motion.div
          ref={ref}
          role="dialog"
          aria-label={label}
          initial={reduce ? false : { opacity: 0, y: -6, scale: 0.98 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          exit={{ opacity: 0, y: -4, transition: { duration: 0.12 } }}
          transition={{ type: 'spring', stiffness: 380, damping: 30 }}
          className={`hud-panel absolute top-[calc(100%+10px)] z-40 w-72 p-2 shadow-[0_24px_60px_-20px_rgb(0_0_0/0.85)] ${align === 'left' ? 'left-0 origin-top-left' : 'right-0 origin-top-right'}`}
        >
          {children}
        </motion.div>
      )}
    </AnimatePresence>
  );
}

function IconButton({ label, onClick, active, children }: { label: string; onClick: () => void; active?: boolean; children: ReactNode }) {
  return (
    <button
      onClick={onClick}
      title={label}
      aria-label={label}
      aria-pressed={active}
      className={`press grid h-9 w-9 place-items-center rounded-full transition-colors ${active ? 'bg-surface-2 text-ink' : 'text-ink-3 hover:bg-surface hover:text-ink'}`}
    >
      {children}
    </button>
  );
}

function Clock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(id);
  }, []);
  return (
    <p className="tnum flex items-baseline gap-3 whitespace-nowrap">
      <span className="text-[26px] font-light leading-none tracking-[-0.04em] text-ink">
        {now.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}
        <span className="ml-0.5 text-[13px] tracking-normal text-ink-3">:{String(now.getSeconds()).padStart(2, '0')}</span>
      </span>
      <span className="hidden text-[13px] text-ink-2 md:inline">{now.toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long' })}</span>
    </p>
  );
}

function mmss(sec: number) {
  const s = Math.max(0, Math.floor(sec || 0));
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
}

interface TopBarProps {
  persona: Persona;
  orbState: OrbState;
  halted: boolean;
  paused: boolean;
  connected: boolean;
  health: Health | null;
  meeting: MeetingStatus;
  islandVisible: boolean;
  onSwitchPersona: (id: string) => void;
  onToggleHalt: () => void;
  onTogglePause: () => void;
  onToggleIsland: () => void;
  onDetachIsland: () => void;
  onOpenNotes: () => void;
}

/** The strip along the top: the time, who is on duty, and the few controls that are always needed. */
export function TopBar(p: TopBarProps) {
  const [menu, setMenu] = useState<'persona' | 'health' | null>(null);
  const failing = p.health?.checks.filter((c) => !c.ok) ?? [];

  return (
    <header className="relative z-30 flex h-16 shrink-0 items-center justify-between gap-6 px-8 lg:px-[104px]">
      <div className="flex min-w-0 items-center gap-6">
        <Clock />
        <div className="relative">
          <button
            onClick={() => setMenu(menu === 'persona' ? null : 'persona')}
            aria-expanded={menu === 'persona'}
            aria-label={`${personaLabel(p.persona)} is on duty. Switch persona`}
            className="press flex items-center gap-2 rounded-full border border-line-strong py-1.5 pl-3 pr-2.5 text-[13px] text-ink hover:bg-surface"
          >
            <span className="h-2 w-2 rounded-full bg-accent" aria-hidden />
            {personaLabel(p.persona)}
            <CaretDown size={12} className="text-ink-3" />
          </button>
          <Popover open={menu === 'persona'} onClose={() => setMenu(null)} label="Choose persona" align="left">
            <p className="px-3 pb-1 pt-2 text-[12px] text-ink-3">Who's on duty</p>
            {PERSONAS.map((x) => {
              const on = p.persona.name.toLowerCase() === x.id;
              return (
                <button
                  key={x.id}
                  onClick={() => {
                    p.onSwitchPersona(x.id);
                    setMenu(null);
                  }}
                  className={`press flex w-full items-center gap-3 rounded-[10px] px-3 py-2.5 text-left ${on ? 'bg-surface-2' : 'hover:bg-surface-2'}`}
                >
                  <span className="h-2.5 w-2.5 rounded-full" style={{ background: accentFor(x.id) }} />
                  <span className="flex-1 text-[14px] text-ink">{x.label}</span>
                  {on && <CheckCircle size={16} weight="fill" style={{ color: accentFor(x.id) }} />}
                </button>
              );
            })}
          </Popover>
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-1">
        {p.meeting.active && (
          <button onClick={p.onOpenNotes} className="press mr-2 flex items-center gap-2 rounded-full border border-line-strong px-3 py-1.5 text-[13px] text-ink hover:bg-surface">
            <Record size={13} weight="fill" className="rec-blink text-danger" />
            <span className="tnum font-mono text-[12.5px]">{mmss(p.meeting.elapsed_seconds)}</span>
          </button>
        )}
        <div className="relative">
          <IconButton label={failing.length ? `${failing.length} system checks failing` : 'System health'} onClick={() => setMenu(menu === 'health' ? null : 'health')} active={menu === 'health'}>
            <span className="relative">
              <Heartbeat size={19} />
              {(failing.length > 0 || !p.connected) && <span className="absolute -right-0.5 -top-0.5 h-2 w-2 rounded-full bg-warn" />}
            </span>
          </IconButton>
          <Popover open={menu === 'health'} onClose={() => setMenu(null)} label="System health" align="right">
            <p className="px-3 pb-2 pt-2 text-[12px] text-ink-3">
              {!p.connected ? 'Not connected to the backend' : failing.length ? `${failing.length} of ${p.health?.checks.length} checks need attention` : 'All checks passing'}
            </p>
            <div className="flex max-h-80 flex-col overflow-y-auto">
              {(p.health?.checks ?? []).map((c) => (
                <div key={c.id} className="flex gap-3 rounded-[10px] px-3 py-2">
                  {c.ok ? <CheckCircle size={16} weight="fill" className="mt-0.5 shrink-0 text-ok" /> : <XCircle size={16} weight="fill" className="mt-0.5 shrink-0 text-warn" />}
                  <div className="min-w-0">
                    <p className="text-[13px] text-ink">{c.label}</p>
                    {!c.ok && (c.fix || c.detail) && <p className="mt-0.5 text-[12px] leading-snug text-ink-3">{c.fix || c.detail}</p>}
                  </div>
                </div>
              ))}
              {!p.health && <p className="px-3 pb-2 text-[13px] text-ink-3">No health report yet.</p>}
            </div>
          </Popover>
        </div>
        <IconButton label={p.islandVisible ? 'Hide the notch' : 'Show the notch'} onClick={p.onToggleIsland} active={p.islandVisible}>
          <AppWindow size={19} />
        </IconButton>
        <IconButton label="Put the notch on the desktop" onClick={p.onDetachIsland}>
          <ArrowSquareOut size={19} />
        </IconButton>
        {(p.orbState === 'speaking' || p.paused) && !p.halted && (
          <IconButton label={p.paused ? 'Resume speaking' : 'Pause speaking'} onClick={p.onTogglePause} active={p.paused}>
            {p.paused ? <Play size={18} weight="fill" /> : <Pause size={18} weight="fill" />}
          </IconButton>
        )}
        <IconButton label={p.halted ? 'Unmute' : 'Mute and stop talking'} onClick={p.onToggleHalt} active={p.halted}>
          {p.halted ? <SpeakerSlash size={19} className="text-danger" /> : <SpeakerHigh size={19} />}
        </IconButton>
      </div>
    </header>
  );
}

/** Five places to go, floating at the left edge. Number keys 1 to 5 do the same. */
export function Dock({ view, onView, recording }: { view: View; onView: (v: View) => void; recording: boolean }) {
  const reduce = useReducedMotion();
  return (
    <nav aria-label="Main" className="hud-panel absolute left-5 top-1/2 z-30 hidden -translate-y-1/2 flex-col gap-1 p-1.5 lg:flex">
      {NAV.map(({ id, label, icon: NavIcon }, i) => {
        const on = view === id;
        return (
          <button
            key={id}
            onClick={() => onView(id)}
            aria-current={on ? 'page' : undefined}
            aria-label={label}
            title={`${label} (${i + 1})`}
            className={`press relative grid h-11 w-11 place-items-center rounded-[10px] ${on ? 'text-accent' : 'text-ink-3 hover:text-ink'}`}
          >
            {on && <motion.span layoutId="dock-active" className="absolute inset-0 rounded-[10px] bg-surface-2" transition={reduce ? { duration: 0 } : { type: 'spring', stiffness: 420, damping: 34 }} />}
            <span className="relative">
              <NavIcon size={20} weight={on ? 'fill' : 'regular'} />
              {id === 'notes' && recording && <span className="rec-blink absolute -right-1 -top-0.5 h-2 w-2 rounded-full bg-danger" aria-label="Recording" />}
            </span>
          </button>
        );
      })}
    </nav>
  );
}
