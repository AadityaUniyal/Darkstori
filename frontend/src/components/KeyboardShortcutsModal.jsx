import { useEffect } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import { X } from 'lucide-react';

const SHORTCUTS = [
  { keys: ['Ctrl', 'K'], description: 'Open the command menu (⌘K on a Mac)' },
  { keys: ['?'], description: 'Show or hide this list' },
  { keys: ['Esc'], description: 'Close the open dialog' },
  { keys: ['↑', '↓', '↵'], description: 'Move through and open command menu results' },
];

export default function KeyboardShortcutsModal({ isOpen, onClose }) {
  const reduce = useReducedMotion();

  useEffect(() => {
    if (!isOpen) return undefined;
    const handle = (event) => { if (event.key === 'Escape') onClose?.(); };
    window.addEventListener('keydown', handle);
    return () => window.removeEventListener('keydown', handle);
  }, [isOpen, onClose]);

  return (
    <AnimatePresence>
      {isOpen && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.15 }}
          className="fixed inset-0 z-[1000] flex items-center justify-center bg-foreground/40 p-5"
          onClick={onClose}
        >
          <motion.div
            role="dialog"
            aria-modal="true"
            aria-labelledby="shortcuts-title"
            initial={reduce ? { opacity: 0 } : { opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            exit={reduce ? { opacity: 0 } : { opacity: 0, y: 6 }}
            transition={{ duration: 0.22, ease: [0.2, 0.9, 0.1, 1] }}
            className="max-h-[90vh] w-full max-w-md overflow-y-auto border border-foreground bg-background text-foreground shadow-label"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3 border-b border-foreground px-5 py-4">
              <div>
                <p className="eyebrow">Keyboard</p>
                <h3 id="shortcuts-title" className="mt-1 font-sign text-3xl font-extrabold uppercase leading-none">Shortcuts</h3>
              </div>
              <button
                type="button"
                onClick={onClose}
                className="grid h-8 w-8 place-items-center text-muted-foreground transition-colors hover:bg-foreground/[0.06] hover:text-foreground"
                aria-label="Close shortcuts"
              >
                <X size={16} />
              </button>
            </div>

            <ul className="divide-y divide-foreground/15 px-5">
              {SHORTCUTS.map((shortcut) => (
                <li key={shortcut.description} className="flex items-center justify-between gap-4 py-3">
                  <span className="text-sm text-foreground">{shortcut.description}</span>
                  <span className="flex shrink-0 gap-1">
                    {shortcut.keys.map((key) => (
                      <kbd key={key} className="min-w-[1.75rem] border border-foreground bg-card px-1.5 py-0.5 text-center font-mono text-[11px] font-semibold shadow-label-sm">
                        {key}
                      </kbd>
                    ))}
                  </span>
                </li>
              ))}
            </ul>

            <p className="border-t border-foreground/15 px-5 py-3 font-mono text-[10.5px] uppercase tracking-[0.1em] text-muted-foreground">
              ? is ignored while you type in a field.
            </p>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
