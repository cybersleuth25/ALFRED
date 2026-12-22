import { useCallback, useEffect, useState } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { ArrowCounterClockwise, X } from '@phosphor-icons/react';
import Sheet from './Sheet';

interface Fact {
  id: number;
  fact: string;
  added_at: string;
  expires_on?: string | null;
  quote?: string | null;
}

interface FactsProps {
  open: boolean;
  onClose: () => void;
  personaLabel: string;
  /** Changes when the backend learns or forgets something */
  version: number;
}

const day = (iso: string) => new Date(iso).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });

/** What he knows about the user: every fact, the words it came from, and a way to remove it. */
export default function Facts({ open, onClose, personaLabel, version }: FactsProps) {
  const reduce = useReducedMotion();
  const [facts, setFacts] = useState<Fact[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [removed, setRemoved] = useState<Fact | null>(null);

  const load = useCallback(async () => {
    try {
      const r = await fetch('/api/facts');
      if (!r.ok) throw new Error(String(r.status));
      setFacts(((await r.json()) as { facts: Fact[] }).facts);
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    const id = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(id);
  }, [open, version, load]);

  const close = () => {
    setRemoved(null);
    onClose();
  };

  const forget = async (f: Fact) => {
    try {
      const r = await fetch(`/api/facts/${f.id}`, { method: 'DELETE' });
      if (!r.ok) throw new Error(String(r.status));
      setRemoved(f);
    } catch {
      setFailed(true);
    }
    await load();
  };

  const undo = async () => {
    if (!removed) return;
    try {
      const r = await fetch('/api/facts', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(removed),
      });
      if (!r.ok) throw new Error(String(r.status));
      setRemoved(null);
    } catch {
      setFailed(true);
    }
    await load();
  };

  return (
    <Sheet
      open={open}
      onClose={close}
      title={`What ${personaLabel} knows about you`}
      subtitle="Picked up from what you say. Remove anything that's wrong."
      footer={
        removed ? (
          <div className="flex w-full items-center justify-between gap-4" role="status">
            <p className="min-w-0 truncate text-[13px] text-ink-3">Forgotten: {removed.fact}</p>
            <button onClick={() => void undo()} className="press inline-flex shrink-0 items-center gap-2 rounded-full border border-line-strong px-4 py-2 text-[13px] text-ink-2 hover:text-ink">
              <ArrowCounterClockwise size={14} /> Undo
            </button>
          </div>
        ) : undefined
      }
    >
      {failed && <p className="mb-5 text-[13px] text-warn">That didn't reach {personaLabel}. Check that the backend is running.</p>}
      {facts?.length === 0 && (
        <p className="text-[14.5px] leading-relaxed text-ink-2">
          Nothing yet. Mention where you study, what you're building or when your exams are, and it will show up here.
        </p>
      )}
      <ul className="flex select-text flex-col">
        <AnimatePresence initial={false}>
        {facts?.map((f) => (
          <motion.li
            key={f.id}
            className="overflow-hidden border-b border-line last:border-0"
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={reduce ? { duration: 0 } : { type: 'spring', stiffness: 380, damping: 38 }}
          >
            <div className="flex items-start justify-between gap-4 py-4">
            <div className="min-w-0">
              <p className="text-[15px] leading-snug text-ink">{f.fact}</p>
              <p className="mt-1.5 text-[12.5px] leading-relaxed text-ink-3">
                {f.quote ? `You said \u201c${f.quote}\u201d, ` : 'Saved '}
                {day(f.added_at)}
                {f.expires_on ? `. Drops off after ${day(f.expires_on)}` : ''}
              </p>
            </div>
            <button
              onClick={() => void forget(f)}
              aria-label={`Forget: ${f.fact}`}
              title="Forget this"
              className="press grid h-9 w-9 shrink-0 place-items-center rounded-full text-ink-3 hover:bg-surface-2 hover:text-ink"
            >
              <X size={16} />
            </button>
            </div>
          </motion.li>
        ))}
        </AnimatePresence>
      </ul>
    </Sheet>
  );
}
