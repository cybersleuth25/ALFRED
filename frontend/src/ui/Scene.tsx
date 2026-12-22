import type { ReactNode } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { ArrowUpRight } from '@phosphor-icons/react';
import { PERSONAS, personaLabel, type Alfred } from '../lib/useAlfred';
import type { Room } from './room';
import Sheet from './Sheet';

const STATE_LABEL = { idle: 'Standing by', listening: 'Listening', processing: 'Thinking', speaking: 'Speaking' } as const;
const EASE = [0.16, 1, 0.3, 1] as const;

function mmss(sec: number) {
  const s = Math.max(0, Math.floor(sec || 0));
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
}

function hhmm(at: number) {
  return new Date(at).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
}

function greeting(honorific: string) {
  const h = new Date().getHours();
  const part = h < 5 ? 'evening' : h < 12 ? 'morning' : h < 17 ? 'afternoon' : 'evening';
  return `Good ${part}, ${honorific}.`;
}

type Side = 'left' | 'right';
type Level = 'upper' | 'lower';

const TEXT_W = 210;

/** Where a readout's text sits, and the bent line from it to the rim of the orb. */
function place(room: Room, side: Side, level: Level) {
  const { cx, cy, r, w } = room;
  const dir = side === 'left' ? -1 : 1;
  const up = level === 'upper' ? -1 : 1;
  const edge = Math.max(w < 1200 ? 36 : 56, cx - 660); // on a wide screen they stay with him, not at the walls
  const textX = side === 'left' ? edge : w - edge - TEXT_W;
  const y = cy + up * r * 0.74;
  const rimX = cx + dir * r * 1.1 * Math.cos(Math.asin(0.48));
  const rimY = cy + up * r * 1.1 * 0.48;
  const startX = side === 'left' ? textX + TEXT_W + 14 : textX - 22;
  const elbowX = rimX + dir * Math.abs(y - rimY);
  return { textX, y, startX, elbowX, rimX, rimY, fits: dir * (startX - elbowX) > 24 };
}

interface ReadoutProps {
  room: Room;
  side: Side;
  level: Level;
  index: number;
  label: string;
  /** This system is running right now: its line lights up */
  live: boolean;
  /** Home is in front */
  shown: boolean;
  onOpen?: () => void;
  children: ReactNode;
}

/** Something worth knowing, tied to him by a line. The text is a button when it leads somewhere. */
function Readout({ room, side, level, index, label, live, shown, onOpen, children }: ReadoutProps) {
  const reduce = useReducedMotion();
  const p = place(room, side, level);
  if (!p.fits) return null;
  const id = `callout-${side}-${level}`;
  const away = side === 'left' ? -20 : 20;
  const delay = shown ? 0.12 + index * 0.06 : 0;
  const body = (
    <>
      <p className="flex items-center gap-1.5 text-[12px] text-ink-3">
        {label}
        {onOpen && <ArrowUpRight size={12} className="-translate-x-1 opacity-0 transition duration-200 group-hover/read:translate-x-0 group-hover/read:opacity-100" />}
      </p>
      {children}
    </>
  );
  return (
    <>
      <svg className="callout pointer-events-none absolute inset-0 h-full w-full" aria-hidden>
        <defs>
          <linearGradient id={id} gradientUnits="userSpaceOnUse" x1={p.startX} y1={0} x2={p.rimX} y2={0}>
            <stop offset="0" stopColor="var(--accent)" stopOpacity="0.12" />
            <stop offset="1" stopColor="var(--accent)" stopOpacity="1" />
          </linearGradient>
        </defs>
        <motion.path
          d={`M${p.startX} ${p.y}H${p.elbowX}L${p.rimX} ${p.rimY}`}
          stroke={`url(#${id})`}
          strokeOpacity={live ? 0.95 : 0.34}
          initial={reduce ? false : { pathLength: 0 }}
          animate={{ pathLength: shown || reduce ? 1 : 0 }}
          transition={{ duration: shown ? 0.8 : 0.22, delay: shown ? delay + 0.12 : 0, ease: EASE }}
        />
        <motion.circle
          cx={p.rimX}
          cy={p.rimY}
          r={live ? 3 : 2.2}
          fillOpacity={live ? 1 : 0.5}
          initial={reduce ? false : { scale: 0 }}
          animate={{ scale: shown || reduce ? 1 : 0 }}
          transition={{ duration: shown ? 0.4 : 0.12, delay: shown ? delay + 0.62 : 0, ease: EASE }}
        />
      </svg>
      <motion.div
        className="absolute will-change-[transform,opacity]"
        style={{ left: p.textX, top: p.y, width: TEXT_W, y: '-50%' }}
        initial={reduce ? false : { opacity: 0, x: away }}
        animate={{ opacity: shown ? 1 : 0, x: shown || reduce ? 0 : away }}
        transition={shown ? { duration: 0.6, delay, ease: EASE } : { duration: 0.16 }}
      >
        {onOpen ? (
          <button onClick={onOpen} aria-label={`Open ${label.toLowerCase()}`} className="press group/read -m-3 w-[calc(100%+24px)] rounded-2xl p-3 text-left hover:bg-surface/60">
            {body}
          </button>
        ) : (
          body
        )}
      </motion.div>
    </>
  );
}

/** A line of speech. While he is saying it the words land one by one. */
function Spoken({ text, live }: { text: string; live: boolean }) {
  if (!live) return text;
  return (
    <>
      <span className="sr-only">{text}</span>
      <span aria-hidden>
        {text.split(/\s+/).map((w, i) => (
          <span key={i}>
            <span className="word" style={{ animationDelay: `${Math.min(i, 32) * 48}ms` }}>
              {w}
            </span>{' '}
          </span>
        ))}
      </span>
    </>
  );
}

function Switch({ on, onClick, label }: { on: boolean; onClick: () => void; label: string }) {
  return (
    <button
      role="switch"
      aria-checked={on}
      aria-label={label}
      onClick={onClick}
      className={`press relative h-[20px] w-[36px] shrink-0 rounded-full border transition-colors ${on ? 'border-transparent bg-accent' : 'border-line-strong bg-surface-2'}`}
    >
      <span className={`absolute left-0 top-[2px] h-[14px] w-[14px] rounded-full transition-transform duration-300 ease-out-soft ${on ? 'translate-x-[19px] bg-accent-ink' : 'translate-x-[3px] bg-ink-3'}`} />
    </button>
  );
}

const BIG = 'tnum text-[32px] font-light leading-none tracking-[-0.04em] text-ink';

interface SceneProps {
  alfred: Alfred;
  room: Room;
  /** Home is in front. A page covers it otherwise, and the orb has gone to its corner. */
  active: boolean;
  /** The approval card is standing where the words go */
  asking: boolean;
  onOpen: (view: 'sentry' | 'focus' | 'notes') => void;
}

/** Home: he is the centre of the room, and what's worth knowing hangs off him. The orb itself is drawn by App. */
export default function Scene({ alfred: a, room, active, asking, onOpen }: SceneProps) {
  const reduce = useReducedMotion();
  const name = personaLabel(a.persona);
  const honorific = PERSONAS.find((p) => p.id === a.persona.name.toLowerCase())?.honorific ?? 'sir';
  const quiet = !a.connected || a.halted;
  const label = a.unreachable ? 'Offline' : !a.connected ? 'Waking up' : a.halted ? 'Muted' : a.paused ? 'Paused' : STATE_LABEL[a.orbState];

  // The one line on screen: what he is saying now, else the last thing said, else a greeting
  const last = a.transcript[a.transcript.length - 1];
  const speaking = a.orbState === 'speaking' && a.caption.trim() !== '';
  const lastIsUser = !!last && ['user', 'you'].includes(last.author.toLowerCase());
  const line = a.unreachable ? `I can't find ${name}.` : speaking ? a.caption : last?.text ?? greeting(honorific);
  const who = a.unreachable || speaking || !last ? null : lastIsUser ? 'You' : last.author.toLowerCase() === 'system' ? 'System' : null;

  const goal = a.focus?.daily_goal || 240;
  const done = a.focus?.daily_progress || 0;
  const focusFrac = Math.min(1, done / goal);
  const rms = a.acoustic?.ambient_rms ?? 0;
  const level = Math.min(1, rms / ((a.acoustic?.min_rms_threshold || 1200) * 1.4));
  const slot = { room, shown: active };

  return (
    <div className="absolute inset-0" inert={!active}>
      <Readout {...slot} side="left" level="upper" index={0} label="Focus today" live={!!a.focus?.active} onOpen={() => onOpen('focus')}>
        {a.focus?.active ? (
          <p className="mt-2 text-ink">
            <span className={BIG}>{mmss(a.focus.remaining)}</span>
            <span className="ml-2 text-[13px] text-ink-2">left in {a.focus.phase === 'focus' ? 'this block' : 'your break'}</span>
          </p>
        ) : (
          <>
            <p className="mt-2 text-ink">
              <span className={BIG}>{done}</span>
              <span className="ml-2 text-[13px] text-ink-2">of {goal} min</span>
            </p>
            <div className="mt-3 h-[2px] w-full overflow-hidden rounded-full bg-line-strong">
              <div className="h-full origin-left rounded-full bg-accent transition-transform duration-700 ease-out-soft" style={{ transform: `scaleX(${focusFrac})` }} />
            </div>
          </>
        )}
        <p className="mt-2.5 text-[13px] text-ink-3">
          {a.focus?.active ? `${a.focus.distractions} distraction${a.focus.distractions === 1 ? '' : 's'} so far` : a.focus?.streak ? `${a.focus.streak}-day streak` : 'No streak yet'}
        </p>
      </Readout>

      <Readout {...slot} side="left" level="lower" index={1} label="Sentry" live={!!a.sentry?.active} onOpen={() => onOpen('sentry')}>
        <p className={`mt-1.5 text-[22px] font-light leading-tight tracking-[-0.03em] ${a.sentry?.active ? 'text-ink' : 'text-ink-2'}`}>{a.sentry?.active ? 'Watching the room' : 'Camera off'}</p>
        <p className="tnum mt-1.5 text-[13px] text-ink-3">{a.sentry?.active ? `${a.sentry.persons} in view, threat ${Math.round(a.sentry.threat_score)}` : 'Not watching right now'}</p>
      </Readout>

      <Readout {...slot} side="right" level="upper" index={0} label="Playing" live={!!a.nowPlaying}>
        {a.nowPlaying ? (
          <div className="mt-2 flex items-center gap-3">
            <div className="eq flex h-4 shrink-0 items-end gap-[3px]" aria-hidden>
              <span className="h-4" />
              <span className="h-4" />
              <span className="h-4" />
              <span className="h-4" />
            </div>
            <div className="min-w-0">
              <p className="truncate text-[19px] font-light tracking-[-0.02em] text-ink">{a.nowPlaying.song}</p>
              <p className="truncate text-[13px] text-ink-2">{a.nowPlaying.artist}</p>
            </div>
          </div>
        ) : (
          <>
            <p className="mt-1.5 text-[22px] font-light leading-tight tracking-[-0.03em] text-ink-2">Silence</p>
            <p className="mt-1.5 text-[13px] text-ink-3">Nothing on Spotify</p>
          </>
        )}
      </Readout>

      {a.meeting.active ? (
        <Readout {...slot} side="right" level="lower" index={1} label="Recording" live onOpen={() => onOpen('notes')}>
          <p className="mt-2 text-danger">
            <span className="tnum text-[32px] font-light leading-none tracking-[-0.04em]">{mmss(a.meeting.elapsed_seconds)}</span>
          </p>
          <p className="mt-2 truncate text-[13px] text-ink-2">{a.meeting.title || 'Untitled meeting'}</p>
        </Readout>
      ) : (
        <Readout {...slot} side="right" level="lower" index={1} label="Ears" live={!!a.acoustic?.active}>
          <div className="mt-1.5 flex items-center justify-between gap-3">
            <p className={`text-[22px] font-light leading-tight tracking-[-0.03em] ${a.acoustic?.active ? 'text-ink' : 'text-ink-2'}`}>{a.acoustic?.active ? 'Listening' : 'Off'}</p>
            <Switch on={!!a.acoustic?.active} onClick={a.toggleAcoustic} label="Listen for unusual sounds" />
          </div>
          <div className="mt-3 flex h-[3px] gap-[2px]" aria-hidden>
            {Array.from({ length: 22 }).map((_, i) => (
              <span key={i} className="flex-1 rounded-full transition-colors duration-500" style={{ background: a.acoustic?.active && i / 22 < level ? 'var(--accent)' : 'var(--surface-3)' }} />
            ))}
          </div>
          <p className="mt-2.5 text-[13px] text-ink-3">For unusual sounds in the room</p>
        </Readout>
      )}

      {/* What he is doing, and what is being said. Fixed height: a long answer never pushes the orb around. */}
      <motion.div
        className="absolute inset-x-0 mx-auto flex will-change-[transform,opacity] max-w-[860px] flex-col items-center px-8 text-center"
        style={{ top: room.captionTop - 30, height: 142 }}
        initial={false}
        animate={{ opacity: active && !asking ? 1 : 0, y: active || reduce ? 0 : 14 }}
        transition={active ? { duration: 0.5, delay: 0.1, ease: EASE } : { duration: 0.16 }}
      >
        <div className="h-[30px]">
          <AnimatePresence mode="wait" initial={false}>
            <motion.p
              key={label}
              initial={reduce ? false : { opacity: 0, y: 5 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: reduce ? 0 : -4, transition: { duration: 0.1 } }}
              transition={{ duration: 0.3, ease: EASE }}
              className={`text-[13px] ${a.unreachable ? 'text-warn' : quiet ? 'text-ink-3' : 'text-accent'}`}
            >
              {label}
            </motion.p>
          </AnimatePresence>
        </div>
        <div className="w-full" aria-live="polite">
          <AnimatePresence mode="wait" initial={false}>
            <motion.div
              key={line}
              initial={reduce ? false : { opacity: speaking ? 1 : 0, y: speaking ? 0 : 8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, transition: { duration: 0.12 } }}
              transition={{ duration: 0.45, ease: EASE }}
            >
              <p className={`voice mx-auto line-clamp-3 max-w-[48ch] text-[clamp(21px,2.9vh,32px)] leading-[1.24] ${who ? 'text-ink-2' : 'text-ink'}`}>
                {who && <span className="mr-2.5 font-sans text-[13px] font-normal tracking-normal text-ink-3">{who}</span>}
                <Spoken text={line} live={speaking} />
              </p>
              {a.unreachable && <p className="mt-2 text-[14px] text-ink-3">Start the backend and this reconnects by itself.</p>}
            </motion.div>
          </AnimatePresence>
        </div>
      </motion.div>
    </div>
  );
}

// The newest line is the one you came for
const toNewest = (el: HTMLLIElement | null) => el?.scrollIntoView({ block: 'end' });

export function History({ open, onClose, alfred: a }: { open: boolean; onClose: () => void; alfred: Alfred }) {
  const name = personaLabel(a.persona);
  return (
    <Sheet open={open} onClose={onClose} title="Conversation" subtitle={`${a.transcript.length} line${a.transcript.length === 1 ? '' : 's'} this session`}>
      <ol className="flex select-text flex-col gap-5">
        {a.transcript.map((entry, i) => {
          const who = entry.author.toLowerCase();
          const user = who === 'user' || who === 'you';
          return (
            <li key={entry.id} ref={i === a.transcript.length - 1 ? toNewest : undefined} className="grid grid-cols-[48px_1fr] gap-x-3">
              <span className="tnum pt-[3px] font-mono text-[11px] text-ink-3">{hhmm(entry.at)}</span>
              <div>
                <p className="text-[12px] text-ink-3">{user ? 'You' : who === 'system' ? 'System' : name}</p>
                <p className={`mt-0.5 leading-relaxed ${user ? 'text-[14.5px] text-ink-2' : who === 'system' ? 'text-[13px] text-ink-3' : 'voice text-[17px] text-ink'}`}>{entry.text}</p>
              </div>
            </li>
          );
        })}
      </ol>
    </Sheet>
  );
}
