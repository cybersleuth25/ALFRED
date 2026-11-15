import type { ReactNode } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { ArrowUpRight, WifiSlash } from '@phosphor-icons/react';
import { PERSONAS, personaLabel, type Alfred } from '../lib/useAlfred';
import Orb from './Orb';
import ApprovalCard from './ApprovalCard';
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

/** A frameless readout tied to the orb by a hairline. The text is a button when it leads somewhere. */
function Readout({
  side,
  index,
  label,
  onOpen,
  children,
}: {
  side: 'left' | 'right';
  index: number;
  label: string;
  onOpen?: () => void;
  children: ReactNode;
}) {
  const reduce = useReducedMotion();
  const body = (
    <>
      <p className="flex items-center gap-1.5 text-[12px] text-ink-3">
        {label}
        {onOpen && <ArrowUpRight size={12} className="opacity-0 transition-opacity group-hover/read:opacity-100" />}
      </p>
      {children}
    </>
  );
  return (
    <motion.div
      className={`flex items-center gap-5 ${side === 'right' ? 'flex-row-reverse' : ''}`}
      initial={reduce ? false : { opacity: 0, x: side === 'left' ? -24 : 24 }}
      animate={{ opacity: 1, x: 0 }}
      transition={{ duration: 0.9, delay: 0.35 + index * 0.1, ease: EASE }}
    >
      {onOpen ? (
        <button onClick={onOpen} aria-label={`Open ${label.toLowerCase()}`} className="press group/read w-[210px] shrink-0 rounded-xl text-left">
          {body}
        </button>
      ) : (
        <div className="w-[210px] shrink-0">{body}</div>
      )}
      <motion.span
        aria-hidden
        className={`leader ${side === 'left' ? 'to-right origin-left' : 'to-left origin-right'}`}
        initial={reduce ? false : { scaleX: 0, opacity: 0 }}
        animate={{ scaleX: 1, opacity: 1 }}
        transition={{ duration: 0.9, delay: 0.6 + index * 0.1, ease: EASE }}
      />
    </motion.div>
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
  /** Home is in front. When a page covers it the orb hands over to the small one in the corner. */
  active: boolean;
  onOpen: (view: 'sentry' | 'focus' | 'notes') => void;
}

/** Home: he is the centre of the room, and what's worth knowing hangs off him. */
export default function Scene({ alfred: a, active, onOpen }: SceneProps) {
  const reduce = useReducedMotion();
  const name = personaLabel(a.persona);
  const honorific = PERSONAS.find((p) => p.id === a.persona.name.toLowerCase())?.honorific ?? 'sir';
  const label = !a.connected ? 'Offline' : a.halted ? 'Muted' : a.paused ? 'Paused' : STATE_LABEL[a.orbState];

  // The one line on screen: what he is saying now, else the last thing said, else a greeting
  const last = a.transcript[a.transcript.length - 1];
  const speaking = a.orbState === 'speaking' && a.caption.trim() !== '';
  const lastIsUser = !!last && ['user', 'you'].includes(last.author.toLowerCase());
  const line = speaking ? a.caption : last?.text ?? greeting(honorific);
  const who = speaking || !last ? name : lastIsUser ? 'You' : last.author.toLowerCase() === 'system' ? 'System' : name;

  const goal = a.focus?.daily_goal || 240;
  const done = a.focus?.daily_progress || 0;
  const focusFrac = Math.min(1, done / goal);
  const rms = a.acoustic?.ambient_rms ?? 0;
  const level = Math.min(1, rms / ((a.acoustic?.min_rms_threshold || 1200) * 1.4));
  const failing = a.health?.checks.filter((c) => !c.ok) ?? [];

  return (
    <div className="grid h-full grid-rows-[minmax(0,1fr)_auto] px-8 pb-[150px] pt-1 lg:px-14">
      <div className="grid min-h-0 grid-cols-1 items-center lg:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)]">
        <div className="hidden flex-col gap-[9vh] lg:-mr-14 lg:flex">
          <Readout side="left" index={0} label="Focus today" onOpen={() => onOpen('focus')}>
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
                <div className="mt-3 h-px w-full bg-line-strong">
                  <div className="h-px bg-accent transition-[width] duration-700 ease-out-soft" style={{ width: `${focusFrac * 100}%` }} />
                </div>
              </>
            )}
            <p className="mt-2.5 text-[13px] text-ink-3">
              {a.focus?.active ? `${a.focus.distractions} distraction${a.focus.distractions === 1 ? '' : 's'} so far` : a.focus?.streak ? `${a.focus.streak}-day streak` : 'No streak yet'}
            </p>
          </Readout>

          <Readout side="left" index={1} label="Sentry" onOpen={() => onOpen('sentry')}>
            <p className={`mt-2 text-[22px] font-light leading-tight tracking-[-0.03em] ${a.sentry?.active ? 'text-ink' : 'text-ink-2'}`}>{a.sentry?.active ? 'Watching the room' : 'Camera off'}</p>
            <p className="tnum mt-1.5 text-[13px] text-ink-3">{a.sentry?.active ? `${a.sentry.persons} in view, threat ${Math.round(a.sentry.threat_score)}` : 'Not watching right now'}</p>
          </Readout>
        </div>

        {/* The orb. Its box is bigger than the sphere: the glow and the orbit lines need the room. */}
        <div className="relative mx-auto aspect-square h-[min(64vh,680px)] max-w-full">
          {active && (
            <motion.div layoutId="orb" className="absolute inset-0" transition={reduce ? { duration: 0 } : { type: 'spring', stiffness: 170, damping: 24 }}>
              <Orb state={a.orbState} halted={a.halted} paused={a.paused} connected={a.connected} color={a.persona.color} interactive />
            </motion.div>
          )}
          <div className="pointer-events-none absolute inset-x-0 bottom-[7%] text-center">
            <AnimatePresence mode="wait" initial={false}>
              <motion.p
                key={label}
                initial={reduce ? false : { opacity: 0, y: 6, filter: 'blur(4px)' }}
                animate={{ opacity: 1, y: 0, filter: 'blur(0px)' }}
                exit={{ opacity: 0, y: -4, transition: { duration: 0.12 } }}
                transition={{ duration: 0.35, ease: EASE }}
                className={`text-[13px] tracking-[0.01em] ${a.halted || !a.connected ? 'text-ink-3' : 'text-accent'}`}
              >
                {label}
              </motion.p>
            </AnimatePresence>
          </div>
        </div>

        <div className="hidden flex-col gap-[9vh] lg:-ml-14 lg:flex">
          <Readout side="right" index={0} label="Playing">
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
                <p className="mt-2 text-[22px] font-light leading-tight tracking-[-0.03em] text-ink-2">Silence</p>
                <p className="mt-1.5 text-[13px] text-ink-3">Nothing on Spotify</p>
              </>
            )}
          </Readout>

          {a.meeting.active ? (
            <Readout side="right" index={1} label="Recording" onOpen={() => onOpen('notes')}>
              <p className="mt-2 text-danger">
                <span className="tnum text-[32px] font-light leading-none tracking-[-0.04em]">{mmss(a.meeting.elapsed_seconds)}</span>
              </p>
              <p className="mt-2 truncate text-[13px] text-ink-2">{a.meeting.title || 'Untitled meeting'}</p>
            </Readout>
          ) : (
            <Readout side="right" index={1} label="Ears">
              <div className="mt-2 flex items-center justify-between gap-3">
                <p className={`text-[22px] font-light leading-tight tracking-[-0.03em] ${a.acoustic?.active ? 'text-ink' : 'text-ink-2'}`}>{a.acoustic?.active ? 'Listening' : 'Off'}</p>
                <Switch on={!!a.acoustic?.active} onClick={a.toggleAcoustic} label="Listen for unusual sounds" />
              </div>
              <div className="mt-3 flex h-[3px] gap-[2px]" aria-hidden>
                {Array.from({ length: 22 }).map((_, i) => (
                  <span key={i} className="flex-1 rounded-full transition-colors duration-500" style={{ background: a.acoustic?.active && i / 22 < level ? 'var(--accent)' : 'var(--surface-3)' }} />
                ))}
              </div>
              <p className="mt-2.5 text-[13px] text-ink-3">{failing.length ? `${failing.length} system check${failing.length === 1 ? '' : 's'} need attention` : 'For unusual sounds in the room'}</p>
            </Readout>
          )}
        </div>
      </div>

      {/* What is being said */}
      <div className="mx-auto flex w-full max-w-[860px] flex-col items-center gap-4">
        <AnimatePresence>
          {!a.connected && (
            <motion.p
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0 }}
              role="status"
              className="flex items-center gap-2.5 rounded-full border border-line-strong bg-surface px-4 py-1.5 text-[13px] text-ink-2"
            >
              <WifiSlash size={15} className="text-warn" />
              Can't reach {name}. Start the backend and this reconnects by itself.
            </motion.p>
          )}
        </AnimatePresence>

        <div className="min-h-[84px] w-full text-center" aria-live="polite">
          <p className="text-[12px] text-ink-3">{who}</p>
          <AnimatePresence mode="wait" initial={false}>
            <motion.p
              key={line}
              initial={reduce ? false : { opacity: 0, y: 10, filter: 'blur(8px)' }}
              animate={{ opacity: 1, y: 0, filter: 'blur(0px)' }}
              exit={{ opacity: 0, transition: { duration: 0.1 } }}
              transition={{ duration: 0.5, ease: EASE }}
              className={`voice mx-auto mt-1.5 line-clamp-3 max-w-[48ch] text-[clamp(21px,2.7vh,31px)] leading-[1.25] ${who === 'You' ? 'text-ink-2' : 'text-ink'}`}
            >
              {line}
            </motion.p>
          </AnimatePresence>
        </div>

        <AnimatePresence>
          {a.approval && (
            <div className="w-full">
              <ApprovalCard
                key={a.approval.id ?? `${a.approval.tool}:${a.approval.summary}`}
                approval={a.approval}
                personaLabel={name}
                onDecide={a.decideApproval}
                onExpire={a.dismissApproval}
              />
            </div>
          )}
        </AnimatePresence>
      </div>
    </div>
  );
}

export function History({ open, onClose, alfred: a }: { open: boolean; onClose: () => void; alfred: Alfred }) {
  const name = personaLabel(a.persona);
  return (
    <Sheet open={open} onClose={onClose} title="Conversation" subtitle={`${a.transcript.length} line${a.transcript.length === 1 ? '' : 's'} this session`}>
      <ol className="flex select-text flex-col gap-5">
        {a.transcript.map((entry) => {
          const who = entry.author.toLowerCase();
          const user = who === 'user' || who === 'you';
          return (
            <li key={entry.id} className="grid grid-cols-[48px_1fr] gap-x-3">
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
