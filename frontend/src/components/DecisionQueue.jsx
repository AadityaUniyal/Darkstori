import { forwardRef, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import {
  BarChart3, ChevronDown, CheckCircle2, Loader2, RefreshCw, Snowflake, Sparkles, WifiOff, X,
} from 'lucide-react';
import { toast } from 'sonner';
import { api } from '../services/api';
import { Button, EmptyState, Panel, Pill, PriceTag, Skeleton } from './ui/page';

export const ACTIVE_POLICY_LABELS = { dp: 'Inventory-aware plan', sigmoid: 'Freshness rule' };

export function formatRupees(value) {
  if (value == null || !Number.isFinite(Number(value))) return '—';
  const amount = Number(value) || 0;
  // Whole rupees for large figures; paise when they matter (a ₹2.25 markdown is not ₹2).
  const paise = Math.abs(amount) < 100 && !Number.isInteger(amount);
  return new Intl.NumberFormat('en-IN', {
    style: 'currency', currency: 'INR',
    minimumFractionDigits: paise ? 2 : 0, maximumFractionDigits: paise ? 2 : 0,
  }).format(amount);
}

/** A price figure without the currency sign, for PriceTag (which prints its own ₹). */
function priceFigure(value) {
  if (value == null || !Number.isFinite(Number(value))) return '—';
  return new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 }).format(Number(value));
}

const EASE = [0.2, 0.9, 0.1, 1];

/** One line of a printed receipt: label, dotted leader, value. */
function ReceiptLine({ label, children, className = '' }) {
  return (
    <div className={`flex items-baseline gap-2 ${className}`}>
      <span className="shrink-0 uppercase tracking-[0.06em] text-muted-foreground">{label}</span>
      <span aria-hidden className="min-w-[1.5rem] flex-1 translate-y-[-3px] border-b border-dotted border-foreground/35" />
      <span className="text-right text-foreground">{children}</span>
    </div>
  );
}

/** Why this price: the active policy, what the other policy would do, and the model's assumptions. */
export function PolicyExplanation({ item }) {
  const expected = item.model?.expected;
  const assumptions = item.model?.assumptions;
  const outcome = (key) => (expected?.[key]
    ? `${formatRupees(expected[key].expected_net_inr)}, ${expected[key].expected_leftover_units} units left`
    : null);
  return (
    <div className="border border-dashed border-foreground/35 bg-background px-4 py-3.5 font-mono text-[11.5px] leading-relaxed text-foreground">
      <p className="eyebrow border-b border-dashed border-foreground/25 pb-2 text-center">Pricing receipt</p>
      <div className="mt-2.5 space-y-1">
        <ReceiptLine label="Policy">
          <span className="font-semibold">{ACTIVE_POLICY_LABELS[item.policy] || item.policy}</span>
        </ReceiptLine>
        {item.shadow && (
          <ReceiptLine label="Other policy">
            <span>{ACTIVE_POLICY_LABELS[item.shadow.policy]} would suggest {item.shadow.discount_pct}% off</span>
          </ReceiptLine>
        )}
      </div>
      {item.explored && (
        <p className="mt-2.5 border-l-2 border-foreground/40 pl-2.5 text-muted-foreground">
          This store explores: this discount was drawn at random from the allowed range (never above 70% off) so other
          policies can be evaluated on real outcomes. Apply it only if it looks reasonable to you.
        </p>
      )}
      {item.fallback_reason && (
        <p className="mt-2.5 border-l-2 border-amber-500 pl-2.5 text-amber-800 dark:text-amber-200">
          This store uses the inventory-aware plan, but it fell back to the freshness rule: {item.fallback_reason}.
        </p>
      )}
      {expected && (
        <>
          <p className="mt-3 border-t border-dashed border-foreground/25 pt-2.5 text-muted-foreground">
            Model estimate after disposal cost:
          </p>
          <div className="mt-1 space-y-1">
            <ReceiptLine label="Plan">{outcome('dp')}</ReceiptLine>
            <ReceiptLine label="Rule">{outcome('sigmoid')}</ReceiptLine>
            <ReceiptLine label="No markdown">{outcome('no_markdown')}</ReceiptLine>
          </div>
          <p className="mt-3 border-t border-dashed border-foreground/25 pt-2.5 text-[10.5px] text-muted-foreground">
            {demandBasis(assumptions)} Price elasticity {assumptions.elasticity}. {item.model.caveat}
          </p>
        </>
      )}
    </div>
  );
}

export function demandBasis(a) {
  const intervals = a.sale_intervals ?? a.depletion_events ?? 0;
  const parts = [`Assumes ${a.demand_units_per_hour_full_price} units/h at full price on average`];
  const evidence = [`${intervals} sales reports over ${a.history_hours} h`];
  if (a.censored_intervals) evidence.push(`${a.censored_intervals} ended sold out, so counted as at least that`);
  if (a.pooled_stores) evidence.push(`pooled with ${a.pooled_stores} other store${a.pooled_stores > 1 ? 's' : ''}`);
  parts.push(` (${evidence.join('; ')})`);
  if (a.time_of_day_profile) parts.push(', busier by day than at night');
  return `${parts.join('')}.`;
}

const POLICY_LABELS = {
  no_markdown: 'No markdown',
  late_clearance: '30% off, last 4 h',
  fixed_step: 'Fixed 15/30/50% steps',
  sigmoid_rule: 'Current sigmoid rule',
  dp_prior: 'Inventory-aware DP (fixed prior)',
  dp_optimal: 'DP optimum (knows true demand)',
};

const URGENCY = {
  critical: { label: 'Act soon', tone: 'coral', text: 'text-coral-600 dark:text-coral-400' },
  high: { label: 'Today', tone: 'amber', text: 'text-amber-700 dark:text-amber-300' },
  watch: { label: 'Watch', tone: 'ink', text: 'text-foreground' },
};

/** Hours to expiry as a printed countdown: "EXPIRES IN 3H 12M". */
function ExpiryCountdown({ hours, className }) {
  const value = Number(hours);
  let text;
  if (!Number.isFinite(value)) text = 'Expiry not recorded';
  else if (value <= 0) text = 'Expired';
  else {
    const whole = Math.floor(value);
    const minutes = Math.round((value - whole) * 60);
    const h = minutes === 60 ? whole + 1 : whole;
    const m = minutes === 60 ? 0 : minutes;
    text = h > 0 ? `Expires in ${h}h ${String(m).padStart(2, '0')}m` : `Expires in ${m}m`;
  }
  return (
    <p className={`font-mono text-[13px] font-semibold uppercase tracking-[0.08em] tabular-nums ${className}`} title={Number.isFinite(value) ? `${value} hours to expiry` : undefined}>
      {text}
    </p>
  );
}

const SEGMENTS = 10;

/** Freshness as a row of square segments, like a printed gauge. */
function FreshnessBar({ score }) {
  if (score == null) return <span className="font-mono text-[11px] uppercase tracking-[0.08em] text-amber-700 dark:text-amber-300">Freshness not measured</span>;
  const pct = Math.round(score * 100);
  const filled = Math.round(pct / (100 / SEGMENTS));
  const color = pct < 35 ? 'bg-coral-500' : pct < 60 ? 'bg-amber-400' : 'bg-fresh';
  return (
    <div className="flex items-center gap-2.5" role="img" aria-label={`Freshness ${pct}%`}>
      <span className="eyebrow">Fresh</span>
      <span className="flex gap-[2px]">
        {Array.from({ length: SEGMENTS }, (_, i) => (
          <span key={i} className={`h-2.5 w-2 ${i < filled ? color : 'bg-foreground/10'}`} />
        ))}
      </span>
      <span className="font-mono text-[11px] font-semibold tabular-nums text-foreground">{pct}%</span>
    </div>
  );
}

const inputClass = 'mt-1 h-10 w-full border border-foreground/30 bg-background px-3 font-mono text-sm tabular-nums text-foreground outline-none transition-colors focus:border-foreground focus:ring-1 focus:ring-foreground';

function OutcomeForm({ item, busy, pending, onSubmit, onCancel }) {
  const [draft, setDraft] = useState({ sold_units: '', wasted_units: '', remaining_units: '', realized_avg_price: String(item.current_price || '') });
  return (
    <form
      className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit({
          sold_units: Number(draft.sold_units),
          wasted_units: Number(draft.wasted_units),
          remaining_units: Number(draft.remaining_units),
          realized_avg_price: Number(draft.realized_avg_price),
        });
      }}
    >
      {[
        ['sold_units', 'Sold units'],
        ['wasted_units', 'Wasted units'],
        ['remaining_units', 'Remaining'],
        ['realized_avg_price', 'Avg sale price ₹'],
      ].map(([field, label]) => (
        <label key={field} className="eyebrow block">
          {label}
          <input
            type="number"
            min="0"
            step={field === 'realized_avg_price' ? '0.01' : '1'}
            required
            value={draft[field]}
            onChange={(event) => setDraft((d) => ({ ...d, [field]: event.target.value }))}
            className={inputClass}
          />
        </label>
      ))}
      <div className="col-span-2 flex items-center justify-end gap-2 sm:col-span-4">
        <Button variant="ghost" size="sm" onClick={onCancel}>Cancel</Button>
        <Button type="submit" variant="primary" size="sm" disabled={busy}>
          {pending && <Loader2 size={13} className="animate-spin" />} Save batch outcome
        </Button>
      </div>
    </form>
  );
}

/** The tear line between a label's body and its stub: dashed rule with punched notches at each edge. */
function TearLine() {
  return (
    <div aria-hidden className="relative h-0 border-t border-dashed border-foreground/40">
      <span className="absolute -left-[7px] -top-[6px] h-3 w-3 rounded-full border border-foreground bg-background [clip-path:inset(0_0_0_50%)]" />
      <span className="absolute -right-[7px] -top-[6px] h-3 w-3 rounded-full border border-foreground bg-background [clip-path:inset(0_50%_0_0)]" />
    </div>
  );
}

const DecisionCard = forwardRef(function DecisionCard({ item, busy, applyPending, outcomePending, onApply, onDismiss, onOutcome }, ref) {
  const [explain, setExplain] = useState(false);
  const [recording, setRecording] = useState(false);
  const reduce = useReducedMotion();
  const urgency = URGENCY[item.priority] || URGENCY.watch;
  const discount = item.current_price ? Math.round((1 - item.suggested_price / item.current_price) * 100) : 0;
  const showExplain = !item.needs_outcome && !item.requires_freshness_measurement;
  const isMarkdown = !item.needs_outcome && item.suggested_price < item.current_price;
  const meta = [item.store_name, item.category, item.quantity != null ? `${item.quantity} units` : null].filter(Boolean).join(' · ');

  return (
    <motion.article
      ref={ref}
      layout={!reduce}
      initial={reduce ? false : { opacity: 0, y: 4 }}
      animate={{ opacity: 1, y: 0 }}
      exit={reduce ? undefined : { opacity: 0, x: 24, transition: { duration: 0.15, ease: EASE } }}
      transition={{ duration: 0.15, ease: EASE }}
      className="relative border border-foreground bg-card shadow-label-sm"
    >
      <div className="p-4 sm:p-5">
        <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
          <div className="min-w-0 flex-1">
            <p className="eyebrow truncate">{meta}</p>
            <h3 className="mt-1 truncate text-[17px] font-semibold leading-snug text-foreground">{item.product_name || item.title}</h3>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {item.needs_outcome ? (
              <Pill tone="fresh"><CheckCircle2 size={11} /> Applied · outcome due</Pill>
            ) : (
              <Pill tone={urgency.tone}>{urgency.label}</Pill>
            )}
            {item.policy && !item.needs_outcome && (
              <Pill tone={item.policy === 'dp' ? 'azure' : 'ink'}>
                {item.policy === 'dp' ? <Sparkles size={11} /> : <Snowflake size={11} />} {ACTIVE_POLICY_LABELS[item.policy]}
              </Pill>
            )}
          </div>
        </div>

        <div className="mt-4 flex flex-wrap items-end justify-between gap-x-6 gap-y-4">
          <div className="flex items-end gap-3">
            {isMarkdown ? (
              <>
                <PriceTag was={priceFigure(item.current_price)} now={priceFigure(item.suggested_price)} />
                <Pill tone="sticker" className="mb-1">−{discount}%</Pill>
              </>
            ) : (
              <div>
                <p className="eyebrow">{item.needs_outcome ? 'Marked down to' : 'Shelf price'}</p>
                <p className="mt-1 font-sign text-5xl font-black leading-none text-foreground">₹{priceFigure(item.current_price)}</p>
              </div>
            )}
          </div>
          <div className="space-y-2 sm:text-right">
            <ExpiryCountdown hours={item.hours_to_expiry} className={item.needs_outcome ? 'text-muted-foreground' : urgency.text} />
            <div className="sm:flex sm:justify-end"><FreshnessBar score={item.freshness_score} /></div>
            <p className="font-mono text-[11px] uppercase tracking-[0.08em] text-muted-foreground">
              Stock value <span className="font-semibold tabular-nums text-foreground">{formatRupees(item.inventory_value_inr)}</span>
            </p>
          </div>
        </div>

        {item.requires_freshness_measurement && (
          <p className="mt-4 border-l-2 border-amber-500 bg-amber-400/10 px-3 py-2 text-xs text-amber-800 dark:text-amber-200">
            A markdown is blocked until this batch has a recorded freshness measurement.
          </p>
        )}

        {item.needs_outcome && (
          <div className="mt-4 border border-foreground/20 bg-background p-4">
            <p className="text-sm font-semibold text-foreground">How did this batch end?</p>
            <p className="mt-0.5 text-xs text-muted-foreground">
              Report the <span className="font-mono tabular-nums text-foreground">{item.applied_quantity}</span> units after the markdown. Outcomes are what future policies are judged on.
            </p>
            {recording ? (
              <OutcomeForm
                item={item}
                busy={busy}
                pending={outcomePending}
                onCancel={() => setRecording(false)}
                onSubmit={(outcome) => onOutcome(outcome)}
              />
            ) : (
              <Button variant="secondary" size="sm" className="mt-3" onClick={() => setRecording(true)}>Enter final disposition</Button>
            )}
          </div>
        )}

        <AnimatePresence initial={false}>
          {showExplain && explain && (
            <motion.div
              initial={reduce ? { opacity: 0 } : { height: 0, opacity: 0 }}
              animate={{ height: 'auto', opacity: 1 }}
              exit={reduce ? { opacity: 0 } : { height: 0, opacity: 0 }}
              transition={{ duration: 0.22, ease: EASE }}
              className="overflow-hidden"
            >
              <div className="pt-4"><PolicyExplanation item={item} /></div>
            </motion.div>
          )}
        </AnimatePresence>
      </div>

      <TearLine />

      <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 sm:px-5">
        <div className="flex flex-wrap items-center gap-3">
          {showExplain && (
            <button
              type="button"
              onClick={() => setExplain((v) => !v)}
              className="inline-flex items-center gap-1.5 font-mono text-[11px] font-medium uppercase tracking-[0.1em] text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              aria-expanded={explain}
            >
              Why this price?
              <ChevronDown size={13} className={`transition-transform duration-150 ${explain ? 'rotate-180' : ''}`} />
            </button>
          )}
          {item.catalog_sync && (
            <span className="font-mono text-[10.5px] uppercase tracking-[0.08em] text-muted-foreground">
              Storefront price: {CATALOG_STATUS[item.catalog_sync.status] || item.catalog_sync.status}
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          {!item.needs_outcome && (
            <Button variant="ghost" size="sm" onClick={onDismiss} disabled={busy} aria-label={`Dismiss ${item.product_name}`}>
              <X size={14} /> Dismiss
            </Button>
          )}
          {item.can_apply && (
            <Button
              variant="sticker"
              size="sm"
              onClick={onApply}
              disabled={busy}
              aria-label={`Apply markdown to ${formatRupees(item.suggested_price)} for ${item.product_name}`}
            >
              {applyPending && <Loader2 size={14} className="animate-spin" />}
              <span className="font-mono uppercase tracking-[0.06em]">Apply</span>
              <span className="font-sign text-base font-black leading-none">₹{priceFigure(item.suggested_price)}</span>
            </Button>
          )}
        </div>
      </div>
    </motion.article>
  );
});

export function PolicySimulation() {
  const [assumptions, setAssumptions] = useState({ elasticity: 1.5, load_factor: 1.0 });
  const { data: simulation, isLoading } = useQuery({
    queryKey: ['policy-simulation', assumptions],
    queryFn: () => api.getPolicySimulation(assumptions),
    staleTime: 60000,
  });
  return (
    <div>
      <div className="flex flex-wrap items-center gap-3">
        {[
          ['elasticity', 'Price elasticity', [0.5, 1, 1.5, 2, 3]],
          ['load_factor', 'Demand ÷ stock', [0.5, 0.8, 1, 1.5]],
        ].map(([field, label, options]) => (
          <label key={field} className="eyebrow flex items-center gap-1.5">
            {label}
            <select
              value={assumptions[field]}
              onChange={(event) => setAssumptions((prev) => ({ ...prev, [field]: Number(event.target.value) }))}
              className="h-8 border border-foreground/30 bg-background px-2 font-mono text-xs text-foreground outline-none focus:border-foreground"
            >
              {options.map((value) => <option key={value} value={value}>{value}</option>)}
            </select>
          </label>
        ))}
        {isLoading && <Loader2 size={14} className="animate-spin text-muted-foreground" />}
      </div>
      {simulation?.policies && (
        <div className="mt-3 overflow-x-auto">
          <table className="w-full min-w-[520px] text-left text-xs">
            <thead className="border-b border-foreground font-mono text-[10.5px] uppercase tracking-[0.1em] text-muted-foreground">
              <tr>
                <th className="py-2 font-medium">Policy</th>
                <th className="py-2 text-right font-medium">Profit ₹</th>
                <th className="py-2 text-right font-medium">Waste %</th>
                <th className="py-2 text-right font-medium">Avg discount %</th>
                <th className="py-2 text-right font-medium">Regret %</th>
              </tr>
            </thead>
            <tbody className="font-mono tabular-nums text-foreground">
              {Object.entries(POLICY_LABELS).map(([key, label]) => {
                const row = simulation.policies[key];
                if (!row) return null;
                return (
                  <tr key={key} className={`border-t border-foreground/15 ${key === 'dp_prior' ? 'bg-sticker-400/25 font-semibold' : ''}`}>
                    <td className="py-2 pl-1 font-sans">{label}</td>
                    <td className="py-2 text-right">{Math.round(row.profit.mean)} ± {Math.round(row.profit.ci95)}</td>
                    <td className="py-2 text-right">{row.waste_pct.mean.toFixed(1)}</td>
                    <td className="py-2 text-right">{row.avg_discount_sold_pct.mean.toFixed(1)}</td>
                    <td className="py-2 pr-1 text-right">{row.regret_pct_of_value.mean.toFixed(1)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <p className="mt-3 text-[11px] leading-relaxed text-muted-foreground">
        {simulation?.caveat || 'Simulation with assumed demand parameters.'} One 40-unit, 48-hour batch,
        {' '}{simulation?.assumptions?.runs || 0} paired runs; ± is a 95% interval.
      </p>
    </div>
  );
}

const PAGE = 6;

const CATALOG_STATUS = {
  pending: 'queued',
  delivered: 'delivered',
  dead: 'failed, needs retry',
};

export default function DecisionQueue({ city }) {
  const queryClient = useQueryClient();
  const [visible, setVisible] = useState(PAGE);
  const queryKey = useMemo(() => ['decision-queue', city], [city]);
  const { data, isLoading, isError, refetch, isFetching } = useQuery({
    queryKey,
    queryFn: () => api.getDecisionQueue(city),
    enabled: Boolean(city),
    refetchInterval: 90000,
    staleTime: 30000,
  });

  const refreshQueue = () => {
    queryClient.invalidateQueries({ queryKey });
    queryClient.invalidateQueries({ queryKey: ['decision-impact'] });
    // Applying and recording outcomes change stock and the ledger.
    queryClient.invalidateQueries({ queryKey: ['stock'] });
  };

  const errorText = (error, fallback) => error?.response?.data?.error || error?.response?.data?.detail || fallback;

  const applyMutation = useMutation({
    mutationFn: ({ recommendationId, ...options }) => api.applyDecisionRecommendation(recommendationId, options),
    onSuccess: (result) => {
      if (result?.after?.physical_variance && result.after.physical_variance !== 0) {
        toast.info(`Stock ledger updated: ${result.after.physical_variance} units variance recorded.`);
      }
      const syncNote = result?.catalog_sync?.status === 'pending' ? ' · catalog update queued' : '';
      toast.success(`Markdown applied · ${formatRupees(result.before.current_price)} → ${formatRupees(result.after.current_price)}${syncNote}`);
      refreshQueue();
      // The outbox worker delivers within seconds; pick up the new catalog status.
      if (result?.catalog_sync?.status === 'pending') setTimeout(() => queryClient.invalidateQueries({ queryKey }), 8000);
    },
    onError: (error) => {
      toast.error(errorText(error, 'Could not apply this markdown. Refresh the queue and try again.'));
      if (error?.response?.status === 409) refreshQueue();
    },
  });

  const feedbackMutation = useMutation({
    mutationFn: (recommendationId) => api.recordDecisionFeedback(recommendationId, 'dismissed'),
    onSuccess: () => { toast('Dismissed and recorded.'); refreshQueue(); },
    onError: (error) => toast.error(errorText(error, 'Could not record this decision.')),
  });

  const outcomeMutation = useMutation({
    mutationFn: ({ recommendationId, ...outcome }) => api.recordDecisionOutcome(recommendationId, outcome),
    onSuccess: (result) => {
      const stockNote = Number.isFinite(result?.stock_after) ? ` · stock now ${result.stock_after}` : '';
      toast.success(`Outcome recorded · ${formatRupees(result.sold_revenue_inr)} reported revenue${stockNote}`);
      refreshQueue();
    },
    onError: (error) => toast.error(errorText(error, 'Could not record the batch outcome.')),
  });

  const recommendations = data?.recommendations || [];
  const pendingId = outcomeMutation.variables?.recommendationId || applyMutation.variables?.recommendationId || feedbackMutation.variables;
  const anyPending = applyMutation.isPending || feedbackMutation.isPending || outcomeMutation.isPending;

  return (
    <Panel
      padded={false}
      index="A"
      title={(
        <span className="flex items-center gap-2">
          Decision queue
          {!isLoading && !isError && <Pill tone="ink"><span className="tabular-nums">{recommendations.length}</span> open</Pill>}
        </span>
      )}
      description={data?.method || 'Near-expiry batches with a suggested markdown from each store’s policy.'}
      actions={(
        <Button variant="secondary" size="sm" onClick={() => refetch()} disabled={isFetching} aria-label="Refresh decision queue">
          <RefreshCw size={14} className={isFetching ? 'animate-spin' : ''} /> Refresh
        </Button>
      )}
    >
      <div className="p-4 sm:p-5">
        {isLoading ? (
          <div className="space-y-4">
            {[0, 1, 2].map((key) => <Skeleton key={key} className="h-48 border border-foreground/15" />)}
          </div>
        ) : isError ? (
          <EmptyState icon={WifiOff} tone="coral" title="Live recommendations are unavailable" action={<Button onClick={() => refetch()}>Try again</Button>}>
            The queue needs Darkstori’s API. Sample actions are never shown as live recommendations.
          </EmptyState>
        ) : recommendations.length === 0 ? (
          <EmptyState icon={CheckCircle2} tone="fresh" title="Nothing to decide right now">
            Every near-expiry batch in {city} is priced as its store’s policy recommends.
            {data?.held_at_current_price ? ` ${data.held_at_current_price} batch(es) are held at their current price because the plan expects them to sell.` : ''}
          </EmptyState>
        ) : (
          <div className="space-y-4">
            <AnimatePresence mode="popLayout" initial>
              {recommendations.slice(0, visible).map((item) => (
                <DecisionCard
                  key={item.id}
                  item={item}
                  busy={pendingId === item.id && anyPending}
                  applyPending={pendingId === item.id && applyMutation.isPending}
                  outcomePending={pendingId === item.id && outcomeMutation.isPending}
                  onApply={() => applyMutation.mutate({ recommendationId: item.id, batch_version: item.batch_version })}
                  onDismiss={() => feedbackMutation.mutate(item.id)}
                  onOutcome={(outcome) => outcomeMutation.mutate({ recommendationId: item.id, ...outcome })}
                />
              ))}
            </AnimatePresence>
            {recommendations.length > visible && (
              <Button variant="secondary" className="w-full" onClick={() => setVisible((v) => v + PAGE)}>
                Show {Math.min(PAGE, recommendations.length - visible)} more of {recommendations.length - visible} remaining
              </Button>
            )}
            {data?.held_at_current_price > 0 && (
              <p className="flex items-start gap-2.5 border-t border-dashed border-foreground/25 px-1 pt-3 font-mono text-[11px] uppercase leading-relaxed tracking-[0.06em] text-muted-foreground">
                <BarChart3 size={14} className="mt-px shrink-0" />
                <span>
                  <span className="font-semibold tabular-nums text-foreground">{data.held_at_current_price}</span> more batch(es) are held at full price: the plan expects them to sell before expiry.
                </span>
              </p>
            )}
          </div>
        )}
      </div>
    </Panel>
  );
}
