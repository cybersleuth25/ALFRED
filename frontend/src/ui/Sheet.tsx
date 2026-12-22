import { useEffect, useRef, type ReactNode } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { X } from '@phosphor-icons/react';

interface SheetProps {
  open: boolean;
  title: string;
  subtitle?: string;
  onClose: () => void;
  footer?: ReactNode;
  children: ReactNode;
}

/** Slides in from the right over the console; Esc or the backdrop closes it. */
export default function Sheet({ open, title, subtitle, onClose, footer, children }: SheetProps) {
  const reduce = useReducedMotion();
  const panel = useRef<HTMLElement>(null);

  // The keyboard goes into the panel with you, and back to where it was when you leave
  useEffect(() => {
    if (!open) return;
    const before = document.activeElement as HTMLElement | null;
    panel.current?.focus({ preventScroll: true });
    return () => before?.focus?.({ preventScroll: true });
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  return (
    <AnimatePresence>
      {open && (
        <div className="fixed inset-0 z-[62]">
          <motion.div
            className="absolute inset-0 bg-[rgb(5_6_7/0.62)]"
            transition={{ duration: 0.22 }}
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={onClose}
          />
          <motion.aside
            ref={panel}
            tabIndex={-1}
            role="dialog"
            aria-modal
            aria-label={title}
            initial={reduce ? { opacity: 0 } : { x: 'calc(100% + 24px)' }}
            animate={reduce ? { opacity: 1 } : { x: 0 }}
            exit={reduce ? { opacity: 0 } : { x: 'calc(100% + 24px)', transition: { duration: 0.24, ease: [0.5, 0, 0.8, 0.4] } }}
            transition={{ type: 'spring', stiffness: 270, damping: 32 }}
            className="absolute inset-y-3 right-3 flex outline-none will-change-transform w-[min(560px,calc(100vw-24px))] flex-col overflow-hidden rounded-[20px] border border-line-strong bg-surface shadow-[0_40px_120px_-30px_rgb(0_0_0/0.9)]"
          >
            <header className="flex items-start justify-between gap-4 px-7 pb-5 pt-6">
              <div className="min-w-0">
                <h2 className="text-[20px] font-semibold tracking-[-0.02em] text-ink">{title}</h2>
                {subtitle && <p className="mt-1 truncate text-[13px] text-ink-3">{subtitle}</p>}
              </div>
              <button onClick={onClose} aria-label="Close" className="press -mr-2 grid h-9 w-9 shrink-0 place-items-center rounded-full text-ink-3 hover:bg-surface-2 hover:text-ink">
                <X size={18} />
              </button>
            </header>
            <div className="min-h-0 flex-1 overflow-y-auto px-7 pb-7">{children}</div>
            {footer && <footer className="flex justify-end gap-2 border-t border-line px-7 py-4">{footer}</footer>}
          </motion.aside>
        </div>
      )}
    </AnimatePresence>
  );
}
