import { useState, useEffect } from 'react';
import { motion } from 'framer-motion';
import {
  Cpu,
  Database,
  Gauge,
  RefreshCw,
  Layers,
  Compass,
  Play,
  Terminal,
  AlertTriangle,
} from 'lucide-react';
import { getBenchmarksSummary, runBenchmarksStressTest, api } from '../../services/api';
import { toast } from 'sonner';
import { floorAudio } from '../../utils/floorAudio';

// Every number on this page comes from the API response for this request.
// A missing value renders as an em dash; nothing falls back to a typed-in figure.
const show = (value, suffix = '') =>
  value === null || value === undefined ? '—' : `${value}${suffix}`;

function MetricCard({ label, icon: Icon, value, caption }) {
  return (
    <div className="p-5 rounded-2xl bg-zinc-950/80 border border-zinc-800/80 space-y-2">
      <div className="flex items-center justify-between text-xs text-zinc-400 font-mono">
        <span>{label}</span>
        <Icon size={15} className="text-zinc-400" />
      </div>
      <div className="text-2xl font-black font-mono text-zinc-100">{value}</div>
      <div className="text-[11px] text-zinc-500 font-mono">{caption}</div>
    </div>
  );
}

export default function BenchmarksPage() {
  const [loading, setLoading] = useState(true);
  const [summary, setSummary] = useState(null);
  const [summaryError, setSummaryError] = useState(null);
  const [ml, setMl] = useState(null);
  const [mlState, setMlState] = useState('loading'); // loading | ready | unavailable
  const [stressTesting, setStressTesting] = useState(false);
  const [stressResults, setStressResults] = useState(null);
  const [stressSize, setStressSize] = useState(250);

  const fetchSummary = async () => {
    setLoading(true);
    setSummaryError(null);
    try {
      setSummary(await getBenchmarksSummary());
    } catch {
      setSummary(null);
      setSummaryError('Engine timings could not be loaded.');
    } finally {
      setLoading(false);
    }
  };

  const fetchMl = async (forceRefresh = false) => {
    setMlState('loading');
    try {
      setMl(await api.getMlBenchmark(forceRefresh));
      setMlState('ready');
    } catch {
      setMl(null);
      setMlState('unavailable');
    }
  };

  useEffect(() => {
    fetchSummary();
    fetchMl();
  }, []);

  const handleRunStressTest = async () => {
    setStressTesting(true);
    floorAudio.click();
    try {
      const res = await runBenchmarksStressTest(stressSize);
      setStressResults(res);
      floorAudio.playSuccessPick();
      toast.success(`Measured ${res.iterations_evaluated} iterations`);
    } catch {
      floorAudio.playErrorMismatch();
      toast.error('Micro-benchmark failed');
    } finally {
      setStressTesting(false);
    }
  };

  const b = summary?.benchmarks ?? {};
  const db = b.database_round_trip;
  const slot = b.slotting_simulated_annealing;
  const rider = b.rider_intercept_geometry;
  const scores = ml?.model_benchmarks ?? {};

  return (
    <div className="darkstor-feature-page p-4 sm:p-6 max-w-7xl mx-auto space-y-6 sm:space-y-8">
      <div className="p-6 rounded-2xl bg-zinc-950/80 border border-zinc-800">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-3 mb-2">
              <span className="p-2 rounded-lg bg-amber-500/10 text-amber-400 border border-amber-500/20">
                <Gauge className="w-5 h-5" />
              </span>
              <span className="text-xs font-bold uppercase tracking-widest text-amber-400 font-mono">
                Engine timings
              </span>
            </div>
            <h1 className="text-2xl sm:text-3xl font-extrabold text-white tracking-tight">
              Algorithm and infrastructure timings
            </h1>
            <p className="text-sm text-zinc-400 max-w-3xl mt-1 leading-relaxed">
              Single-process timings of each engine on fixed sample inputs, measured on the API server for this
              request. They are useful for spotting regressions; they are not load-test or production latency.
            </p>
          </div>
          <button
            onClick={() => { floorAudio.click(); fetchSummary(); }}
            disabled={loading}
            className="px-4 py-2 rounded-xl text-xs font-bold bg-zinc-900 hover:bg-zinc-800 text-zinc-200 border border-zinc-800 flex items-center gap-2 cursor-pointer disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            <span>Re-measure</span>
          </button>
        </div>
      </div>

      {summaryError && (
        <div role="alert" className="p-4 rounded-xl border border-rose-500/30 bg-rose-500/10 text-rose-300 text-sm flex items-center gap-2">
          <AlertTriangle size={16} /> {summaryError}
        </div>
      )}

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <MetricCard
          label="DATABASE ROUND TRIP"
          icon={Database}
          value={show(db?.latency_ms, ' ms')}
          caption={db ? `${db.query} on ${db.dialect}` : 'not measured'}
        />
        <MetricCard
          label="SLOTTING (SIMULATED ANNEALING)"
          icon={Layers}
          value={show(slot?.execution_time_ms, ' ms')}
          caption={slot ? `${slot.iterations} iterations · walk −${show(slot.transit_reduction_pct, '%')}` : 'not measured'}
        />
        <MetricCard
          label="RIDER INTERCEPT GEOMETRY"
          icon={Compass}
          value={show(rider?.execution_time_ms, ' ms')}
          caption={rider ? 'two riders, one drop, fixed sample' : 'not measured'}
        />
      </div>

      {slot && (
        <div className="p-6 rounded-2xl bg-zinc-950/80 border border-zinc-800 space-y-3">
          <h2 className="text-base font-bold text-white">Slotting result on the sample layout</h2>
          <p className="text-xs text-zinc-400">Input: {slot.input}.</p>
          <div className="grid grid-cols-3 gap-3 text-xs font-mono">
            <div className="p-3 rounded-xl bg-zinc-900/60 border border-zinc-800/80">
              <span className="text-zinc-500 block text-[10px]">INITIAL WALK</span>
              <span className="text-zinc-200 font-bold">{show(slot.picker_walk_initial_m, ' m')}</span>
            </div>
            <div className="p-3 rounded-xl bg-zinc-900/60 border border-zinc-800/80">
              <span className="text-zinc-500 block text-[10px]">OPTIMIZED WALK</span>
              <span className="text-zinc-200 font-bold">{show(slot.picker_walk_optimized_m, ' m')}</span>
            </div>
            <div className="p-3 rounded-xl bg-zinc-900/60 border border-zinc-800/80">
              <span className="text-zinc-500 block text-[10px]">REDUCTION</span>
              <span className="text-zinc-200 font-bold">{show(slot.transit_reduction_pct, '%')}</span>
            </div>
          </div>
        </div>
      )}

      <div className="p-6 rounded-2xl bg-zinc-950/80 border border-zinc-800 space-y-4">
        <div className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <Cpu className="w-5 h-5 text-zinc-300" />
            <h2 className="text-base font-bold text-white">Demand-model pipeline check</h2>
          </div>
          <button
            onClick={() => fetchMl(true)}
            disabled={mlState === 'loading'}
            className="px-3 py-1.5 rounded-lg text-xs bg-zinc-900 border border-zinc-800 text-zinc-200 disabled:opacity-50"
          >
            {mlState === 'loading' ? 'Training…' : 'Re-run'}
          </button>
        </div>
        <p className="text-xs text-amber-300 bg-amber-500/10 border border-amber-500/20 rounded-lg p-3">
          Synthetic data: training and holdout rows come from the same hand-written formula, so these scores show the
          pipeline can recover a known generator. They are not real-world forecast accuracy.
        </p>
        {mlState === 'unavailable' && (
          <p role="alert" className="text-sm text-rose-300">The pipeline check is unavailable on this server.</p>
        )}
        {mlState === 'ready' && (
          <div className="overflow-x-auto">
            <table className="w-full text-xs font-mono text-zinc-300">
              <thead className="text-zinc-500 text-left">
                <tr><th className="py-1">Model</th><th>R²</th><th>MAE (orders)</th><th>MAPE</th></tr>
              </thead>
              <tbody>
                {Object.entries(scores).map(([name, s]) => (
                  <tr key={name} className="border-t border-zinc-800">
                    <td className="py-1.5">{name}</td>
                    <td>{show(s.r2_pct, '%')}</td>
                    <td>{show(s.mae_orders)}</td>
                    <td>{show(s.mape_pct, '%')}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="text-[11px] text-zinc-500 mt-2">
              {ml.train_rows} training rows · {ml.holdout_rows} holdout rows · {ml.feature_count} features
            </p>
          </div>
        )}
      </div>

      <div className="p-6 rounded-2xl bg-zinc-950/90 border border-zinc-800 space-y-5">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2">
              <Terminal className="w-5 h-5 text-emerald-400" />
              <h3 className="text-lg font-bold text-white">Distance-calculation micro-benchmark</h3>
            </div>
            <p className="text-xs text-zinc-400 mt-1">
              Times one haversine distance calculation repeatedly in pure Python on the server. It is not an API or
              load-test latency.
            </p>
          </div>
          <div className="flex items-center gap-3">
            <select
              value={stressSize}
              onChange={(e) => setStressSize(Number(e.target.value))}
              className="bg-zinc-900 border border-zinc-800 text-zinc-300 rounded-xl px-3 py-2 text-xs font-mono"
            >
              <option value={100}>100 iterations</option>
              <option value={250}>250 iterations</option>
              <option value={500}>500 iterations</option>
              <option value={1000}>1,000 iterations</option>
            </select>
            <button
              onClick={handleRunStressTest}
              disabled={stressTesting}
              className="px-5 py-2.5 rounded-xl font-bold text-xs bg-emerald-500 hover:bg-emerald-400 text-black flex items-center gap-2 cursor-pointer disabled:opacity-50"
            >
              <Play className="w-3.5 h-3.5 fill-black" />
              <span>{stressTesting ? 'Measuring…' : 'Run'}</span>
            </button>
          </div>
        </div>

        {stressResults && (
          <motion.div
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            className="grid grid-cols-2 sm:grid-cols-4 gap-4 p-4 rounded-xl bg-zinc-900/70 border border-zinc-800/80 font-mono text-xs"
          >
            <div>
              <span className="text-zinc-500 block text-[10px]">P50</span>
              <span className="text-zinc-100 text-base font-bold">{stressResults.latency_percentiles_ms.p50} ms</span>
            </div>
            <div>
              <span className="text-zinc-500 block text-[10px]">P95</span>
              <span className="text-zinc-100 text-base font-bold">{stressResults.latency_percentiles_ms.p95} ms</span>
            </div>
            <div>
              <span className="text-zinc-500 block text-[10px]">P99</span>
              <span className="text-zinc-100 text-base font-bold">{stressResults.latency_percentiles_ms.p99} ms</span>
            </div>
            <div>
              <span className="text-zinc-500 block text-[10px]">ITERATIONS</span>
              <span className="text-zinc-100 text-base font-bold">{stressResults.iterations_evaluated}</span>
            </div>
          </motion.div>
        )}
      </div>
    </div>
  );
}
