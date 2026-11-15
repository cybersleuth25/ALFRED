import { forwardRef, useState } from 'react';
import { motion, useReducedMotion } from 'motion/react';
import { ArrowUp, CircleNotch } from '@phosphor-icons/react';

interface ComposerProps {
  onSend: (text: string) => Promise<void>;
  personaLabel: string;
  suggestions?: string[];
}

const Composer = forwardRef<HTMLInputElement, ComposerProps>(function Composer({ onSend, personaLabel, suggestions = [] }, ref) {
  const [value, setValue] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const reduce = useReducedMotion();

  const submit = async (text: string) => {
    const cmd = text.trim();
    if (!cmd || sending) return;
    setSending(true);
    setError(null);
    // The request stays open until the reply has been spoken; holding the text in the box that
    // long looks like nothing was sent
    setValue('');
    try {
      await onSend(cmd);
    } catch {
      setValue((v) => v || cmd); // give it back, unless something new was typed meanwhile
      setError(`${personaLabel} didn't get that. Check the backend is running, then try again.`);
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="flex flex-col gap-3">
      {suggestions.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {suggestions.map((s, i) => (
            <motion.button
              key={s}
              type="button"
              onClick={() => submit(s)}
              initial={reduce ? false : { opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: 0.5 + i * 0.06, duration: 0.5, ease: [0.16, 1, 0.3, 1] }}
              className="press rounded-full border border-line px-3.5 py-1.5 text-[13px] text-ink-2 hover:border-line-strong hover:bg-surface hover:text-ink"
            >
              {s}
            </motion.button>
          ))}
        </div>
      )}

      <form
        onSubmit={(e) => {
          e.preventDefault();
          submit(value);
        }}
        className="group flex items-center gap-2 rounded-full border border-line-strong bg-surface py-1.5 pl-5 pr-1.5 shadow-[inset_0_1px_0_rgb(255_255_240/0.04),0_12px_40px_-12px_rgb(0_0_0/0.6)] transition-colors focus-within:border-[color-mix(in_oklab,var(--accent)_55%,transparent)]"
      >
        <label htmlFor="composer" className="sr-only">
          Message {personaLabel}
        </label>
        <input
          id="composer"
          ref={ref}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          autoComplete="off"
          placeholder={`Ask ${personaLabel} anything`}
          className="h-10 min-w-0 flex-1 bg-transparent text-[15px] text-ink placeholder:text-ink-3 focus:outline-none"
        />
        {!value && (
          <kbd className="hidden rounded-md border border-line px-1.5 py-0.5 font-mono text-[11px] text-ink-3 sm:block" aria-hidden>
            /
          </kbd>
        )}
        <button
          type="submit"
          disabled={sending || !value.trim()}
          aria-label="Send"
          className="press grid h-10 w-10 shrink-0 place-items-center rounded-full bg-accent text-accent-ink disabled:bg-surface-3 disabled:text-ink-3"
        >
          {sending ? <CircleNotch size={18} weight="bold" className="animate-spin" /> : <ArrowUp size={18} weight="bold" />}
        </button>
      </form>
      {error && (
        <p role="alert" className="pl-5 text-[13px] text-danger">
          {error}
        </p>
      )}
    </div>
  );
});

export default Composer;
