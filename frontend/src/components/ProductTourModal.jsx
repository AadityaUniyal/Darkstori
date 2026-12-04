import { useEffect, useState } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import { ArrowLeft, ArrowRight, X } from 'lucide-react';
import { Button } from './ui/page';

const EASE = [0.2, 0.9, 0.1, 1];

/** A four-step walk through the markdown loop: what the app does today, nothing more. */
const TOUR_STEPS = [
  {
    title: 'Tonight’s markdowns',
    subtitle: 'The markdown queue',
    description:
      'Each evening the queue lists the batches that expire within 24 hours, with a suggested price from the store’s markdown policy.',
    points: [
      ['Expiry countdown', 'Hours and minutes left, in coral when you should act soon'],
      ['Freshness', 'The recorded freshness score; a markdown is blocked until one exists'],
      ['Stock value', 'What the batch is worth at its current price'],
    ],
  },
  {
    title: 'Why this price',
    subtitle: 'Two policies, each explained',
    description:
      'A store uses either the freshness rule, which discounts by age, or the inventory-aware plan, which also weighs stock on hand and recent sales. Open “Why this price?” on any label to see the receipt.',
    points: [
      ['Shadow suggestion', 'What the other policy would have suggested'],
      ['Fallback', 'The plan falls back to the rule when a product has no sales history, and says so'],
      ['Assumptions', 'Demand rate and price elasticity behind every estimate'],
    ],
  },
  {
    title: 'Apply or dismiss',
    subtitle: 'Your call, recorded',
    description:
      'Apply sends the new price to your catalog through the webhooks you configure. Dismiss keeps the price. Both are stored, so decisions can be audited later.',
    points: [
      ['Apply', 'Writes the price change and queues the catalog update'],
      ['Dismiss', 'Records that you chose to hold the price'],
      ['Admins', 'Can switch each store between the two policies'],
    ],
  },
  {
    title: 'Report, then check',
    subtitle: 'Outcomes and evidence',
    description:
      'After a markdown, record how the batch ended: sold, wasted, remaining. The Evidence page shows how the pricing is tested, and labels anything simulated as a simulation.',
    points: [
      ['Outcomes', 'Sold, wasted and remaining units for each applied markdown'],
      ['Reported waste', 'A 90-day view of what operators reported'],
      ['Evidence', 'How each policy is measured, with its assumptions'],
    ],
  },
];

export default function ProductTourModal() {
  const reduce = useReducedMotion();
  const [isOpen, setIsOpen] = useState(false);
  const [currentStepIndex, setCurrentStepIndex] = useState(0);

  useEffect(() => {
    const handleOpenTour = () => {
      setCurrentStepIndex(0);
      setIsOpen(true);
    };
    window.addEventListener('darkstori:open-tour', handleOpenTour);
    return () => window.removeEventListener('darkstori:open-tour', handleOpenTour);
  }, []);

  const handleSkipOrComplete = () => {
    try {
      localStorage.setItem('darkstor_tour_completed', 'true');
    } catch {
      // Ignore storage errors
    }
    setIsOpen(false);
  };

  useEffect(() => {
    if (!isOpen) return undefined;
    const handle = (event) => { if (event.key === 'Escape') setIsOpen(false); };
    window.addEventListener('keydown', handle);
    return () => window.removeEventListener('keydown', handle);
  }, [isOpen]);

  const handleNext = () => {
    if (currentStepIndex < TOUR_STEPS.length - 1) setCurrentStepIndex((prev) => prev + 1);
    else handleSkipOrComplete();
  };

  const handlePrev = () => {
    if (currentStepIndex > 0) setCurrentStepIndex((prev) => prev - 1);
  };

  const step = TOUR_STEPS[currentStepIndex];
  const number = String(currentStepIndex + 1).padStart(2, '0');

  return (
    <AnimatePresence>
      {isOpen && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.15 }}
          className="fixed inset-0 z-[1000] flex items-center justify-center bg-foreground/40 p-4"
          onClick={handleSkipOrComplete}
        >
          <motion.div
            role="dialog"
            aria-modal="true"
            aria-labelledby="tour-title"
            initial={reduce ? { opacity: 0 } : { opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            exit={reduce ? { opacity: 0 } : { opacity: 0, y: 6 }}
            transition={{ duration: 0.25, ease: EASE }}
            className="max-h-[90vh] w-full max-w-lg overflow-y-auto border border-foreground bg-background text-foreground shadow-label"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between gap-3 border-b border-foreground px-5 py-3">
              <p className="eyebrow">How Darkstori works · Step {currentStepIndex + 1} of {TOUR_STEPS.length}</p>
              <button
                type="button"
                onClick={handleSkipOrComplete}
                className="inline-flex items-center gap-1 px-2 py-1 font-mono text-[10.5px] uppercase tracking-[0.1em] text-muted-foreground transition-colors hover:bg-foreground/[0.06] hover:text-foreground"
              >
                Skip <X size={13} />
              </button>
            </div>

            <AnimatePresence mode="wait" initial={false}>
              <motion.div
                key={currentStepIndex}
                initial={reduce ? { opacity: 0 } : { opacity: 0, x: 12 }}
                animate={{ opacity: 1, x: 0 }}
                exit={reduce ? { opacity: 0 } : { opacity: 0, x: -12 }}
                transition={{ duration: 0.2, ease: EASE }}
                className="px-5 py-6"
              >
                <p className="font-mono text-[11px] text-muted-foreground">{number} · {step.subtitle}</p>
                <h3 id="tour-title" className="mt-1 font-sign text-[2.6rem] font-extrabold uppercase leading-[0.9]">{step.title}</h3>
                <p className="mt-3 text-sm leading-relaxed text-muted-foreground">{step.description}</p>
                <dl className="mt-5 divide-y divide-foreground/15 border-y border-foreground/15">
                  {step.points.map(([label, desc]) => (
                    <div key={label} className="grid grid-cols-[8.5rem_1fr] gap-3 py-2.5">
                      <dt className="eyebrow pt-0.5 !text-foreground">{label}</dt>
                      <dd className="text-[13px] text-muted-foreground">{desc}</dd>
                    </div>
                  ))}
                </dl>
              </motion.div>
            </AnimatePresence>

            <div className="flex items-center justify-between gap-3 border-t border-foreground/15 px-5 py-3.5">
              <div className="flex gap-1" aria-label="Steps">
                {TOUR_STEPS.map((s, idx) => (
                  <button
                    key={s.title}
                    type="button"
                    onClick={() => setCurrentStepIndex(idx)}
                    className={`h-2.5 w-6 border border-foreground transition-colors ${idx === currentStepIndex ? 'bg-sticker-400' : idx < currentStepIndex ? 'bg-foreground' : 'bg-transparent'}`}
                    aria-label={`Go to step ${idx + 1}`}
                    aria-current={idx === currentStepIndex ? 'step' : undefined}
                  />
                ))}
              </div>
              <div className="flex items-center gap-2">
                {currentStepIndex > 0 && (
                  <Button variant="ghost" size="sm" onClick={handlePrev}>
                    <ArrowLeft size={14} /> Back
                  </Button>
                )}
                <Button variant="primary" size="sm" onClick={handleNext}>
                  {currentStepIndex === TOUR_STEPS.length - 1 ? 'Done' : 'Next'} <ArrowRight size={14} />
                </Button>
              </div>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
