import { useEffect, type ReactNode } from 'react';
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

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  return (
    <AnimatePresence>
      {open && (
        <div className="fixed inset-0 z-50">
          <motion.div
            className="absolute inset-0 bg-[rgb(8_8_7/0.6)] backdrop-blur-[2px]"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={onClose}
          />
          <motion.aside
            role="dialog"
            aria-modal
            aria-label={title}
            initial={reduce ? { opacity: 0 } : { x: 48, opacity: 0 }}
            animate={{ x: 0, opacity: 1 }}
            exit={reduce ? { opacity: 0 } : { x: 32, opacity: 0, transition: { duration: 0.18 } }}
            transition={{ type: 'spring', stiffness: 300, damping: 34 }}
            className="absolute inset-y-3 right-3 flex w-[min(560px,calc(100vw-24px))] flex-col overflow-hidden rounded-[20px] border border-line-strong bg-surface shadow-[0_40px_120px_-30px_rgb(0_0_0/0.9)]"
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
