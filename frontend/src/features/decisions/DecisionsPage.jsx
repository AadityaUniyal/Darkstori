import { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import { ChevronDown, Store } from 'lucide-react';
import DecisionQueue, { PolicySimulation, formatRupees } from '../../components/DecisionQueue';
import StorePolicyPanel from './StorePolicyPanel';
import PolicyEvaluation from './PolicyEvaluation';
import { Button, EmptyState, PageHeader, Panel, Skeleton, StatStrip, StatTile } from '../../components/ui/page';
import { useAuth } from '../../context/AuthContext';
import { api } from '../../services/api';

function greeting() {
  const hour = new Date().getHours();
  if (hour < 5) return 'Night shift';
  if (hour < 12) return 'Good morning';
  if (hour < 17) return 'Good afternoon';
  return 'Good evening';
}

/**
 * The operator decision loop: near-expiry batches → suggested markdown →
 * apply or dismiss → recorded outcome. Everything here is read from and
 * written to the database; nothing on this page is sample data.
 */
export default function DecisionsPage() {
  const { user } = useAuth();
  const reduce = useReducedMotion();
  const [showSimulation, setShowSimulation] = useState(false);
  const { data: storesData, isLoading } = useQuery({
    queryKey: ['stores', 'decision-cities'],
    queryFn: () => api.getStores(),
    staleTime: 5 * 60 * 1000,
  });

  const cities = useMemo(() => {
    const stores = Array.isArray(storesData) ? storesData : storesData?.stores || [];
    return [...new Set(stores.map((store) => store.city).filter(Boolean))].sort();
  }, [storesData]);

  const [city, setCity] = useState('');
  useEffect(() => {
    if (!city && cities.length) setCity(cities.includes('Bangalore') ? 'Bangalore' : cities[0]);
  }, [city, cities]);

  // Same query keys as the queue and impact panels, so these share their cache.
  const { data: queue } = useQuery({
    queryKey: ['decision-queue', city],
    queryFn: () => api.getDecisionQueue(city),
    enabled: Boolean(city),
    staleTime: 30000,
  });
  const { data: impact } = useQuery({
    queryKey: ['decision-impact', 90],
    queryFn: () => api.getDecisionImpact(90),
    staleTime: 30000,
  });

  const open = queue?.recommendations || [];
  const awaitingDecision = open.filter((item) => !item.needs_outcome);
  const atRisk = awaitingDecision.reduce((sum, item) => sum + (Number(item.inventory_value_inr) || 0), 0);
  const actSoon = awaitingDecision.filter((item) => item.priority === 'critical').length;
  const outcomesDue = open.length - awaitingDecision.length;
  const name = user?.full_name?.split(' ')[0] || user?.email?.split('@')[0] || 'there';

  return (
    <div className="page-shell">
      <PageHeader
        index="01"
        eyebrow={`${greeting()}, ${name}`}
        title="Tonight’s markdowns"
        description="Batches inside 24 hours of expiry, a suggested price from each store’s policy, and your call. Applied prices go to your catalog; every decision is kept so outcomes can be measured."
        actions={cities.length > 1 && (
          <div className="flex border border-foreground bg-card" role="tablist" aria-label="City">
            {cities.map((name_) => (
              <button
                key={name_}
                type="button"
                role="tab"
                aria-selected={city === name_}
                onClick={() => setCity(name_)}
                className={`relative px-3.5 py-2 font-mono text-[11.5px] font-medium uppercase tracking-[0.1em] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring [&:not(:first-child)]:border-l [&:not(:first-child)]:border-foreground/20 ${city === name_ ? 'text-ink-950' : 'text-muted-foreground hover:text-foreground'}`}
              >
                {city === name_ && (
                  <motion.span
                    layoutId="city-tab"
                    className="absolute inset-0 bg-sticker-400"
                    transition={reduce ? { duration: 0 } : { duration: 0.25, ease: [0.2, 0.9, 0.1, 1] }}
                  />
                )}
                <span className="relative">{name_}</span>
              </button>
            ))}
          </div>
        )}
      />

      {isLoading ? (
        <div className="sheet grid grid-cols-2 lg:grid-cols-4">{[0, 1, 2, 3].map((k) => <Skeleton key={k} className="m-4 h-20" />)}</div>
      ) : cities.length === 0 ? (
        <Panel>
          <EmptyState icon={Store} title="No stores in this workspace yet">
            Add a store and record inventory batches (Import in the top bar takes a CSV) to start getting markdown suggestions.
          </EmptyState>
        </Panel>
      ) : (
        <>
          <StatStrip className="mb-8">
            <StatTile index={0} tone="coral" label="Act soon" value={actSoon} hint={`${awaitingDecision.length} awaiting a decision`} />
            <StatTile index={1} accent label="Stock value at risk" value={formatRupees(atRisk)} hint="Near-expiry batches in the queue" />
            <StatTile index={2} tone="fresh" label="Outcomes to report" value={outcomesDue} hint="Applied markdowns awaiting results" />
            <StatTile
              index={3}
              label="Reported waste · 90d"
              value={impact?.reported_waste_pct == null ? '—' : `${impact.reported_waste_pct}%`}
              hint={impact ? `${impact.completed_batches} batches reported` : 'No outcomes yet'}
            />
          </StatStrip>

          <div className="grid grid-cols-[minmax(0,1fr)] gap-6 xl:grid-cols-[minmax(0,1fr)_380px]">
            <DecisionQueue city={city} />
            <div className="space-y-6">
              <StorePolicyPanel city={city} />
              {impact && (
                <Panel index="C" title="Reported outcomes · 90 days" description="Operator-reported results of applied markdowns. Observed, not a causal comparison.">
                  <dl className="grid grid-cols-2 gap-x-4 gap-y-4">
                    <div><dt className="eyebrow">Batches reported</dt><dd className="mt-1 font-sign text-3xl font-extrabold leading-none text-foreground">{impact.completed_batches}</dd></div>
                    <div><dt className="eyebrow">Units wasted</dt><dd className="mt-1 font-sign text-3xl font-extrabold leading-none text-foreground">{impact.wasted_units}</dd></div>
                    <div className="col-span-2 border-t border-foreground/15 pt-4"><dt className="eyebrow">Markdown sales reported</dt><dd className="mt-1 font-sign text-3xl font-extrabold leading-none text-fresh">{formatRupees(impact.sold_revenue_inr)}</dd></div>
                  </dl>
                </Panel>
              )}
              <Panel
                index="D"
                title="Policy simulation"
                description="How each policy does on generated batches under demand assumptions you choose."
              >
                <AnimatePresence initial={false}>
                  {showSimulation ? (
                    <motion.div
                      key="sim"
                      initial={reduce ? { opacity: 0 } : { opacity: 0, height: 0 }}
                      animate={{ opacity: 1, height: 'auto' }}
                      exit={reduce ? { opacity: 0 } : { opacity: 0, height: 0 }}
                      transition={{ duration: 0.25, ease: [0.2, 0.9, 0.1, 1] }}
                      className="overflow-hidden"
                    >
                      <PolicySimulation />
                    </motion.div>
                  ) : (
                    <p className="text-xs text-muted-foreground">Compare no markdown, fixed steps, the freshness rule and the inventory-aware plan.</p>
                  )}
                </AnimatePresence>
                <Button
                  variant="secondary"
                  size="sm"
                  className="mt-4 w-full"
                  onClick={() => setShowSimulation((v) => !v)}
                  aria-expanded={showSimulation}
                >
                  {showSimulation ? 'Hide simulation' : 'Run the simulation'}
                  <ChevronDown size={14} className={`transition-transform duration-150 ${showSimulation ? 'rotate-180' : ''}`} />
                </Button>
              </Panel>
              <PolicyEvaluation />
            </div>
          </div>
        </>
      )}
    </div>
  );
}
