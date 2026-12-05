import { useQuery } from '@tanstack/react-query';
import { api } from '../../services/api';
import { Panel } from '../../components/ui/page';

const TARGET_LABELS = { dp: 'Inventory-aware plan', sigmoid: 'Freshness rule' };

/** A reward share (net revenue / batch value) as points of batch value. */
export function points(value) {
  return value == null || !Number.isFinite(Number(value)) ? '—' : `${(Number(value) * 100).toFixed(1)}`;
}

export function interval(estimate) {
  if (!estimate) return '—';
  if (!estimate.ci95) return points(estimate.estimate);  // one decision: no interval
  const [lo, hi] = estimate.ci95;
  return `${points(estimate.estimate)} (${points(lo)}–${points(hi)})`;
}

/**
 * Off-policy evaluation of each markdown policy on this workspace's completed
 * decisions, from the propensity logged with every applied markdown.
 */
export default function PolicyEvaluation() {
  const { data, isError } = useQuery({
    queryKey: ['policy-evaluation', 90],
    queryFn: () => api.getPolicyEvaluation(90),
    staleTime: 60000,
  });
  if (isError || !data) return null;
  const targets = Object.entries(data.targets || {});
  return (
    <Panel
      index="E"
      title="Policy evaluation · 90 days"
      description="How each policy would have done on the markdowns you completed, estimated from logged propensities. Net revenue as % of the batch’s full-price value; 95% intervals."
    >
      {data.completed_with_propensity === 0 ? (
        <p className="text-xs text-muted-foreground">
          No completed markdowns with a logged propensity yet. Record outcomes of applied markdowns to start.
        </p>
      ) : (
        <>
          <dl className="grid grid-cols-2 gap-x-4 gap-y-3 font-mono text-[11.5px]">
            <div><dt className="eyebrow">Decisions used</dt><dd className="mt-1 text-foreground">{data.completed_with_propensity}</dd></div>
            <div><dt className="eyebrow">Explored</dt><dd className="mt-1 text-foreground">{data.explored_share == null ? '—' : `${Math.round(data.explored_share * 100)}%`}</dd></div>
            <div className="col-span-2"><dt className="eyebrow">What you applied</dt><dd className="mt-1 text-foreground">{points(data.logging_policy?.estimate)}% of value recovered</dd></div>
          </dl>
          <div className="mt-3 overflow-x-auto">
            <table className="w-full min-w-[300px] text-left text-xs">
              <thead className="border-b border-foreground font-mono text-[10.5px] uppercase tracking-[0.1em] text-muted-foreground">
                <tr>
                  <th className="py-2 font-medium">If every batch used</th>
                  <th className="py-2 text-right font-medium">Doubly robust</th>
                  <th className="py-2 text-right font-medium">SNIPS</th>
                </tr>
              </thead>
              <tbody className="font-mono tabular-nums text-foreground">
                {targets.map(([name, t]) => (
                  <tr key={name} className="border-t border-foreground/15">
                    <td className="py-2 pl-1 font-sans">
                      {TARGET_LABELS[name] || name}
                      <span className="block font-mono text-[10px] text-muted-foreground">
                        {t.matching_decisions} of {t.evaluable_decisions} match · ESS {t.effective_sample_size}
                      </span>
                    </td>
                    <td className="py-2 text-right">{interval(t.dr)}</td>
                    <td className="py-2 pr-1 text-right">{interval(t.snips)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      <p className="mt-3 text-[11px] leading-relaxed text-muted-foreground">
        {data.enough_data ? '' : `Fewer than 30 decisions: treat these as early. `}{data.caveat}
      </p>
    </Panel>
  );
}
