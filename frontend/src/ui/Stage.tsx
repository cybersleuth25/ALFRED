import { forwardRef, useState, type ReactNode } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { ArrowUpRight, Bug, ClockCounterClockwise, Monitor, MoonStars, Record, WifiSlash } from '@phosphor-icons/react';
import ButlerMascot from '../components/ButlerMascot';
import { moodFor } from '../mascot/butlerBot';
import { PERSONAS, personaLabel, type Alfred } from '../lib/useAlfred';
import Core from './Core';
import Composer from './Composer';
import ApprovalCard from './ApprovalCard';
import Sheet from './Sheet';

const STATE_LABEL = { idle: 'Standing by', listening: 'Listening', processing: 'Thinking', speaking: 'Speaking' } as const;
const SUGGESTIONS = ["What's on my calendar today?", 'Any news on Chikkamagaluru?', 'Play something to focus to', 'Remind me to stretch in an hour'];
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

/** A framed readout floating beside the core. The whole frame is a button when it leads somewhere. */
function Panel({
  title,
  side,
  index,
  onOpen,
  openLabel,
  children,
}: {
  title: string;
  side: 'left' | 'right';
  index: number;
  onOpen?: () => void;
  openLabel?: string;
  children: ReactNode;
}) {
  const reduce = useReducedMotion();
  return (
    <motion.section
      className="hud-panel group relative w-full"
      initial={reduce ? false : { opacity: 0, x: side === 'left' ? -28 : 28 }}
      animate={{ opacity: 1, x: 0 }}
      transition={{ duration: 0.7, delay: 0.25 + index * 0.09, ease: EASE }}
    >
      <header className="flex items-center justify-between px-5 pt-4">
        <h2 className="hud-label">{title}</h2>
        {onOpen && (
          <button
            onClick={onOpen}
            aria-label={openLabel}
            title={openLabel}
            className="press -mr-1.5 grid h-7 w-7 place-items-center rounded-full text-ink-3 hover:bg-surface-2 hover:text-accent"
          >
            <ArrowUpRight size={14} />
          </button>
        )}
      </header>
      <div className="px-5 pb-5 pt-3">{children}</div>
    </motion.section>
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

interface StageProps {
  alfred: Alfred;
  showButler: boolean;
  onOpen: (view: 'sentry' | 'focus' | 'notes') => void;
  onInspect: (mode: 'general' | 'debug') => void;
  onDebrief: () => void;
}

/** Home: he is the centre of the screen, and everything worth knowing floats around him. */
const Stage = forwardRef<HTMLInputElement, StageProps>(function Stage({ alfred: a, showButler, onOpen, onInspect, onDebrief }, composerRef) {
  const reduce = useReducedMotion();
  const [historyOpen, setHistoryOpen] = useState(false);
  const name = personaLabel(a.persona);
  const honorific = PERSONAS.find((p) => p.id === a.persona.name.toLowerCase())?.honorific ?? 'sir';
  const isAlfred = a.persona.name.toLowerCase() === 'alfred';
  const label = !a.connected ? 'Offline' : a.halted ? 'Muted' : a.paused ? 'Paused' : STATE_LABEL[a.orbState];
  const mood = moodFor({ approval: !!a.approval, halted: a.halted, orb: a.orbState, notes: a.meeting.active, focus: a.focus?.active && a.focus.phase === 'focus', music: !!a.nowPlaying });

  // The one line on screen: what he is saying now, else the last thing said, else a greeting
  const last = a.transcript[a.transcript.length - 1];
  const speaking = a.orbState === 'speaking' && a.caption.trim() !== '';
  const lastIsUser = !!last && ['user', 'you'].includes(last.author.toLowerCase());
  const line = speaking ? a.caption : last?.text ?? greeting(honorific);
  const who = speaking || !last ? name : lastIsUser ? 'You' : last.author.toLowerCase() === 'system' ? 'System' : name;

  const goal = a.focus?.daily_goal || 240;
  const done = a.focus?.daily_progress || 0;
  const focusFrac = a.focus?.active ? 0 : Math.min(1, done / goal);
  const rms = a.acoustic?.ambient_rms ?? 0;
  const level = Math.min(1, rms / ((a.acoustic?.min_rms_threshold || 1200) * 1.4));

  const actions = [
    { icon: Monitor, label: 'Look at my screen', run: () => onInspect('general') },
    { icon: Bug, label: 'Find the bug on screen', run: () => onInspect('debug') },
    { icon: MoonStars, label: 'Evening debrief', run: onDebrief },
  ];

  return (
    <div className="relative h-full w-full overflow-hidden">
      <div className="grid h-full grid-rows-[minmax(0,1fr)_auto] px-8 pb-7 pt-2 lg:px-[104px]">
        <div className="grid min-h-0 grid-cols-1 items-center gap-8 lg:grid-cols-[minmax(210px,290px)_minmax(0,1fr)_minmax(210px,290px)]">
          {/* Left wing */}
          <div className="hidden flex-col gap-6 lg:flex">
            <Panel title="Focus" side="left" index={0} onOpen={() => onOpen('focus')} openLabel="Open focus">
              {a.focus?.active ? (
                <p className="text-ink">
                  <span className="tnum text-[34px] font-light leading-none tracking-[-0.04em]">{mmss(a.focus.remaining)}</span>
                  <span className="ml-2 text-[13px] text-ink-2">left in {a.focus.phase === 'focus' ? 'this block' : 'your break'}</span>
                </p>
              ) : (
                <p className="text-ink">
                  <span className="tnum text-[34px] font-light leading-none tracking-[-0.04em]">{done}</span>
                  <span className="ml-2 text-[13px] text-ink-2">of {goal} min today</span>
                </p>
              )}
              {!a.focus?.active && (
                <div className="mt-4 h-px w-full bg-line-strong">
                  <div className="h-px bg-accent transition-[width] duration-700 ease-out-soft" style={{ width: `${focusFrac * 100}%` }} />
                </div>
              )}
              <p className="mt-3 text-[13px] text-ink-3">
                {a.focus?.active ? `${a.focus.distractions} distraction${a.focus.distractions === 1 ? '' : 's'} this session` : a.focus?.streak ? `${a.focus.streak}-day streak` : 'No streak yet'}
              </p>
            </Panel>

            <Panel title="Sentry" side="left" index={1} onOpen={() => onOpen('sentry')} openLabel="Open sentry">
              <p className={`text-[20px] font-light tracking-[-0.02em] ${a.sentry?.active ? 'text-ink' : 'text-ink-3'}`}>{a.sentry?.active ? 'Watching the room' : 'Camera off'}</p>
              {a.sentry?.active && (
                <p className="tnum mt-1.5 font-mono text-[12.5px] text-ink-2">
                  {a.sentry.persons} in view, threat {Math.round(a.sentry.threat_score)}
                </p>
              )}
              <div className="mt-4 flex items-center gap-3 border-t border-line pt-4">
                <div className="min-w-0 flex-1">
                  <p className="text-[13px] text-ink-2">Listening for sounds</p>
                  <div className="mt-1.5 flex h-[3px] gap-[2px]" aria-hidden>
                    {Array.from({ length: 18 }).map((_, i) => (
                      <span key={i} className="flex-1 rounded-full transition-colors duration-500" style={{ background: a.acoustic?.active && i / 18 < level ? 'var(--accent)' : 'var(--surface-3)' }} />
                    ))}
                  </div>
                </div>
                <Switch on={!!a.acoustic?.active} onClick={a.toggleAcoustic} label="Listening for sounds" />
              </div>
            </Panel>
          </div>

          {/* The core */}
          <div className="relative flex min-h-0 flex-col items-center justify-center">
            <motion.div
              className="core-halo relative aspect-square w-full max-w-[min(54vh,540px)]"
              initial={reduce ? false : { opacity: 0, scale: 0.86 }}
              animate={{ opacity: 1, scale: 1 }}
              transition={{ duration: 1.1, ease: EASE }}
            >
              <Core state={a.orbState} halted={a.halted} paused={a.paused} connected={a.connected} color={a.persona.color} />
              <div className="pointer-events-none absolute inset-0 grid place-items-center text-center">
                <div>
                  <p className="hud-label">{name}</p>
                  <AnimatePresence mode="wait" initial={false}>
                    <motion.p
                      key={label}
                      initial={reduce ? false : { opacity: 0, y: 6 }}
                      animate={{ opacity: 1, y: 0 }}
                      exit={{ opacity: 0, y: -6, transition: { duration: 0.12 } }}
                      transition={{ duration: 0.3, ease: EASE }}
                      className={`mt-2 text-[clamp(20px,2.6vh,28px)] font-light leading-[1.15] tracking-[-0.03em] ${a.halted || !a.connected ? 'text-ink-3' : 'text-ink'}`}
                    >
                      {label}
                    </motion.p>
                  </AnimatePresence>
                </div>
              </div>
              {isAlfred && showButler && (
                <div className="absolute -bottom-6 -right-8">
                  <ButlerMascot mood={mood} width={128} height={150} accent={a.persona.color} interactive />
                </div>
              )}
            </motion.div>
          </div>

          {/* Right wing */}
          <div className="hidden flex-col gap-6 lg:flex">
            <Panel title="Playing" side="right" index={0}>
              {a.nowPlaying ? (
                <div className="flex items-center gap-3">
                  <div className="eq flex h-4 shrink-0 items-end gap-[3px]" aria-hidden>
                    <span className="h-4" />
                    <span className="h-4" />
                    <span className="h-4" />
                    <span className="h-4" />
                  </div>
                  <div className="min-w-0">
                    <p className="truncate text-[17px] font-light tracking-[-0.02em] text-ink">{a.nowPlaying.song}</p>
                    <p className="truncate text-[13px] text-ink-2">{a.nowPlaying.artist}</p>
                  </div>
                </div>
              ) : (
                <p className="text-[14px] text-ink-3">Nothing playing on Spotify.</p>
              )}
            </Panel>

            <Panel title="Ask for" side="right" index={1}>
              <div className="-mx-2.5 flex flex-col">
                {actions.map(({ icon: Icon, label: text, run }) => (
                  <button key={text} onClick={run} className="press group/row flex items-center gap-3 rounded-[10px] px-2.5 py-2 text-left text-[14px] text-ink hover:bg-surface-2">
                    <Icon size={17} className="shrink-0 text-ink-2 transition-colors group-hover/row:text-accent" />
                    <span className="flex-1">{text}</span>
                  </button>
                ))}
                {a.meeting.active && (
                  <button onClick={() => onOpen('notes')} className="press mt-1 flex items-center gap-3 rounded-[10px] px-2.5 py-2 text-left text-[14px] text-ink hover:bg-surface-2">
                    <Record size={17} weight="fill" className="rec-blink shrink-0 text-danger" />
                    <span className="min-w-0 flex-1 truncate">{a.meeting.title || 'Recording'}</span>
                    <span className="tnum font-mono text-[12.5px] text-danger">{mmss(a.meeting.elapsed_seconds)}</span>
                  </button>
                )}
              </div>
            </Panel>
          </div>
        </div>

        {/* What is being said, and where you answer */}
        <div className="mx-auto flex w-full max-w-[820px] flex-col items-center gap-5">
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

          <div className="min-h-[76px] w-full text-center" aria-live="polite">
            <p className="text-[12px] text-ink-3">{who}</p>
            <AnimatePresence mode="wait" initial={false}>
              <motion.p
                key={line}
                initial={reduce ? false : { opacity: 0, y: 8, filter: 'blur(6px)' }}
                animate={{ opacity: 1, y: 0, filter: 'blur(0px)' }}
                exit={{ opacity: 0, transition: { duration: 0.1 } }}
                transition={{ duration: 0.45, ease: EASE }}
                className={`voice mx-auto mt-1.5 line-clamp-3 max-w-[52ch] text-[clamp(19px,2.3vh,27px)] leading-[1.28] ${who === 'You' ? 'text-ink-2' : 'text-ink'}`}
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

          <div className="flex w-full items-end gap-2">
            <div className="min-w-0 flex-1">
              <Composer ref={composerRef} onSend={a.sendCommand} personaLabel={name} suggestions={a.transcript.length === 0 ? SUGGESTIONS : []} />
            </div>
            <button
              onClick={() => setHistoryOpen(true)}
              disabled={a.transcript.length === 0}
              aria-label="Show the conversation so far"
              title="Conversation so far"
              className="press mb-[5px] grid h-[42px] w-[42px] shrink-0 place-items-center rounded-full border border-line-strong bg-surface text-ink-2 hover:text-ink disabled:opacity-40"
            >
              <ClockCounterClockwise size={18} />
            </button>
          </div>
        </div>
      </div>

      <History open={historyOpen} onClose={() => setHistoryOpen(false)} alfred={a} name={name} />
    </div>
  );
});

function History({ open, onClose, alfred: a, name }: { open: boolean; onClose: () => void; alfred: Alfred; name: string }) {
  return (
    <Sheet open={open} onClose={onClose} title="Conversation" subtitle={`${a.transcript.length} line${a.transcript.length === 1 ? '' : 's'} this session`}>
      <ol className="flex flex-col gap-5 select-text">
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

export default Stage;
