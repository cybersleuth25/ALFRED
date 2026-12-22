import { useEffect, useMemo, useRef, useState } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { ArrowElbowDownLeft, MagnifyingGlass, type Icon } from '@phosphor-icons/react';

export interface PaletteItem {
  id: string;
  label: string;
  hint?: string;
  icon: Icon;
  run: () => void;
}

interface PaletteProps {
  open: boolean;
  onClose: () => void;
  items: PaletteItem[];
  personaLabel: string;
  /** Anything typed that matches no command is sent as a message */
  onAsk: (text: string) => void;
}

function score(label: string, q: string) {
  const l = label.toLowerCase();
  if (l.startsWith(q)) return 3;
  if (l.includes(` ${q}`)) return 2;
  if (l.includes(q)) return 1;
  // letters in order, anywhere: "fcs" finds "Focus"
  let i = 0;
  for (const ch of l) if (ch === q[i]) i++;
  return i === q.length ? 0.5 : 0;
}

/** Ctrl K: every place and every action, from the keyboard. */
export default function Palette({ open, onClose, items, personaLabel, onAsk }: PaletteProps) {
  const reduce = useReducedMotion();
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const listRef = useRef<HTMLDivElement>(null);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return items;
    return items
      .map((it) => ({ it, s: score(it.label, q) }))
      .filter((x) => x.s > 0)
      .sort((a, b) => b.s - a.s)
      .map((x) => x.it);
  }, [items, query]);

  const index = Math.min(active, Math.max(0, shown.length - 1));

  useEffect(() => {
    listRef.current?.querySelector('[data-active="true"]')?.scrollIntoView({ block: 'nearest' });
  }, [index, shown]);

  const close = () => {
    onClose();
    setQuery('');
    setActive(0);
  };

  const run = (it?: PaletteItem) => {
    const text = query.trim();
    close();
    if (it) it.run();
    else if (text) onAsk(text);
  };

  return (
    <AnimatePresence>
      {open && (
        <div className="fixed inset-0 z-[62]">
          <motion.div className="absolute inset-0 bg-[rgb(5_6_7/0.66)]" transition={{ duration: 0.18 }} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={close} />
          <motion.div
            role="dialog"
            aria-modal="true"
            aria-label="Command palette"
            className="panel will-change-[transform,opacity] absolute left-1/2 top-[18vh] w-[min(600px,calc(100vw-32px))] overflow-hidden"
            style={{ x: '-50%' }}
            initial={reduce ? { opacity: 0 } : { opacity: 0, y: -14, scale: 0.97 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={reduce ? { opacity: 0 } : { opacity: 0, y: -8, scale: 0.98, transition: { duration: 0.13 } }}
            transition={{ type: 'spring', stiffness: 420, damping: 34 }}
          >
            <div className="flex items-center gap-3 border-b border-line px-5">
              <MagnifyingGlass size={18} className="shrink-0 text-ink-3" />
              <input
                autoFocus
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value);
                  setActive(0);
                }}
                onKeyDown={(e) => {
                  if (e.key === 'ArrowDown') {
                    e.preventDefault();
                    setActive(Math.min(index + 1, shown.length - 1));
                  } else if (e.key === 'ArrowUp') {
                    e.preventDefault();
                    setActive(Math.max(index - 1, 0));
                  } else if (e.key === 'Enter') {
                    e.preventDefault();
                    run(shown[index]);
                  } else if (e.key === 'Escape') {
                    e.preventDefault();
                    e.stopPropagation();
                    close();
                  }
                }}
                aria-label="Search commands"
                placeholder={`Go somewhere, do something, or ask ${personaLabel}`}
                className="bare h-14 min-w-0 flex-1 bg-transparent text-[16px] text-ink placeholder:text-ink-3 focus:outline-none"
              />
            </div>
            <div ref={listRef} className="max-h-[46vh] overflow-y-auto p-2">
              {shown.map((it, i) => {
                const on = i === index;
                const ItemIcon = it.icon;
                return (
                  <button
                    key={it.id}
                    data-active={on}
                    onPointerMove={() => setActive(i)}
                    onClick={() => run(it)}
                    className={`relative flex w-full items-center gap-3 rounded-[13px] px-3 py-2.5 text-left ${on ? 'text-ink' : 'text-ink-2'}`}
                  >
                    {on && (
                      <motion.span
                        layoutId="palette-active"
                        className="absolute inset-0 rounded-[13px] bg-surface-3"
                        transition={reduce ? { duration: 0 } : { type: 'spring', stiffness: 900, damping: 58 }}
                      />
                    )}
                    <ItemIcon size={18} className={`relative shrink-0 ${on ? 'text-accent' : 'text-ink-3'}`} />
                    <span className="relative min-w-0 flex-1 truncate text-[14.5px]">{it.label}</span>
                    {it.hint && <span className="relative shrink-0 font-mono text-[11px] text-ink-3">{it.hint}</span>}
                  </button>
                );
              })}
              {shown.length === 0 && (
                <button onClick={() => run()} className="flex w-full items-center gap-3 rounded-[13px] bg-surface-3 px-3 py-2.5 text-left text-ink">
                  <ArrowElbowDownLeft size={18} className="shrink-0 text-accent" />
                  <span className="min-w-0 flex-1 truncate text-[14.5px]">
                    Ask {personaLabel}: <span className="text-ink-2">{query.trim()}</span>
                  </span>
                </button>
              )}
            </div>
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  );
}
