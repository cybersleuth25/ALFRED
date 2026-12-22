import type { ReactNode } from 'react';
import { motion, useReducedMotion } from 'motion/react';

/** Title, one line of explanation, and a rule that draws itself in from the left as the page arrives. */
export default function PageHeader({ title, lede, aside }: { title: string; lede?: string; aside?: ReactNode }) {
  const reduce = useReducedMotion();
  return (
    <header className="pb-7">
      <div className="flex flex-wrap items-end justify-between gap-x-8 gap-y-4">
        <div className="min-w-0">
          <h1 className="text-[34px] font-light leading-[1.1] tracking-[-0.04em] text-ink">{title}</h1>
          {lede && <p className="mt-2.5 max-w-[110ch] pr-14 text-[15px] leading-relaxed text-ink-2">{lede}</p>}
        </div>
        {aside}
      </div>
      <motion.div
        aria-hidden
        className="mt-6 h-px origin-left bg-[linear-gradient(90deg,color-mix(in_oklab,var(--accent)_70%,transparent),var(--line-strong)_38%,transparent)]"
        initial={reduce ? false : { scaleX: 0, opacity: 0 }}
        animate={{ scaleX: 1, opacity: 1 }}
        transition={{ duration: 0.9, ease: [0.16, 1, 0.3, 1] }}
      />
    </header>
  );
}
