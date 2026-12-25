import { forwardRef, memo, useState, type ReactNode } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { ArrowUp, Bug, CircleNotch, ClockCounterClockwise, Monitor, MoonStars } from '@phosphor-icons/react';
import { NAV, type View } from './nav';

const EASE = [0.16, 1, 0.3, 1] as const;

function BarButton({ label, onClick, disabled, children }: { label: string; onClick: () => void; disabled?: boolean; children: ReactNode }) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      className="press relative grid h-10 w-10 shrink-0 place-items-center rounded-[13px] text-ink-3 hover:bg-surface-2 hover:text-ink disabled:pointer-events-none disabled:opacity-35"
    >
      {children}
      <span className="tip" aria-hidden>
        {label}
      </span>
    </button>
  );
}

interface CommandBarProps {
  view: View;
  onView: (v: View) => void;
  recording: boolean;
  /** Claude Code is busy with a coding job */
  working: boolean;
  personaLabel: string;
  onSend: (text: string) => Promise<void>;
  suggestions: string[];
  onInspect: (mode: 'general' | 'debug') => void;
  onDebrief: () => void;
  onHistory: () => void;
  historyDisabled: boolean;
  onPalette: () => void;
}

/** The one bar: where you go, what you say, and the few things you ask for most. It never moves. */
const CommandBar = forwardRef<HTMLInputElement, CommandBarProps>(function CommandBar(p, ref) {
  const reduce = useReducedMotion();
  const [value, setValue] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (text: string) => {
    const cmd = text.trim();
    if (!cmd || sending) return;
    setSending(true);
    setError(null);
    // The request stays open until the reply has been spoken; holding the text that long looks stuck
    setValue('');
    try {
      await p.onSend(cmd);
    } catch {
      setValue((v) => v || cmd);
      setError(`${p.personaLabel} didn't get that. Check the backend is running, then try again.`);
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="pointer-events-none absolute inset-x-0 bottom-6 z-40 flex flex-col items-center gap-3 px-6">
      <AnimatePresence>
        {p.suggestions.length > 0 && (
          <motion.div
            className="pointer-events-auto flex max-w-[860px] flex-wrap justify-center gap-2"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0, y: 6, transition: { duration: 0.15 } }}
          >
            {p.suggestions.map((s, i) => (
              <motion.button
                key={s}
                type="button"
                onClick={() => submit(s)}
                initial={reduce ? false : { opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: 0.9 + i * 0.05, duration: 0.5, ease: EASE }}
                className="press rounded-full border border-line bg-bg/40 px-3.5 py-1.5 text-[13px] text-ink-2 hover:border-line-strong hover:bg-surface hover:text-ink"
              >
                {s}
              </motion.button>
            ))}
          </motion.div>
        )}
      </AnimatePresence>
      {error && (
        <p role="alert" className="pointer-events-auto rounded-full border border-line-strong bg-surface px-4 py-1.5 text-[13px] text-danger">
          {error}
        </p>
      )}

      <motion.div
        className="glass command-bar pointer-events-auto flex h-[60px] w-full max-w-[980px] items-center gap-1 px-2.5"
        initial={reduce ? false : { opacity: 0, y: 28 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ type: 'spring', stiffness: 220, damping: 26, delay: 0.15 }}
      >
        <nav aria-label="Main" className="flex items-center gap-0.5">
          {NAV.map(({ id, label, icon: NavIcon }, i) => {
            const on = p.view === id;
            return (
              <button
                key={id}
                onClick={() => p.onView(id)}
                aria-current={on ? 'page' : undefined}
                aria-label={label}
                className={`press relative grid h-10 w-10 place-items-center rounded-[13px] ${on ? 'text-accent' : 'text-ink-3 hover:text-ink'}`}
              >
                {on && (
                  <motion.span
                    layoutId="bar-active"
                    className="absolute inset-0 rounded-[13px] bg-surface-3"
                    transition={reduce ? { duration: 0 } : { type: 'spring', stiffness: 460, damping: 36 }}
                  />
                )}
                <span className="relative">
                  <NavIcon size={20} weight={on ? 'fill' : 'regular'} />
                  {id === 'notes' && p.recording && <span className="rec-blink absolute -right-1 -top-0.5 h-2 w-2 rounded-full bg-danger" aria-label="Recording" />}
                  {id === 'work' && p.working && <span className="rec-blink absolute -right-1 -top-0.5 h-2 w-2 rounded-full bg-accent" aria-label="Working" />}
                </span>
                <span className="tip" aria-hidden>
                  {label} <span className="ml-1 font-mono text-[11px] text-ink-3">{i + 1}</span>
                </span>
              </button>
            );
          })}
        </nav>

        <span className="mx-1.5 h-6 w-px shrink-0 bg-line-strong" aria-hidden />

        <form
          onSubmit={(e) => {
            e.preventDefault();
            submit(value);
          }}
          className="flex min-w-0 flex-1 items-center gap-2"
        >
          <label htmlFor="composer" className="sr-only">
            Message {p.personaLabel}
          </label>
          <input
            id="composer"
            ref={ref}
            value={value}
            onChange={(e) => setValue(e.target.value)}
            autoComplete="off"
            placeholder={`Ask ${p.personaLabel} anything`}
            className="bare h-10 min-w-0 flex-1 bg-transparent px-2 text-[15px] text-ink placeholder:text-ink-3 focus:outline-none"
          />
          {!value && (
            <button
              type="button"
              onClick={p.onPalette}
              aria-label="Open the command palette"
              className="press hidden shrink-0 items-center gap-1 rounded-lg border border-line px-2 py-1 font-mono text-[11px] text-ink-3 hover:text-ink sm:flex"
            >
              Ctrl K
            </button>
          )}
          <button
            type="submit"
            disabled={sending || !value.trim()}
            aria-label="Send"
            className="press grid h-10 w-10 shrink-0 place-items-center rounded-[13px] bg-accent text-accent-ink transition-opacity disabled:bg-surface-3 disabled:text-ink-3"
          >
            {sending ? <CircleNotch size={18} weight="bold" className="animate-spin" /> : <ArrowUp size={18} weight="bold" />}
          </button>
        </form>

        <span className="mx-1.5 hidden h-6 w-px shrink-0 bg-line-strong md:block" aria-hidden />

        <div className="hidden items-center gap-0.5 md:flex">
          <BarButton label="Look at my screen" onClick={() => p.onInspect('general')}>
            <Monitor size={19} />
          </BarButton>
          <BarButton label="Find the bug on screen" onClick={() => p.onInspect('debug')}>
            <Bug size={19} />
          </BarButton>
          <BarButton label="Evening debrief" onClick={p.onDebrief}>
            <MoonStars size={19} />
          </BarButton>
          <BarButton label="Conversation so far" onClick={p.onHistory} disabled={p.historyDisabled}>
            <ClockCounterClockwise size={19} />
          </BarButton>
        </div>
      </motion.div>
    </div>
  );
});

export default memo(CommandBar);
