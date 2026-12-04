import { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ClipboardCheck } from 'lucide-react';
import DecisionQueue from '../../components/DecisionQueue';
import StorePolicyPanel from './StorePolicyPanel';
import { api } from '../../services/api';

/**
 * Operator decision loop: near-expiry batches → recommended markdown →
 * apply / defer / dismiss → recorded outcome. Everything on this page is read
 * from and written to the database; nothing here is sample data.
 */
export default function DecisionsPage() {
  const { data: storesData, isLoading } = useQuery({
    queryKey: ['stores', 'decision-cities'],
    queryFn: () => api.getStores({ include_competitors: false }),
    staleTime: 5 * 60 * 1000,
  });

  const cities = useMemo(() => {
    const stores = Array.isArray(storesData) ? storesData : storesData?.stores || [];
    return [...new Set(stores.map((store) => store.city).filter(Boolean))].sort();
  }, [storesData]);

  const [city, setCity] = useState('');
  useEffect(() => {
    if (!city && cities.length) setCity(cities[0]);
  }, [city, cities]);

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-4 p-4 sm:p-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex items-start gap-3">
          <div className="grid h-10 w-10 place-items-center rounded-xl border border-white/10 bg-white/[0.04] text-white/80">
            <ClipboardCheck size={19} />
          </div>
          <div>
            <h1 className="text-lg font-semibold text-white">Markdown decisions</h1>
            <p className="mt-0.5 max-w-2xl text-xs leading-relaxed text-white/50">
              Batches within 24 hours of expiry, a suggested markdown from each store’s policy, and your decision.
              Applied price changes are queued to your catalog and every decision is kept for outcome reporting.
            </p>
          </div>
        </div>
        <label className="text-xs text-white/55">
          City
          <select
            value={city}
            onChange={(event) => setCity(event.target.value)}
            disabled={!cities.length}
            className="ml-2 min-h-9 rounded-lg border border-white/10 bg-black/30 px-2 text-sm text-white outline-none focus:border-white/30"
          >
            {cities.map((name) => <option key={name} value={name}>{name}</option>)}
          </select>
        </label>
      </header>

      {isLoading ? (
        <p className="text-sm text-white/55">Loading your stores…</p>
      ) : cities.length === 0 ? (
        <p className="rounded-xl border border-white/10 bg-white/[0.03] p-4 text-sm text-white/60">
          No stores in this workspace yet. Add a store and record inventory batches to see recommendations.
        </p>
      ) : (
        <>
          <StorePolicyPanel city={city} />
          <DecisionQueue city={city} />
        </>
      )}
    </div>
  );
}
