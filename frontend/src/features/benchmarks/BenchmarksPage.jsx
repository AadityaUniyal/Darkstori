import { useMemo, useState } from 'react';
import { useQueries, useQuery } from '@tanstack/react-query';
import { AlertTriangle, FileText, RefreshCw } from 'lucide-react';
import { Button, EmptyState, PageHeader, Panel, Pill, Skeleton, StatStrip, StatTile } from '../../components/ui/page';
import { formatRupees } from '../../components/DecisionQueue';
import { api } from '../../services/api';

/**
 * Evidence: the committed evaluation reports (docs/evaluation/*.json), served
 * unchanged by GET /api/v1/evidence/{name}. Every figure below is read from
 * those reports or computed from them in plain sight (e.g. a relative
 * reduction); nothing is typed in. A report that is missing says so.
 */

const REPORTS = ['demand_forecast', 'markdown_policy', 'load_test'];

const pct = (v, digits = 1) => (v == null || !Number.isFinite(Number(v)) ? '—' : `${(Number(v) * 100).toFixed(digits)}%`);
const fixed = (v, digits = 1) => (v == null || !Number.isFinite(Number(v)) ? '—' : Number(v).toFixed(digits));
const int = (v) => (v == null || !Number.isFinite(Number(v)) ? '—' : new Intl.NumberFormat('en-IN').format(Math.round(Number(v))));
const ms = (v) => {
  if (v == null || !Number.isFinite(Number(v))) return '—';
  const n = Number(v);
  return n >= 1000 ? `${(n / 1000).toFixed(2)} s` : `${n.toFixed(n < 100 ? 1 : 0)} ms`;
};

function Caveats({ items }) {
  return (
    <ul className="mt-5 space-y-1.5 border-t border-dashed border-foreground/25 pt-4">
      {items.filter(Boolean).map((text) => (
        <li key={text} className="flex gap-2 text-[12.5px] leading-relaxed text-muted-foreground">
          <AlertTriangle size={13} className="mt-0.5 shrink-0 text-amber-600 dark:text-amber-300" aria-hidden />
          <span>{text}</span>
        </li>
      ))}
    </ul>
  );
}

function Source({ meta }) {
  if (!meta) return null;
  return (
    <p className="mt-4 font-mono text-[10.5px] leading-relaxed text-muted-foreground">
      Source <span className="text-foreground">{meta.source_file}</span>
      {meta.regenerate && <> · regenerate with <span className="text-foreground">{meta.regenerate}</span></>}
    </p>
  );
}

/** Horizontal bars, one per row. `highlight` rows print in ink, the rest in a lighter rule. */
function Bars({ rows, format, max, unitLabel }) {
  const top = max ?? Math.max(...rows.map((r) => r.value).filter(Number.isFinite), 0);
  return (
    <div role="table" aria-label={unitLabel} className="space-y-1.5">
      {rows.map((row) => (
        <div role="row" key={row.key} className="grid grid-cols-[minmax(0,13rem)_minmax(0,1fr)_4.5rem] items-center gap-3 text-[12.5px]">
          <span role="cell" className={`truncate ${row.highlight ? 'font-semibold text-foreground' : 'text-muted-foreground'}`}>{row.label}</span>
          <span role="cell" className="relative h-4 bg-foreground/[0.05]">
            <span
              className={`absolute inset-y-0 left-0 ${row.highlight ? 'bg-foreground' : 'bg-foreground/30'}`}
              style={{ width: `${top > 0 ? Math.max(0, Math.min(100, (row.value / top) * 100)) : 0}%` }}
            />
          </span>
          <span role="cell" className={`text-right font-mono tabular-nums ${row.highlight ? 'font-semibold text-foreground' : 'text-muted-foreground'}`}>{format(row.value)}</span>
        </div>
      ))}
    </div>
  );
}

function ReportFrame({ index, title, question, state, children }) {
  return (
    <Panel index={index} title={title} description={question}>
      {state.isLoading ? (
        <div className="space-y-3"><Skeleton className="h-16" /><Skeleton className="h-40" /></div>
      ) : state.isError ? (
        <EmptyState icon={FileText} tone="amber" title="Report unavailable" action={<Button size="sm" onClick={() => state.refetch()}>Try again</Button>}>
          {state.error?.response?.data?.detail || 'This report could not be loaded from the API.'}
        </EmptyState>
      ) : children}
    </Panel>
  );
}

/* ------------------------------------------------------------------ */
/* Demand forecast                                                     */
/* ------------------------------------------------------------------ */

const FORECAST_LABELS = {
  naive: 'Naive (last value)',
  seasonal_naive_7: 'Seasonal naive (same weekday)',
  moving_avg_7: 'Moving average, 7 days',
  moving_avg_28: 'Moving average, 28 days',
  lightgbm_tweedie: 'LightGBM (Tweedie)',
  lightgbm_l2: 'LightGBM (squared error)',
};
const isModel = (key) => key.startsWith('lightgbm');

function ForecastReport({ data }) {
  const report = data?.report || {};
  const scores = report.scores || {};
  const extra = report.extra || {};
  const keys = Object.keys(scores);
  const wape = (k) => scores[k]?.all_days?.wape;
  const best = (list) => list.filter((k) => Number.isFinite(wape(k))).sort((a, b) => wape(a) - wape(b))[0];
  const baseline = best(keys.filter((k) => !isModel(k)));
  const model = best(keys.filter(isModel));
  const reduction = baseline && model ? 1 - wape(model) / wape(baseline) : null;
  const horizons = Object.keys(scores[model]?.wape_by_horizon || {}).sort((a, b) => Number(a) - Number(b));
  const el = extra.elasticity;

  return (
    <>
      <StatStrip className="mb-6">
        <StatTile label="Best model · WAPE" value={pct(wape(model))} hint={`${FORECAST_LABELS[model] || model || '—'}; lower is better`} />
        <StatTile label="Best baseline · WAPE" value={pct(wape(baseline))} hint={`${FORECAST_LABELS[baseline] || baseline || '—'}; same rows`} />
        <StatTile tone="fresh" label="Relative error reduction" value={pct(reduction)} hint="1 − model WAPE ÷ baseline WAPE" />
        <StatTile label="Holdout rows" value={int(extra.holdout_rows)} hint={`${pct(extra.holdout_in_stock_share, 0)} fully in stock`} />
      </StatStrip>

      <p className="text-[13.5px] leading-relaxed text-muted-foreground">
        Public data: <span className="text-foreground">FreshRetailNet-50K</span> (CC BY 4.0), {int(extra.series)} store × SKU series of
        perishable sales. Trained on {int(extra.train_days)} days, scored on the next {int(extra.holdout_days)} days
        ({extra.holdout_start} to {extra.holdout_end}), a time-based holdout the model never saw.
      </p>

      <div className="mt-6 grid gap-8 lg:grid-cols-2">
        <div>
          <p className="eyebrow mb-3">WAPE by method · all holdout days</p>
          <Bars
            unitLabel="WAPE by method"
            format={(v) => pct(v)}
            rows={keys
              .filter((k) => Number.isFinite(wape(k)))
              .sort((a, b) => wape(a) - wape(b))
              .map((k) => ({ key: k, label: FORECAST_LABELS[k] || k, value: wape(k), highlight: k === model || k === baseline }))}
          />
        </div>
        {horizons.length > 0 && baseline && (
          <div>
            <p className="eyebrow mb-3">WAPE by days ahead · model vs best baseline</p>
            <table className="w-full text-left text-[12px]">
              <thead className="border-b border-foreground font-mono text-[10.5px] uppercase tracking-[0.1em] text-muted-foreground">
                <tr>
                  <th scope="col" className="py-1.5 font-medium">Method</th>
                  {horizons.map((h) => <th scope="col" key={h} className="py-1.5 text-right font-medium">h={h}</th>)}
                </tr>
              </thead>
              <tbody className="font-mono tabular-nums">
                {[model, baseline].map((k) => (
                  <tr key={k} className="border-t border-foreground/15">
                    <td className={`py-1.5 pr-2 font-sans ${k === model ? 'font-semibold text-foreground' : 'text-muted-foreground'}`}>{FORECAST_LABELS[k] || k}</td>
                    {horizons.map((h) => <td key={h} className="py-1.5 text-right">{fixed((scores[k]?.wape_by_horizon?.[h] ?? NaN) * 100)}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 text-[11.5px] text-muted-foreground">WAPE in %, by days after the forecast origin.</p>
          </div>
        )}
      </div>

      <Caveats items={[
        'One forecast origin and a 7-day horizon (the dataset’s design); not a rolling-origin backtest.',
        'Sales, not demand: stock-out days are censored. In-stock scores limit this but do not remove it.',
        'Planned discounts and activity flags are assumed known in advance.',
        el ? `Price elasticity implied by the discount field: ${fixed(el.elasticity, 2)} (95% CI ${fixed(el.ci95_low, 2)}–${fixed(el.ci95_high, 2)}, ${int(el.observations)} observations). Discounts were not randomised, so this is an association, not a causal estimate.` : null,
      ]} />
      <Source meta={data} />
    </>
  );
}

/* ------------------------------------------------------------------ */
/* Markdown policy simulation                                          */
/* ------------------------------------------------------------------ */

const POLICY_LABELS = {
  no_markdown: 'No markdown',
  late_clearance: '30% off, last 4 h',
  fixed_step: 'Fixed 15/30/50% steps',
  sigmoid_rule: 'Freshness rule (sigmoid)',
  dp_prior: 'Inventory-aware plan (DP, fixed prior)',
  dp_optimal: 'DP optimum (oracle)',
};
const POLICY_ORDER = Object.keys(POLICY_LABELS);

function regretTone(value) {
  if (!Number.isFinite(value)) return '';
  if (value < 1) return 'bg-fresh/15';
  if (value < 5) return 'bg-amber-400/20';
  if (value < 15) return 'bg-coral-500/20';
  return 'bg-coral-500/40';
}

function PolicyReport({ data }) {
  const report = data?.report || {};
  const summary = report.summary || {};
  const cells = summary.cells;
  const policies = POLICY_ORDER.filter((k) => summary[k]);
  const categories = Object.keys(report.categories || {});
  const [category, setCategory] = useState(null);
  const [gridPolicy, setGridPolicy] = useState('dp_prior');
  const activeCategory = category || categories[0];
  const cat = report.categories?.[activeCategory];
  const meta = cat?._meta;

  const grid = report.sensitivity || [];
  const elasticities = [...new Set(grid.map((c) => c.elasticity))].sort((a, b) => a - b);
  const loads = [...new Set(grid.map((c) => c.load_factor))].sort((a, b) => a - b);
  const cell = (e, l) => grid.find((c) => c.elasticity === e && c.load_factor === l)?.[gridPolicy];

  const plan = summary.dp_prior;
  const rule = summary.sigmoid_rule;

  return (
    <>
      <div className="mb-5 flex flex-wrap items-center gap-2">
        <Pill tone="amber">Simulation</Pill>
        <span className="text-[13px] text-muted-foreground">Assumed demand parameters. Not a measurement of real stores.</span>
      </div>

      <StatStrip className="mb-6">
        <StatTile tone="fresh" label="Plan · median regret" value={plan ? `${fixed(plan.regret_median)}%` : '—'} hint={plan ? `of batch value; max ${fixed(plan.regret_max)}%` : ''} />
        <StatTile tone="coral" label="Freshness rule · median regret" value={rule ? `${fixed(rule.regret_median)}%` : '—'} hint={rule ? `of batch value; max ${fixed(rule.regret_max)}%` : ''} />
        <StatTile label="Plan worse than no markdown" value={plan ? `${plan.cells_worse_than_no_markdown}/${cells}` : '—'} hint="Grid cells, significantly worse" />
        <StatTile label="Rule worse than no markdown" value={rule ? `${rule.cells_worse_than_no_markdown}/${cells}` : '—'} hint="Grid cells, significantly worse" />
      </StatStrip>

      <p className="text-[13.5px] leading-relaxed text-muted-foreground">
        Each policy prices the same simulated batches across a grid of {cells ?? '—'} demand scenarios (price elasticity × demand-to-stock ratio).
        <span className="text-foreground"> Regret</span> is the profit a policy leaves on the table against an oracle that knows true demand,
        as % of the batch’s retail value: 0 is optimal.
        {plan?.regret_max_when_elastic != null && ` Where elasticity ≥ 1 the inventory-aware plan stays at or below ${fixed(plan.regret_max_when_elastic)}% regret.`}
      </p>

      <div className="mt-6 grid gap-8 xl:grid-cols-2">
        <div>
          <p className="eyebrow mb-3">Median regret across the grid · % of batch value</p>
          <Bars
            unitLabel="Median regret by policy"
            format={(v) => `${fixed(v)}%`}
            rows={policies.map((k) => ({ key: k, label: POLICY_LABELS[k], value: summary[k].regret_median, highlight: k === 'dp_prior' || k === 'sigmoid_rule' }))}
          />
          <table className="mt-5 w-full text-left text-[12px]">
            <thead className="border-b border-foreground font-mono text-[10.5px] uppercase tracking-[0.1em] text-muted-foreground">
              <tr>
                <th scope="col" className="py-1.5 font-medium">Policy</th>
                <th scope="col" className="py-1.5 text-right font-medium">Regret min / med / max</th>
                <th scope="col" className="py-1.5 text-right font-medium">Max waste</th>
                <th scope="col" className="py-1.5 text-right font-medium">Worse than none</th>
              </tr>
            </thead>
            <tbody className="font-mono tabular-nums">
              {policies.map((k) => (
                <tr key={k} className="border-t border-foreground/15">
                  <td className="py-1.5 pr-2 font-sans">{POLICY_LABELS[k]}</td>
                  <td className="py-1.5 text-right">{fixed(summary[k].regret_min)} / {fixed(summary[k].regret_median)} / {fixed(summary[k].regret_max)}</td>
                  <td className="py-1.5 text-right">{fixed(summary[k].waste_max, 0)}%</td>
                  <td className="py-1.5 text-right">{summary[k].cells_worse_than_no_markdown} of {cells}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {grid.length > 0 && (
          <div>
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <p className="eyebrow">Regret by scenario · % of batch value</p>
              <label className="eyebrow flex items-center gap-1.5">
                Policy
                <select
                  value={gridPolicy}
                  onChange={(e) => setGridPolicy(e.target.value)}
                  className="h-8 border border-foreground/30 bg-background px-2 font-mono text-xs normal-case text-foreground outline-none focus:border-foreground"
                >
                  {policies.map((k) => <option key={k} value={k}>{POLICY_LABELS[k]}</option>)}
                </select>
              </label>
            </div>
            <table className="w-full table-fixed border border-foreground/20 text-center text-[12px]">
              <thead className="font-mono text-[10.5px] uppercase tracking-[0.08em] text-muted-foreground">
                <tr>
                  <th scope="col" className="border-b border-foreground/20 py-1.5 font-medium">Elasticity ↓ · load →</th>
                  {loads.map((l) => <th scope="col" key={l} className="border-b border-l border-foreground/20 py-1.5 font-medium">{l}</th>)}
                </tr>
              </thead>
              <tbody className="font-mono tabular-nums">
                {elasticities.map((e) => (
                  <tr key={e}>
                    <th scope="row" className="border-t border-foreground/15 py-2 font-mono font-medium text-muted-foreground">{e}</th>
                    {loads.map((l) => {
                      const c = cell(e, l);
                      const regret = c?.regret_pct_of_value?.mean;
                      return (
                        <td key={l} className={`border-l border-t border-foreground/15 py-2 ${regretTone(regret)}`}>
                          <span className="block font-semibold text-foreground">{fixed(regret)}</span>
                          <span className="block text-[10px] text-muted-foreground">{fixed(c?.waste_pct?.mean, 0)}% waste</span>
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 text-[11.5px] leading-relaxed text-muted-foreground">
              Load = expected full-price demand over the shelf life ÷ stock. Shading: under 1, under 5, under 15, 15 and over.
            </p>
          </div>
        )}
      </div>

      {categories.length > 0 && (
        <div className="mt-8 border-t border-foreground/15 pt-6">
          <div className="mb-3 flex flex-wrap items-center gap-1.5">
            <p className="eyebrow mr-2">Example batch</p>
            {categories.map((name) => (
              <button
                key={name}
                type="button"
                onClick={() => setCategory(name)}
                aria-pressed={activeCategory === name}
                className={`border px-2.5 py-1 font-mono text-[10.5px] uppercase tracking-[0.06em] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${activeCategory === name ? 'border-foreground bg-foreground text-background' : 'border-foreground/25 text-muted-foreground hover:border-foreground hover:text-foreground'}`}
              >
                {name}
              </button>
            ))}
          </div>
          {meta && (
            <p className="mb-3 font-mono text-[11px] text-muted-foreground">
              {meta.batch?.quantity} units at ₹{meta.batch?.base_price}, {meta.batch?.shelf_life_hours} h shelf life, load {meta.batch?.load_factor},
              elasticity {meta.market?.elasticity}; {int(meta.runs)} paired runs. ± is a 95% interval.
            </p>
          )}
          <div className="overflow-x-auto">
            <table className="w-full min-w-[620px] text-left text-[12px]">
              <thead className="border-b border-foreground font-mono text-[10.5px] uppercase tracking-[0.1em] text-muted-foreground">
                <tr>
                  <th scope="col" className="py-1.5 font-medium">Policy</th>
                  <th scope="col" className="py-1.5 text-right font-medium">Profit</th>
                  <th scope="col" className="py-1.5 text-right font-medium">Δ vs none</th>
                  <th scope="col" className="py-1.5 text-right font-medium">Waste</th>
                  <th scope="col" className="py-1.5 text-right font-medium">Avg discount sold</th>
                  <th scope="col" className="py-1.5 text-right font-medium">Regret</th>
                </tr>
              </thead>
              <tbody className="font-mono tabular-nums">
                {POLICY_ORDER.filter((k) => cat?.[k]).map((k) => {
                  const row = cat[k];
                  return (
                    <tr key={k} className="border-t border-foreground/15">
                      <td className="py-1.5 pr-2 font-sans">{POLICY_LABELS[k]}</td>
                      <td className="py-1.5 text-right">{formatRupees(row.profit?.mean)} ± {int(row.profit?.ci95)}</td>
                      <td className="py-1.5 text-right">{row.profit_delta_vs_no_markdown?.mean >= 0 ? '+' : '−'}{formatRupees(Math.abs(row.profit_delta_vs_no_markdown?.mean))}</td>
                      <td className="py-1.5 text-right">{fixed(row.waste_pct?.mean)}%</td>
                      <td className="py-1.5 text-right">{fixed(row.avg_discount_sold_pct?.mean)}%</td>
                      <td className="py-1.5 text-right">{fixed(row.regret_pct_of_value?.mean)}%</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <Caveats items={[
        'Every number in this section comes from a simulation with assumed demand. It shows how the policies behave under those assumptions, not what happens in a store.',
        'The plan’s weak spot is inelastic demand (elasticity 0.5), where discounts cannot create sales and its fixed prior over-discounts.',
        'Profit is after the sunk purchase cost (65% of price) and a disposal fee of 5% of price per wasted unit.',
      ]} />
      <Source meta={data} />
    </>
  );
}

/* ------------------------------------------------------------------ */
/* Load test                                                           */
/* ------------------------------------------------------------------ */

const SCENARIO_LABELS = {
  ingest_new: 'Order ingestion · new events',
  ingest_replay: 'Order ingestion · duplicate (replay)',
  decision_queue: 'Decision queue read',
};

function LoadReport({ data }) {
  const report = data?.report || {};
  const meta = report.meta || {};
  const args = report.args || {};
  const results = report.results || [];
  const scenarios = [...new Set(results.map((r) => r.scenario))];
  const single = (scenario) => results.filter((r) => r.scenario === scenario).sort((a, b) => a.concurrency - b.concurrency)[0];
  const queue = single('decision_queue');
  const ingest = single('ingest_new');
  // Log scale: latencies span four orders of magnitude.
  const maxLog = Math.log10(Math.max(...results.map((r) => r.p95_ms || 1), 10));
  const logWidth = (v) => `${Math.max(2, (Math.log10(Math.max(v, 1)) / maxLog) * 100)}%`;

  return (
    <>
      <div className="mb-5 flex flex-wrap items-center gap-2">
        <Pill tone="amber">Local load test</Pill>
        <span className="text-[13px] text-muted-foreground">One machine, load generator on the same machine, SQLite. Not production capacity.</span>
      </div>

      <StatStrip className="mb-6">
        <StatTile label="Queue read · p50" value={ms(queue?.p50_ms)} hint={queue ? `${queue.concurrency} client, ${int(queue.requests)} requests` : ''} />
        <StatTile label="Queue read · p95" value={ms(queue?.p95_ms)} hint={queue ? `${fixed(queue.throughput_rps, 0)} req/s` : ''} />
        <StatTile label="New order ingest · p50" value={ms(ingest?.p50_ms)} hint={ingest ? `${ingest.concurrency} client` : ''} />
        <StatTile label="New order ingest · p95" value={ms(ingest?.p95_ms)} hint={ingest ? `${fixed(ingest.throughput_rps, 0)} req/s` : ''} />
      </StatStrip>

      <p className="text-[13.5px] leading-relaxed text-muted-foreground">
        Closed-loop clients (each sends its next request when the last returns), {args.duration ?? '—'} s per step,
        {' '}{args.workers ?? '—'} uvicorn worker, measured {meta.date || '—'} on {meta.cores ?? '—'} logical cores ({meta.os || '—'}, Python {meta.python || '—'}).
      </p>

      <div className="mt-6 space-y-6">
        {scenarios.map((scenario) => (
          <div key={scenario}>
            <p className="eyebrow mb-2">{SCENARIO_LABELS[scenario] || scenario} · p50 and p95 by clients (log scale)</p>
            <div className="space-y-1.5">
              {results.filter((r) => r.scenario === scenario).sort((a, b) => a.concurrency - b.concurrency).map((r) => (
                <div key={r.concurrency} className="grid grid-cols-[4.5rem_minmax(0,1fr)_9rem] items-center gap-3 text-[12px]">
                  <span className="font-mono tabular-nums text-muted-foreground">{r.concurrency} client{r.concurrency === 1 ? '' : 's'}</span>
                  <span className="relative h-4 bg-foreground/[0.05]" aria-hidden>
                    <span className="absolute inset-y-0 left-0 bg-foreground/25" style={{ width: logWidth(r.p95_ms) }} />
                    <span className="absolute inset-y-0 left-0 bg-foreground" style={{ width: logWidth(r.p50_ms) }} />
                  </span>
                  <span className="text-right font-mono tabular-nums text-foreground">{ms(r.p50_ms)} <span className="text-muted-foreground">/ {ms(r.p95_ms)}</span></span>
                </div>
              ))}
            </div>
          </div>
        ))}
        <p className="flex items-center gap-4 font-mono text-[10.5px] uppercase tracking-[0.08em] text-muted-foreground">
          <span className="flex items-center gap-1.5"><span className="h-2.5 w-3 bg-foreground" /> p50</span>
          <span className="flex items-center gap-1.5"><span className="h-2.5 w-3 bg-foreground/25" /> p95</span>
        </p>
      </div>

      <div className="mt-6 overflow-x-auto">
        <table className="w-full min-w-[620px] text-left text-[12px]">
          <thead className="border-b border-foreground font-mono text-[10.5px] uppercase tracking-[0.1em] text-muted-foreground">
            <tr>
              <th scope="col" className="py-1.5 font-medium">Scenario</th>
              <th scope="col" className="py-1.5 text-right font-medium">Clients</th>
              <th scope="col" className="py-1.5 text-right font-medium">Requests</th>
              <th scope="col" className="py-1.5 text-right font-medium">Req/s</th>
              <th scope="col" className="py-1.5 text-right font-medium">p50</th>
              <th scope="col" className="py-1.5 text-right font-medium">p95</th>
              <th scope="col" className="py-1.5 text-right font-medium">p99</th>
              <th scope="col" className="py-1.5 text-right font-medium">Errors</th>
            </tr>
          </thead>
          <tbody className="font-mono tabular-nums">
            {results.map((r) => (
              <tr key={`${r.scenario}-${r.concurrency}`} className="border-t border-foreground/15">
                <td className="py-1.5 pr-2">{r.scenario}</td>
                <td className="py-1.5 text-right">{r.concurrency}</td>
                <td className="py-1.5 text-right">{int(r.requests)}</td>
                <td className="py-1.5 text-right">{fixed(r.throughput_rps, 0)}</td>
                <td className="py-1.5 text-right">{ms(r.p50_ms)}</td>
                <td className="py-1.5 text-right">{ms(r.p95_ms)}</td>
                <td className="py-1.5 text-right">{ms(r.p99_ms)}</td>
                <td className="py-1.5 text-right">{pct(r.error_rate, 2)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <Caveats items={[
        'Local load test on one machine; the load generator shares its CPU with the server.',
        'SQLite admits one writer at a time, so write throughput stops growing after a few clients. These rows are a regression floor, not a PostgreSQL capacity figure.',
        'The hosted demo runs on a free plan that sleeps when idle; its first request can take up to a minute and is not represented here.',
      ]} />
      <Source meta={data} />
    </>
  );
}

/* ------------------------------------------------------------------ */
/* Page                                                                */
/* ------------------------------------------------------------------ */

export default function BenchmarksPage() {
  const index = useQuery({ queryKey: ['evidence', 'index'], queryFn: api.getEvidenceIndex, staleTime: 10 * 60 * 1000 });
  const reports = useQueries({
    queries: REPORTS.map((name) => ({
      queryKey: ['evidence', name],
      queryFn: () => api.getEvidenceReport(name),
      staleTime: 10 * 60 * 1000,
      retry: (count, error) => error?.response?.status !== 404 && count < 1,
    })),
  });
  const impact = useQuery({ queryKey: ['decision-impact', 90], queryFn: () => api.getDecisionImpact(90), staleTime: 30000 });

  const questions = useMemo(
    () => Object.fromEntries((index.data?.reports || []).map((r) => [r.name, r.question])),
    [index.data],
  );
  const [forecast, policy, load] = reports;
  const refetchAll = () => { index.refetch(); reports.forEach((r) => r.refetch()); impact.refetch(); };
  const fetching = index.isFetching || reports.some((r) => r.isFetching);

  return (
    <div className="page-shell">
      <PageHeader
        index="03"
        eyebrow="Evidence · how the pricing is tested"
        title="Evidence"
        description="What has been measured so far, how, and against what. Each section is a report generated by a script in the repository and served unchanged."
        actions={(
          <Button variant="secondary" size="sm" onClick={refetchAll} disabled={fetching}>
            <RefreshCw size={14} className={fetching ? 'animate-spin' : ''} /> Reload
          </Button>
        )}
      />

      <div role="note" className="mb-8 flex gap-3 border border-foreground bg-card px-4 py-3.5 shadow-label-sm">
        <AlertTriangle size={18} className="mt-0.5 shrink-0 text-amber-600 dark:text-amber-300" aria-hidden />
        <p className="text-[13.5px] leading-relaxed text-foreground">
          <span className="font-semibold">No store has run Darkstori in production yet.</span>{' '}
          <span className="text-muted-foreground">
            These are offline, simulation and engineering results. Real waste reduction or profit uplift can only come from outcomes
            recorded through the decision loop, ideally from a controlled rollout.
          </span>
        </p>
      </div>

      <div className="space-y-6">
        <ReportFrame index="A" title="Demand forecast vs simple baselines" question={questions.demand_forecast} state={forecast}>
          <ForecastReport data={forecast.data} />
        </ReportFrame>

        <ReportFrame index="B" title="Markdown policies, simulated" question={questions.markdown_policy} state={policy}>
          <PolicyReport data={policy.data} />
        </ReportFrame>

        <ReportFrame index="C" title="API latency under load" question={questions.load_test} state={load}>
          <LoadReport data={load.data} />
        </ReportFrame>

        <Panel index="D" title="Recorded outcomes in this workspace · 90 days" description="Operator-reported results of applied markdowns. Observed, not a causal comparison; this is where field evidence will accumulate.">
          {impact.isLoading ? (
            <Skeleton className="h-16" />
          ) : impact.isError || !impact.data ? (
            <p className="text-sm text-muted-foreground">Recorded outcomes could not be loaded.</p>
          ) : !impact.data.completed_batches ? (
            <p className="text-sm text-muted-foreground">No batch outcomes have been reported yet. Outcomes are entered from the markdown queue after an applied markdown.</p>
          ) : (
            <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
              <div><dt className="eyebrow">Batches reported</dt><dd className="mt-1 font-sign text-3xl font-extrabold leading-none">{int(impact.data.completed_batches)}</dd></div>
              <div><dt className="eyebrow">Units wasted</dt><dd className="mt-1 font-sign text-3xl font-extrabold leading-none">{int(impact.data.wasted_units)}</dd></div>
              <div><dt className="eyebrow">Reported waste</dt><dd className="mt-1 font-sign text-3xl font-extrabold leading-none">{impact.data.reported_waste_pct == null ? '—' : `${impact.data.reported_waste_pct}%`}</dd></div>
              <div><dt className="eyebrow">Markdown sales</dt><dd className="mt-1 font-sign text-3xl font-extrabold leading-none">{formatRupees(impact.data.sold_revenue_inr)}</dd></div>
            </dl>
          )}
        </Panel>
      </div>
    </div>
  );
}
