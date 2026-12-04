import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import { ArrowDown, ArrowUp, Check, Package, RefreshCw, AlertTriangle, UploadCloud, WifiOff, X } from 'lucide-react';
import { Button, EmptyState, PageHeader, Panel, Pill, Skeleton, StatStrip, StatTile } from '../../components/ui/page';
import { formatRupees } from '../../components/DecisionQueue';
import { useCity } from '../../context/CityContext';
import { api } from '../../services/api';

/**
 * Stock on hand per batch, and the ledger of movements behind each count.
 * Every figure is what the server recorded; nothing here is estimated.
 */

const SEGMENTS = 10;
const EASE = [0.2, 0.9, 0.1, 1];

const MOVEMENT_TONE = {
  RECEIVED: { tone: 'fresh', label: 'Received' },
  SOLD: { tone: 'ink', label: 'Sold' },
  WRITTEN_OFF: { tone: 'coral', label: 'Written off' },
  ADJUSTED: { tone: 'amber', label: 'Adjusted' },
};

const number = (value) => (value == null || !Number.isFinite(Number(value)) ? '—' : new Intl.NumberFormat('en-IN').format(Number(value)));
const price = (value) => (value == null || !Number.isFinite(Number(value)) ? '—' : `₹${new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 }).format(Number(value))}`);

// The API sends naive ISO timestamps. Ingestion records them in UTC, so a
// string without an offset is read as UTC before formatting in local time.
function parseTime(iso) {
  if (!iso) return null;
  const hasZone = /([zZ]|[+-]\d{2}:?\d{2})$/.test(iso);
  const date = new Date(hasZone ? iso : `${iso}Z`);
  return Number.isNaN(date.getTime()) ? null : date;
}

function formatTime(iso) {
  if (!iso) return '—';
  const date = parseTime(iso);
  if (!date) return '—';
  return date.toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false });
}

/** Same thresholds as the decision queue: ≤6 h act soon, ≤12 h today. */
function expiryTone(hours) {
  const value = Number(hours);
  if (!Number.isFinite(value)) return 'text-amber-700 dark:text-amber-300';
  if (value <= 6) return 'text-coral-600 dark:text-coral-400';
  if (value <= 12) return 'text-amber-700 dark:text-amber-300';
  if (value <= 24) return 'text-foreground';
  return 'text-muted-foreground';
}

function countdown(hours) {
  const value = Number(hours);
  if (hours == null || !Number.isFinite(value)) return 'Not recorded';
  if (value <= 0) return 'Expired';
  const total = Math.round(value * 60);
  const days = Math.floor(total / 1440);
  const h = Math.floor((total % 1440) / 60);
  const m = total % 60;
  if (days > 0) return `${days}d ${h}h`;
  return h > 0 ? `${h}h ${String(m).padStart(2, '0')}m` : `${m}m`;
}

function Freshness({ score }) {
  if (score == null) return <span className="font-mono text-[10.5px] uppercase tracking-[0.08em] text-amber-700 dark:text-amber-300">Not measured</span>;
  const pct = Math.round(score * 100);
  const filled = Math.round(pct / (100 / SEGMENTS));
  const color = pct < 35 ? 'bg-coral-500' : pct < 60 ? 'bg-amber-400' : 'bg-fresh';
  return (
    <span className="inline-flex items-center gap-2" role="img" aria-label={`Freshness ${pct}%`}>
      <span className="flex gap-[2px]">
        {Array.from({ length: SEGMENTS }, (_, i) => (
          <span key={i} className={`h-2.5 w-1.5 ${i < filled ? color : 'bg-foreground/10'}`} />
        ))}
      </span>
      <span className="w-8 font-mono text-[11px] tabular-nums text-foreground">{pct}%</span>
    </span>
  );
}

function LedgerMark({ batch, long = false }) {
  if (batch.in_sync) {
    return (
      <span className="inline-flex items-center gap-1 font-mono text-[10.5px] uppercase tracking-[0.08em] text-fresh" title="On-hand count equals the sum of recorded movements">
        <Check size={12} strokeWidth={2.25} aria-hidden /> Ledger
      </span>
    );
  }
  const why = batch.ledger_quantity == null
    ? 'No movements recorded for this batch'
    : `Ledger sums to ${batch.ledger_quantity}, count says ${batch.quantity}`;
  return (
    <span className="inline-flex items-center gap-1 font-mono text-[10.5px] uppercase tracking-[0.08em] text-amber-700 dark:text-amber-300" title={why}>
      <AlertTriangle size={12} aria-hidden /> {long ? why : 'Mismatch'}
    </span>
  );
}

const selectClass = 'h-9 border border-foreground/30 bg-background px-2.5 font-mono text-[11px] uppercase tracking-[0.08em] text-foreground outline-none transition-colors hover:border-foreground focus:border-foreground';

function SortHeader({ label, field, sort, onSort, align = 'left' }) {
  const active = sort.field === field;
  const Arrow = sort.dir === 'asc' ? ArrowUp : ArrowDown;
  return (
    <th scope="col" aria-sort={active ? (sort.dir === 'asc' ? 'ascending' : 'descending') : 'none'} className={`px-3 py-2.5 font-medium ${align === 'right' ? 'text-right' : ''}`}>
      <button
        type="button"
        onClick={() => onSort(field)}
        className={`inline-flex items-center gap-1 uppercase tracking-[0.1em] transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${active ? 'text-foreground' : ''}`}
      >
        {label}
        {active && <Arrow size={11} aria-hidden />}
      </button>
    </th>
  );
}

const SORTERS = {
  expiry: (b) => (Number.isFinite(Number(b.hours_to_expiry)) ? Number(b.hours_to_expiry) : Infinity),
  quantity: (b) => Number(b.quantity) || 0,
  value: (b) => (Number(b.quantity) || 0) * (Number(b.current_price) || 0),
};

/** The movement ledger for one batch, printed like a till receipt. */
function MovementSheet({ batchId, preview, onClose }) {
  const reduce = useReducedMotion();
  const closeRef = useRef(null);
  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['stock', 'movements', batchId],
    queryFn: () => api.getStockMovements(batchId),
    enabled: batchId != null,
    staleTime: 15000,
  });

  useEffect(() => {
    const onKey = (event) => { if (event.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    closeRef.current?.focus();
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const batch = data?.batch || preview;
  const movements = data?.movements || [];

  return (
    <>
      <motion.div
        className="fixed inset-0 z-[60] bg-ink-950/30"
        initial={reduce ? false : { opacity: 0 }}
        animate={{ opacity: 1 }}
        exit={reduce ? undefined : { opacity: 0 }}
        transition={{ duration: 0.12 }}
        onClick={onClose}
        aria-hidden
      />
      <motion.aside
        role="dialog"
        aria-modal="true"
        aria-labelledby="movement-sheet-title"
        className="fixed inset-y-0 right-0 z-[61] flex w-full max-w-[460px] flex-col border-l border-foreground bg-background text-foreground shadow-label"
        initial={reduce ? false : { x: 24, opacity: 0 }}
        animate={{ x: 0, opacity: 1 }}
        exit={reduce ? undefined : { x: 24, opacity: 0 }}
        transition={{ duration: 0.15, ease: EASE }}
      >
        <div className="flex items-start justify-between gap-3 border-b border-foreground px-5 py-4">
          <div className="min-w-0">
            <p className="eyebrow truncate">{[batch?.store_name, batch?.category].filter(Boolean).join(' · ') || 'Batch'}</p>
            <h2 id="movement-sheet-title" className="mt-1 font-sign text-3xl font-extrabold uppercase leading-none">{batch?.product_name || 'Batch'}</h2>
            {batch?.batch_code && <p className="mt-1.5 truncate font-mono text-[11px] text-muted-foreground">Batch {batch.batch_code}</p>}
          </div>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            aria-label="Close movement ledger"
            className="grid h-8 w-8 shrink-0 place-items-center text-muted-foreground transition-colors hover:bg-foreground/[0.06] hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <X size={16} />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-5 py-5">
          {batch && (
            <dl className="grid grid-cols-3 border border-foreground/20 bg-card">
              <div className="px-3 py-2.5"><dt className="eyebrow">On hand</dt><dd className="mt-1 font-sign text-2xl font-extrabold leading-none tabular-nums">{number(batch.quantity)}</dd></div>
              <div className="border-l border-foreground/15 px-3 py-2.5"><dt className="eyebrow">Shelf price</dt><dd className="mt-1 font-sign text-2xl font-extrabold leading-none tabular-nums">{price(batch.current_price)}</dd></div>
              <div className="border-l border-foreground/15 px-3 py-2.5"><dt className="eyebrow">Expires</dt><dd className={`mt-1 font-sign text-2xl font-extrabold leading-none tabular-nums ${expiryTone(batch.hours_to_expiry)}`}>{countdown(batch.hours_to_expiry)}</dd></div>
            </dl>
          )}

          <div className="mt-5 border border-dashed border-foreground/35 bg-background px-4 py-3.5 font-mono text-[11.5px] leading-relaxed">
            <p className="eyebrow border-b border-dashed border-foreground/25 pb-2 text-center">Movement ledger · newest first</p>
            {isLoading ? (
              <div className="mt-3 space-y-2">{[0, 1, 2, 3].map((k) => <Skeleton key={k} className="h-9" />)}</div>
            ) : isError ? (
              <div className="py-6 text-center">
                <p className="text-coral-700 dark:text-coral-300">
                  {error?.response?.status === 404 ? 'This batch is not in your workspace, or the stock ledger is not available on this server.' : 'The ledger could not be loaded.'}
                </p>
                <Button size="sm" className="mt-3" onClick={() => refetch()}>Try again</Button>
              </div>
            ) : movements.length === 0 ? (
              <p className="py-6 text-center text-muted-foreground">No movements recorded for this batch. Its count predates the ledger or was set outside the ingestion path.</p>
            ) : (
              <ol className="mt-1 divide-y divide-dashed divide-foreground/20">
                {movements.map((move) => {
                  const kind = MOVEMENT_TONE[move.type] || { tone: 'ink', label: move.type };
                  const qty = Number(move.quantity) || 0;
                  const late = move.recorded_at && move.occurred_at
                    && Math.abs(parseTime(move.recorded_at) - parseTime(move.occurred_at)) > 5 * 60 * 1000;
                  return (
                    <li key={move.id} className="py-2.5">
                      <div className="flex items-baseline gap-2">
                        <Pill tone={kind.tone} className="!px-2 !py-0 !text-[9.5px]">{kind.label}</Pill>
                        <span aria-hidden className="min-w-[1rem] flex-1 translate-y-[-3px] border-b border-dotted border-foreground/30" />
                        <span className={`text-[13px] font-semibold tabular-nums ${qty < 0 ? 'text-foreground' : 'text-fresh'}`}>
                          {qty > 0 ? `+${qty}` : qty < 0 ? `−${Math.abs(qty)}` : '0'}
                        </span>
                        <span className="w-14 text-right tabular-nums text-muted-foreground" title="Balance after this movement">= {number(move.balance_after)}</span>
                      </div>
                      <div className="mt-1 flex flex-wrap items-baseline justify-between gap-x-3 text-[10.5px] text-muted-foreground">
                        <span className="tabular-nums">{formatTime(move.occurred_at)}{late ? ` · recorded ${formatTime(move.recorded_at)}` : ''}</span>
                        <span className="truncate">
                          {move.unit_price != null && <span className="tabular-nums">{price(move.unit_price)}/unit · </span>}
                          {move.source || 'source not recorded'}
                        </span>
                      </div>
                    </li>
                  );
                })}
              </ol>
            )}
            {batch && !isLoading && !isError && (
              <div className="mt-2 border-t border-dashed border-foreground/25 pt-2.5">
                <div className="flex items-baseline gap-2">
                  <span className="uppercase tracking-[0.06em] text-muted-foreground">Ledger balance</span>
                  <span aria-hidden className="flex-1 translate-y-[-3px] border-b border-dotted border-foreground/35" />
                  <span className="tabular-nums">{batch.ledger_quantity == null ? '—' : number(batch.ledger_quantity)}</span>
                </div>
                <div className="flex items-baseline gap-2">
                  <span className="uppercase tracking-[0.06em] text-muted-foreground">On-hand count</span>
                  <span aria-hidden className="flex-1 translate-y-[-3px] border-b border-dotted border-foreground/35" />
                  <span className="tabular-nums">{number(batch.quantity)}</span>
                </div>
                <p className="mt-2 text-center"><LedgerMark batch={batch} long /></p>
              </div>
            )}
          </div>
        </div>
      </motion.aside>
    </>
  );
}

export default function StockPage() {
  const { selectedCity: city } = useCity();
  const [store, setStore] = useState('');
  const [category, setCategory] = useState('');
  const [sort, setSort] = useState({ field: 'expiry', dir: 'asc' });
  const [openBatch, setOpenBatch] = useState(null);

  const { data, isLoading, isError, error, refetch, isFetching } = useQuery({
    queryKey: ['stock', city],
    queryFn: () => api.getStock(city),
    enabled: Boolean(city),
    staleTime: 30000,
    refetchInterval: 120000,
  });

  useEffect(() => { setStore(''); setCategory(''); }, [city]);

  const batches = useMemo(() => data?.batches || [], [data]);
  const summary = data?.summary;
  const stores = useMemo(() => [...new Set(batches.map((b) => b.store_name).filter(Boolean))].sort(), [batches]);
  const categories = useMemo(() => [...new Set(batches.map((b) => b.category).filter(Boolean))].sort(), [batches]);

  const rows = useMemo(() => {
    const key = SORTERS[sort.field] || SORTERS.expiry;
    const sign = sort.dir === 'asc' ? 1 : -1;
    return batches
      .filter((b) => (!store || b.store_name === store) && (!category || b.category === category))
      .sort((a, b) => (key(a) - key(b)) * sign || String(a.product_name).localeCompare(String(b.product_name)));
  }, [batches, store, category, sort]);

  const onSort = (field) => setSort((prev) => (prev.field === field
    ? { field, dir: prev.dir === 'asc' ? 'desc' : 'asc' }
    : { field, dir: field === 'expiry' ? 'asc' : 'desc' }));

  const closeSheet = useCallback(() => setOpenBatch(null), []);
  const openImporter = () => window.dispatchEvent(new CustomEvent('darkstori:open-importer'));
  const notAvailable = isError && error?.response?.status === 404;

  return (
    <div className="page-shell">
      <PageHeader
        index="02"
        eyebrow={`Stock${city ? ` · ${city}` : ''}`}
        title="Stock on hand"
        description="Every batch with units on hand, soonest expiry first. Open a batch to see each recorded movement behind its count: received, sold, written off, adjusted."
        actions={(
          <>
            <Button variant="secondary" size="sm" onClick={openImporter}><UploadCloud size={14} /> Import CSV</Button>
            <Button variant="secondary" size="sm" onClick={() => refetch()} disabled={isFetching} aria-label="Refresh stock">
              <RefreshCw size={14} className={isFetching ? 'animate-spin' : ''} /> Refresh
            </Button>
          </>
        )}
      />

      {isLoading ? (
        <>
          <div className="sheet mb-8 grid grid-cols-2 lg:grid-cols-4">{[0, 1, 2, 3].map((k) => <Skeleton key={k} className="m-4 h-20" />)}</div>
          <div className="sheet space-y-2 p-4">{[0, 1, 2, 3, 4, 5].map((k) => <Skeleton key={k} className="h-10" />)}</div>
        </>
      ) : isError ? (
        <Panel>
          <EmptyState
            icon={WifiOff}
            tone="coral"
            title={notAvailable ? 'Stock ledger not on this server yet' : 'Stock could not be loaded'}
            action={<Button onClick={() => refetch()}>Try again</Button>}
          >
            {notAvailable
              ? 'This server does not serve /api/v1/stock. Update the backend, then try again.'
              : 'The stock list needs Darkstori’s API. No sample stock is shown in its place.'}
          </EmptyState>
        </Panel>
      ) : (
        <>
          <StatStrip className="mb-8">
            <StatTile label="Batches on hand" value={number(summary?.batches)} hint={`${number(summary?.units)} units`} />
            <StatTile label="Stock value" value={formatRupees(summary?.value)} hint="Units × current shelf price" />
            <StatTile tone="coral" label="Expiring ≤ 24 h" value={number(summary?.expiring_24h)} hint="These reach tonight’s queue" />
            <StatTile
              tone={summary?.out_of_sync ? 'amber' : 'fresh'}
              label="Ledger mismatches"
              value={number(summary?.out_of_sync)}
              hint="Count ≠ sum of recorded movements"
            />
          </StatStrip>

          <Panel
            padded={false}
            index="A"
            title={(
              <span className="flex items-center gap-2">
                Batches
                <Pill tone="ink"><span className="tabular-nums">{rows.length}</span>{rows.length !== batches.length ? ` of ${batches.length}` : ''}</Pill>
              </span>
            )}
            description="Click a batch for its movement ledger."
            actions={batches.length > 0 && (
              <div className="flex flex-wrap items-center gap-2">
                <label className="sr-only" htmlFor="stock-store">Store</label>
                <select id="stock-store" value={store} onChange={(e) => setStore(e.target.value)} className={selectClass}>
                  <option value="">All stores</option>
                  {stores.map((name) => <option key={name} value={name}>{name}</option>)}
                </select>
                <label className="sr-only" htmlFor="stock-category">Category</label>
                <select id="stock-category" value={category} onChange={(e) => setCategory(e.target.value)} className={selectClass}>
                  <option value="">All categories</option>
                  {categories.map((name) => <option key={name} value={name}>{name}</option>)}
                </select>
              </div>
            )}
          >
            {batches.length === 0 ? (
              <EmptyState
                icon={Package}
                title={`No stock recorded${city ? ` in ${city}` : ''}`}
                action={<Button variant="primary" onClick={openImporter}><UploadCloud size={14} /> Import a CSV</Button>}
              >
                Stock gets in two ways: Import in the top bar takes a CSV of batches with expiry dates, or your WMS/POS
                posts snapshots to <span className="font-mono text-[12px] text-foreground">/api/v1/ingestion/inventory/batches</span>.
                Each change is written to the ledger as it arrives.
              </EmptyState>
            ) : rows.length === 0 ? (
              <p className="px-5 py-10 text-center text-sm text-muted-foreground">No batches match these filters.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[860px] text-left text-[13px]">
                  <thead className="border-b border-foreground font-mono text-[10.5px] uppercase tracking-[0.1em] text-muted-foreground">
                    <tr>
                      <th scope="col" className="px-3 py-2.5 pl-5 font-medium">Product</th>
                      <th scope="col" className="px-3 py-2.5 font-medium">Store</th>
                      <SortHeader label="Units" field="quantity" sort={sort} onSort={onSort} align="right" />
                      <th scope="col" className="px-3 py-2.5 text-right font-medium">Price</th>
                      <SortHeader label="Value" field="value" sort={sort} onSort={onSort} align="right" />
                      <SortHeader label="Expires in" field="expiry" sort={sort} onSort={onSort} />
                      <th scope="col" className="px-3 py-2.5 font-medium">Freshness</th>
                      <th scope="col" className="px-3 py-2.5 pr-5 font-medium">Ledger</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-foreground/10">
                    {rows.map((b) => {
                      const markedDown = Number(b.current_price) < Number(b.base_price) - 0.009;
                      const active = openBatch?.id === b.id;
                      return (
                        <tr
                          key={b.id}
                          tabIndex={0}
                          aria-label={`${b.product_name}, ${b.quantity} units. Open movement ledger`}
                          onClick={() => setOpenBatch(b)}
                          onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setOpenBatch(b); } }}
                          className={`cursor-pointer transition-colors hover:bg-foreground/[0.035] focus-visible:bg-foreground/[0.05] focus-visible:outline-none ${active ? 'bg-foreground/[0.05]' : ''}`}
                        >
                          <td className="relative px-3 py-2.5 pl-5">
                            {active && <span aria-hidden className="absolute inset-y-1 left-0 w-1 bg-sticker-400" />}
                            <span className="block max-w-[240px] truncate font-medium text-foreground">{b.product_name}</span>
                            <span className="block max-w-[240px] truncate font-mono text-[10.5px] text-muted-foreground">{[b.category, b.batch_code].filter(Boolean).join(' · ')}</span>
                          </td>
                          <td className="max-w-[160px] truncate px-3 py-2.5 text-muted-foreground">{b.store_name}</td>
                          <td className="px-3 py-2.5 text-right font-mono tabular-nums text-foreground">{number(b.quantity)}</td>
                          <td className="px-3 py-2.5 text-right font-mono tabular-nums">
                            {markedDown ? (
                              <span className="inline-flex items-baseline gap-1.5">
                                <s className="text-[11px] text-muted-foreground decoration-coral-500">{price(b.base_price)}</s>
                                <span className="bg-sticker-400 px-1 font-semibold text-ink-950">{price(b.current_price)}</span>
                              </span>
                            ) : <span className="text-foreground">{price(b.current_price)}</span>}
                          </td>
                          <td className="px-3 py-2.5 text-right font-mono tabular-nums text-muted-foreground">{formatRupees((Number(b.quantity) || 0) * (Number(b.current_price) || 0))}</td>
                          <td className={`px-3 py-2.5 font-mono text-[12px] font-semibold uppercase tracking-[0.06em] tabular-nums ${expiryTone(b.hours_to_expiry)}`}>
                            {countdown(b.hours_to_expiry)}
                          </td>
                          <td className="px-3 py-2.5"><Freshness score={b.freshness_score} /></td>
                          <td className="px-3 py-2.5 pr-5"><LedgerMark batch={b} /></td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>
          {batches.length > 0 && (
            <p className="mt-4 font-mono text-[10.5px] uppercase leading-relaxed tracking-[0.08em] text-muted-foreground">
              Counts and movements as recorded by imports and the ingestion API. A mismatch means the batch’s count and the sum of its ledger entries differ, usually because the batch predates the ledger.
            </p>
          )}
        </>
      )}

      <AnimatePresence>
        {openBatch && (
          <MovementSheet key={openBatch.id} batchId={openBatch.id} preview={openBatch} onClose={closeSheet} />
        )}
      </AnimatePresence>
    </div>
  );
}
