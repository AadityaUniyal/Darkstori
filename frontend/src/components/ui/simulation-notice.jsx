import { FlaskConical } from 'lucide-react';

/**
 * Visible label for views that run on sample data or simulated steps.
 * The README's data-mode rule: a simulation must never look like live
 * operational data, so every such view states what is and is not real.
 */
export function SimulationNotice({ children }) {
  return (
    <div
      role="note"
      className="flex items-start gap-2 rounded-xl border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-200"
    >
      <FlaskConical className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      <span>
        <strong className="font-semibold">Simulation · sample data.</strong> {children}
      </span>
    </div>
  );
}

export default SimulationNotice;
