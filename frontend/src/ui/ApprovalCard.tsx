import { useEffect, useState } from 'react';
import { motion, useReducedMotion } from 'motion/react';
import { ShieldCheck } from '@phosphor-icons/react';
import type { PendingApproval } from '../components/DynamicIsland';

interface ApprovalCardProps {
  approval: PendingApproval;
  personaLabel: string;
  onDecide: (d: 'confirm' | 'cancel' | 'always') => void;
  /** The backend drops the request without telling anyone once its time is up */
  onExpire: () => void;
}

/** A risky tool call waiting on a yes or no. Same decision as the notch's Allow / Deny. */
export default function ApprovalCard({ approval, personaLabel, onDecide, onExpire }: ApprovalCardProps) {
  const reduce = useReducedMotion();
  // The parent keys this card per request, so the countdown starts fresh for each one
  const [left, setLeft] = useState(() => Math.max(0, Math.round(approval.expires_in)));

  useEffect(() => {
    // Counted from a deadline, not by ticks: timers slow down in a background tab
    const deadline = Date.now() + Math.max(0, approval.expires_in) * 1000;
    const id = window.setInterval(() => setLeft(Math.max(0, Math.round((deadline - Date.now()) / 1000))), 1000);
    return () => window.clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- one deadline per card; the parent remounts it per request
  }, []);

  useEffect(() => {
    if (left === 0) onExpire();
  }, [left, onExpire]);

  return (
    <motion.section
      role="alertdialog"
      aria-label={`${personaLabel} needs your approval`}
      initial={reduce ? false : { opacity: 0, y: 16, scale: 0.98 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      exit={{ opacity: 0, y: 10, transition: { duration: 0.18 } }}
      transition={{ type: 'spring', stiffness: 260, damping: 26 }}
      className="panel will-change-[transform,opacity] pointer-events-auto relative overflow-hidden p-5"
    >
      {/* Time left to answer, running out along the top edge */}
      <span
        aria-hidden
        className="absolute inset-x-0 top-0 h-[2px] origin-left bg-accent transition-transform duration-1000 ease-linear"
        style={{ transform: `scaleX(${approval.expires_in > 0 ? left / approval.expires_in : 0})` }}
      />
      <div className="flex items-start gap-4">
        <ShieldCheck size={22} weight="duotone" className="mt-0.5 shrink-0 text-accent" />
        <div className="min-w-0 flex-1">
          <p className="text-[15px] font-medium leading-snug text-ink">
            {approval.ask ? `${personaLabel} wants to ${approval.ask}` : `${personaLabel} wants to go ahead with this`}
          </p>
          {/* Always the exact call as well: the sentence above is a description of it */}
          <p className={`mt-1 max-h-32 overflow-y-auto break-words leading-relaxed text-ink-2 ${approval.ask ? 'font-mono text-[12px]' : 'text-[14px]'}`}>
            {approval.summary}
          </p>
          <p className="mt-1 font-mono text-[12px] text-ink-3">
            {approval.tool}
            {left > 0 && <span className="tnum">, expires in {left}s</span>}
          </p>
        </div>
      </div>
      <div className="mt-4 flex flex-wrap justify-end gap-2">
        <button onClick={() => onDecide('cancel')} className="press rounded-full border border-line-strong px-4 py-2 text-[13px] text-ink-2 hover:text-ink">
          Deny
        </button>
        {approval.can_always && (
          <button onClick={() => onDecide('always')} className="press rounded-full border border-line-strong px-4 py-2 text-[13px] text-ink-2 hover:text-ink">
            Always allow
          </button>
        )}
        <button onClick={() => onDecide('confirm')} className="press rounded-full bg-accent px-5 py-2 text-[13px] font-medium text-accent-ink">
          Allow
        </button>
      </div>
    </motion.section>
  );
}
