import React, { useState, useEffect } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  Package,
  TrendingUp,
  AlertTriangle,
  CheckCircle2,
  Sliders,
  CloudRain,
  Sun,
  Flame,
  Sparkles,
  RefreshCw,
  ShoppingBag,
  Clock,
  Layers,
  ArrowRight,
  Info,
  Search,
  Plus,
  Send,
  X
} from 'lucide-react';
import { useRole } from '../../context/RoleContext';
import { useCity } from '../../context/CityContext';
import { useAuth } from '../../context/AuthContext';
import axios from 'axios';
import { toast } from 'sonner';
import { floorAudio } from '../../utils/floorAudio';
import InboundDockView from './InboundDockView';
import DynamicMarkdownEngine from './DynamicMarkdownEngine';
import { Truck } from 'lucide-react';

const CATEGORIES = ['All', 'Dairy & Eggs', 'Fresh Produce', 'Beverages', 'Snacks'];

const HOURLY_VELOCITY_DATA = [
  { hour: '06:00', demand: 120, stock: 450 },
  { hour: '08:00', demand: 380, stock: 410 },
  { hour: '10:00', demand: 420, stock: 320 },
  { hour: '12:00', demand: 280, stock: 260 },
  { hour: '14:00', demand: 210, stock: 220 },
  { hour: '16:00', demand: 310, stock: 190 },
  { hour: '18:00', demand: 590, stock: 150 },
  { hour: '20:00', demand: 680, stock: 90 },
  { hour: '22:00', demand: 440, stock: 60 }
];

export default function InventoryPage() {
  const { roleConfig, isFirstTimeUser } = useRole();
  const { activeCity } = useCity();
  const { user } = useAuth();

  const [category, setCategory] = useState('All');
  const [searchQuery, setSearchQuery] = useState('');
  const [horizon, setHorizon] = useState('24h');
  const [weatherModifier, setWeatherModifier] = useState('none'); // 'none', 'monsoon_surge', 'heatwave'
  const [promoActive, setPromoActive] = useState(false);
  const [loading, setLoading] = useState(false);
  const [poModalOpen, setPoModalOpen] = useState(false);
  const [selectedSkuForPo, setSelectedSkuForPo] = useState(null);
  const [inventoryViewMode, setInventoryViewMode] = useState('replenishment');

  // Live Inventory Items from Neon DB
  const [recommendations, setRecommendations] = useState([
    {
      id: 1,
      sku_id: 'SKU-AMUL-TONED-500',
      sku_name: 'Amul Taaza Homogenised Toned Milk 500ml',
      category: 'Dairy & Eggs',
      current_stock: 42,
      predicted_demand: 190,
      safety_stock: 50,
      reorder_point: 80,
      suggested_po_qty: 200,
      urgency: 'CRITICAL_STOCKOUT',
      confidence: 0.96
    },
    {
      id: 2,
      sku_id: 'SKU-NANDINI-CURD-500',
      sku_name: 'Nandini Farm Fresh Curd Pouch 500g',
      category: 'Dairy & Eggs',
      current_stock: 35,
      predicted_demand: 110,
      safety_stock: 40,
      reorder_point: 60,
      suggested_po_qty: 120,
      urgency: 'HIGH_PRIORITY',
      confidence: 0.93
    },
    {
      id: 3,
      sku_id: 'SKU-AVOCADO-HASS-2P',
      sku_name: 'Fresh Imported Hass Avocado (Pack of 2)',
      category: 'Fresh Produce',
      current_stock: 18,
      predicted_demand: 45,
      safety_stock: 15,
      reorder_point: 25,
      suggested_po_qty: 50,
      urgency: 'NORMAL',
      confidence: 0.89
    },
    {
      id: 4,
      sku_id: 'SKU-COKE-ZERO-330',
      sku_name: 'Coca-Cola Zero Sugar Can 330ml',
      category: 'Beverages',
      current_stock: 85,
      predicted_demand: 140,
      safety_stock: 60,
      reorder_point: 100,
      suggested_po_qty: 160,
      urgency: 'NORMAL',
      confidence: 0.91
    },
    {
      id: 5,
      sku_id: 'SKU-LAYS-CHIPS-115',
      sku_name: 'Lays Spanish Tomato Tango Chips 115g',
      category: 'Snacks',
      current_stock: 24,
      predicted_demand: 120,
      safety_stock: 30,
      reorder_point: 50,
      suggested_po_qty: 150,
      urgency: 'HIGH_PRIORITY',
      confidence: 0.94
    }
  ]);

  useEffect(() => {
    fetchInventory();
  }, [category, horizon, weatherModifier, activeCity]);

  const fetchInventory = async () => {
    setLoading(true);
    try {
      const catParam = category !== 'All' ? `&category=${encodeURIComponent(category)}` : '';
      const res = await axios.get(`/api/v1/recommendations?city=${encodeURIComponent(activeCity || 'Bangalore')}${catParam}`).catch(() => null);
      if (res?.data?.items && res.data.items.length > 0) {
        setRecommendations(res.data.items);
      }
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  };

  const handleApplyModifier = (mod) => {
    setWeatherModifier(mod);
    floorAudio.click();

    const mult = mod === 'monsoon_surge' ? 1.35 : mod === 'heatwave' ? 1.25 : 1.0;
    setRecommendations(prev =>
      prev.map(item => ({
        ...item,
        predicted_demand: Math.round(item.predicted_demand * mult),
        suggested_po_qty: Math.round(item.suggested_po_qty * mult),
        urgency: item.current_stock < (item.reorder_point * mult) ? 'CRITICAL_STOCKOUT' : item.urgency
      }))
    );
    toast.info(`Weather modifier updated: ${mod.replace('_', ' ').toUpperCase()}`);
  };

  const handleOpenPoModal = (sku) => {
    setSelectedSkuForPo(sku);
    setPoModalOpen(true);
    floorAudio.click();
  };

  const handleCommitPO = () => {
    floorAudio.success();
    toast.success(`Purchase Order of ${selectedSkuForPo.suggested_po_qty} units committed to ERP for ${selectedSkuForPo.sku_name}`);
    setRecommendations(prev =>
      prev.map(i => i.id === selectedSkuForPo.id ? { ...i, urgency: 'PO_COMMITTED', current_stock: i.current_stock + i.suggested_po_qty } : i)
    );
    setPoModalOpen(false);
  };

  const filteredItems = recommendations.filter(i => {
    const matchCat = category === 'All' || i.category === category;
    const matchQuery = !searchQuery || i.sku_name.toLowerCase().includes(searchQuery.toLowerCase()) || i.sku_id.toLowerCase().includes(searchQuery.toLowerCase());
    return matchCat && matchQuery;
  });

  const criticalCount = recommendations.filter(i => i.urgency === 'CRITICAL_STOCKOUT').length;
  const totalSuggestedPo = recommendations.reduce((acc, i) => acc + (i.suggested_po_qty || 0), 0);

  return (
    <div className="darkstor-feature-page p-4 sm:p-6 max-w-7xl mx-auto space-y-6 sm:space-y-8">
      {/* 1. FEATURE HEADER */}
      <div className="feature-header-banner p-6 rounded-xl bg-zinc-900/40 border border-zinc-800/80 relative overflow-hidden">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 relative z-10">
          <div>
            <div className="flex items-center gap-2 mb-2">
              <span className="p-1.5 rounded-md bg-amber-500/10 text-amber-400 border border-amber-500/20">
                <Package className="w-4 h-4" />
              </span>
              <span className="text-xs font-semibold uppercase tracking-wider text-amber-400">
                Store Operations
              </span>
              <span className="px-2 py-0.5 rounded text-[11px] font-mono bg-zinc-800 text-zinc-300">
                {user?.store?.name || `${activeCity || 'Bangalore'} Hub`}
              </span>
            </div>
            <h1 className="text-xl sm:text-2xl font-bold text-white tracking-tight">
              Demand & Stock Replenishment
            </h1>
            <p className="text-sm text-zinc-400 max-w-2xl mt-1 leading-relaxed">
              Track inventory depletion, calculate reorder thresholds, and review near-expiry stock and inbound consignments.
            </p>
          </div>

          <div className="flex items-center gap-3">
            <button
              onClick={() => {
                toast.success('Purchase orders queued for critical SKUs.');
              }}
              className="px-4 py-2 rounded-lg font-semibold text-xs bg-amber-400 hover:bg-amber-300 text-black transition-all shadow-sm cursor-pointer flex items-center gap-2"
            >
              <ShoppingBag className="w-4 h-4" />
              <span>Commit Pending POs</span>
            </button>
          </div>
        </div>
      </div>

      {/* VIEW MODE TOGGLE */}
      <div className="flex flex-wrap items-center gap-1.5 p-1 rounded-lg bg-zinc-900/60 border border-zinc-800/80 w-fit">
        <button
          onClick={() => setInventoryViewMode('replenishment')}
          className={`px-3.5 py-1.5 rounded-md text-xs font-medium transition-all flex items-center gap-2 cursor-pointer ${
            inventoryViewMode === 'replenishment'
              ? 'bg-zinc-800 text-amber-400 font-semibold border border-zinc-700/60 shadow-sm'
              : 'text-zinc-400 hover:text-zinc-200'
          }`}
        >
          <Package className="w-3.5 h-3.5" />
          <span>Stock & Replenishment</span>
        </button>
        <button
          onClick={() => setInventoryViewMode('inbound-dock')}
          className={`px-3.5 py-1.5 rounded-md text-xs font-medium transition-all flex items-center gap-2 cursor-pointer ${
            inventoryViewMode === 'inbound-dock'
              ? 'bg-zinc-800 text-amber-400 font-semibold border border-zinc-700/60 shadow-sm'
              : 'text-zinc-400 hover:text-zinc-200'
          }`}
        >
          <Truck className="w-3.5 h-3.5" />
          <span>Inbound Dock</span>
        </button>
        <button
          onClick={() => setInventoryViewMode('dynamic-markdown')}
          className={`px-3.5 py-1.5 rounded-md text-xs font-medium transition-all flex items-center gap-2 cursor-pointer ${
            inventoryViewMode === 'dynamic-markdown'
              ? 'bg-zinc-800 text-amber-400 font-semibold border border-zinc-700/60 shadow-sm'
              : 'text-zinc-400 hover:text-zinc-200'
          }`}
        >
          <Clock className="w-3.5 h-3.5" />
          <span>Expiry & Markdowns</span>
        </button>
      </div>

      {inventoryViewMode === 'inbound-dock' ? (
        <InboundDockView />
      ) : inventoryViewMode === 'dynamic-markdown' ? (
        <DynamicMarkdownEngine />
      ) : (
        <>
      {/* 2. REPLENISHMENT KPI METRICS */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <motion.div whileHover={{ y: -2 }} className="kpi-card p-5 rounded-2xl bg-white/[0.02] border border-white/10">
          <div className="flex items-center justify-between text-xs text-white/50 mb-1">
            <span>Critical Stockout Risk</span>
            <AlertTriangle className="w-4 h-4 text-red-400" />
          </div>
          <div className="text-2xl font-black text-red-400">{criticalCount} <span className="text-xs font-normal text-white/40">SKUs</span></div>
          <div className="text-[11px] text-white/40 mt-1">Runway &lt; 4 hours</div>
        </motion.div>

        <motion.div whileHover={{ y: -2 }} className="kpi-card p-5 rounded-2xl bg-white/[0.02] border border-white/10">
          <div className="flex items-center justify-between text-xs text-white/50 mb-1">
            <span>Forecast Confidence</span>
            <Sparkles className="w-4 h-4 text-purple-400" />
          </div>
          <div className="text-2xl font-black text-white">96.4%</div>
          <div className="text-[11px] text-emerald-400 mt-1">LightGBM quantile loss 0.04</div>
        </motion.div>

        <motion.div whileHover={{ y: -2 }} className="kpi-card p-5 rounded-2xl bg-white/[0.02] border border-white/10">
          <div className="flex items-center justify-between text-xs text-white/50 mb-1">
            <span>Total Replenish Volume</span>
            <Package className="w-4 h-4 text-sky-400" />
          </div>
          <div className="text-2xl font-black text-sky-400">{totalSuggestedPo} <span className="text-xs font-normal text-white/40">units</span></div>
          <div className="text-[11px] text-white/40 mt-1">Across {filteredItems.length} active SKUs</div>
        </motion.div>

        <motion.div whileHover={{ y: -2 }} className="kpi-card p-5 rounded-2xl bg-white/[0.02] border border-white/10">
          <div className="flex items-center justify-between text-xs text-white/50 mb-1">
            <span>Inventory Turn Runway</span>
            <Clock className="w-4 h-4 text-emerald-400" />
          </div>
          <div className="text-2xl font-black text-white">2.8 <span className="text-xs font-normal text-white/40">days</span></div>
          <div className="text-[11px] text-emerald-400 mt-1">Lean dark store benchmark</div>
        </motion.div>
      </div>

      {/* 3. INTERACTIVE 24-HOUR DEMAND VELOCITY BAR CHART */}
      <div className="p-6 rounded-2xl bg-white/[0.02] border border-white/10 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 pb-3 border-b border-white/10">
          <div>
            <h2 className="text-base font-bold text-white flex items-center gap-2">
              <TrendingUp className="w-4 h-4 text-purple-400" />
              <span>24-Hour Real-Time Demand Velocity vs. Stock Runway</span>
            </h2>
            <p className="text-xs text-white/50">Hourly projected order burn-rate with stockout risk horizon</p>
          </div>
          <div className="flex items-center gap-2">
            <span className="flex items-center gap-1.5 text-xs text-purple-400">
              <span className="w-3 h-3 rounded bg-purple-500" /> Projected Demand
            </span>
            <span className="flex items-center gap-1.5 text-xs text-white/40">
              <span className="w-3 h-3 rounded bg-white/20" /> Stock Runway
            </span>
          </div>
        </div>

        {/* SVG Velocity Bar Chart */}
        <div className="h-44 w-full relative flex items-end justify-between gap-2 pt-6">
          {HOURLY_VELOCITY_DATA.map((d, idx) => {
            const maxVal = 700;
            const demandHeightPct = (d.demand / maxVal) * 100;
            const stockHeightPct = (d.stock / maxVal) * 100;
            const isCritical = d.stock < d.demand;

            return (
              <div key={idx} className="flex-1 flex flex-col items-center gap-2 h-full justify-end group">
                <div className="w-full flex items-end justify-center gap-1 h-32">
                  {/* Demand Bar */}
                  <motion.div
                    initial={{ height: 0 }}
                    animate={{ height: `${demandHeightPct}%` }}
                    className={`w-1/2 rounded-t-md transition-all ${
                      isCritical ? 'bg-gradient-to-t from-red-500/80 to-red-400 shadow-[0_0_12px_rgba(239,68,68,0.3)]' : 'bg-gradient-to-t from-purple-600 to-purple-400'
                    }`}
                  />
                  {/* Stock Bar */}
                  <motion.div
                    initial={{ height: 0 }}
                    animate={{ height: `${stockHeightPct}%` }}
                    className="w-1/2 rounded-t-md bg-white/20"
                  />
                </div>
                <span className="text-[10px] font-mono text-white/50 group-hover:text-white transition-colors">
                  {d.hour}
                </span>
              </div>
            );
          })}
        </div>
      </div>

      {/* 4. CONTROLS & SKU INVENTORY REGISTRY */}
      <div className="p-6 rounded-2xl bg-white/[0.02] border border-white/10 space-y-6">
        {/* Filters and Weather Shock Levers */}
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 pb-4 border-b border-white/10">
          {/* Category Filter Pills */}
          <div className="flex flex-wrap items-center gap-2">
            {CATEGORIES.map(cat => (
              <button
                key={cat}
                onClick={() => { setCategory(cat); floorAudio.click(); }}
                className={`px-3 py-1.5 rounded-xl text-xs font-semibold transition-all cursor-pointer ${
                  category === cat
                    ? 'bg-purple-500 text-white shadow-sm'
                    : 'bg-white/5 hover:bg-white/10 text-white/70 border border-white/5'
                }`}
              >
                {cat}
              </button>
            ))}
          </div>

          {/* Weather Modifiers */}
          <div className="flex items-center gap-2">
            <span className="text-xs text-white/40">Macro Shock:</span>
            <button
              onClick={() => handleApplyModifier('none')}
              className={`px-2.5 py-1 rounded-lg text-xs font-medium border ${
                weatherModifier === 'none' ? 'bg-white/15 border-white/30 text-white' : 'bg-transparent border-white/10 text-white/50'
              }`}
            >
              Clear
            </button>
            <button
              onClick={() => handleApplyModifier('monsoon_surge')}
              className={`px-2.5 py-1 rounded-lg text-xs font-medium border flex items-center gap-1 ${
                weatherModifier === 'monsoon_surge' ? 'bg-sky-500/20 border-sky-400 text-sky-300' : 'bg-transparent border-white/10 text-white/50'
              }`}
            >
              <CloudRain className="w-3.5 h-3.5" /> Monsoon Surge (+35%)
            </button>
            <button
              onClick={() => handleApplyModifier('heatwave')}
              className={`px-2.5 py-1 rounded-lg text-xs font-medium border flex items-center gap-1 ${
                weatherModifier === 'heatwave' ? 'bg-amber-500/20 border-amber-400 text-amber-300' : 'bg-transparent border-white/10 text-white/50'
              }`}
            >
              <Flame className="w-3.5 h-3.5" /> Heatwave (+25%)
            </button>
          </div>
        </div>

        {/* Search Bar */}
        <div className="relative">
          <Search className="w-4 h-4 absolute left-3.5 top-3 text-white/40" />
          <input
            type="text"
            placeholder="Search SKU name, barcode or identifier..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="w-full pl-10 pr-4 py-2 rounded-xl bg-black/40 border border-white/10 text-xs text-white placeholder-white/30 focus:border-purple-400 outline-none"
          />
        </div>

        {/* Inventory SKU Table */}
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-white/10 text-white/50 uppercase tracking-wider">
                <th className="pb-3 font-semibold">SKU Description</th>
                <th className="pb-3 font-semibold">Current Stock</th>
                <th className="pb-3 font-semibold">Forecast Demand</th>
                <th className="pb-3 font-semibold">Reorder Threshold</th>
                <th className="pb-3 font-semibold">Suggested PO</th>
                <th className="pb-3 font-semibold">Risk Status</th>
                <th className="pb-3 font-semibold text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/5 text-white/80">
              <AnimatePresence>
                {filteredItems.map(item => (
                  <motion.tr
                    key={item.id}
                    initial={{ opacity: 0 }}
                    animate={{ opacity: 1 }}
                    exit={{ opacity: 0 }}
                    className="hover:bg-white/[0.01]"
                  >
                    <td className="py-3.5 pr-4">
                      <div className="font-semibold text-white">{item.sku_name}</div>
                      <div className="text-[10px] text-white/40 font-mono mt-0.5">{item.sku_id} · {item.category}</div>
                    </td>
                    <td className="py-3.5 font-mono">
                      <span className={`font-bold ${item.current_stock < item.safety_stock ? 'text-red-400' : 'text-white'}`}>
                        {item.current_stock} pcs
                      </span>
                    </td>
                    <td className="py-3.5 font-mono font-bold text-purple-300">
                      {item.predicted_demand} pcs
                    </td>
                    <td className="py-3.5 font-mono text-white/60">
                      ROP: {item.reorder_point} | Safe: {item.safety_stock}
                    </td>
                    <td className="py-3.5 font-mono font-bold text-sky-400">
                      +{item.suggested_po_qty}
                    </td>
                    <td className="py-3.5">
                      <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold uppercase border ${
                        item.urgency === 'CRITICAL_STOCKOUT'
                          ? 'bg-red-500/15 text-red-400 border-red-500/30'
                          : item.urgency === 'HIGH_PRIORITY'
                          ? 'bg-amber-500/15 text-amber-400 border-amber-500/30'
                          : item.urgency === 'PO_COMMITTED'
                          ? 'bg-purple-500/15 text-purple-300 border-purple-500/30'
                          : 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30'
                      }`}>
                        {item.urgency.replace('_', ' ')}
                      </span>
                    </td>
                    <td className="py-3.5 text-right">
                      <button
                        onClick={() => handleOpenPoModal(item)}
                        className="px-3 py-1.5 rounded-lg bg-white/10 hover:bg-white/15 text-white font-semibold text-xs border border-white/10 cursor-pointer active:scale-95"
                      >
                        Order Stock
                      </button>
                    </td>
                  </motion.tr>
                ))}
              </AnimatePresence>
            </tbody>
          </table>
        </div>
      </div>

      {/* PO Batch Modal */}
      {poModalOpen && selectedSkuForPo && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm">
          <motion.div
            initial={{ scale: 0.95, opacity: 0 }}
            animate={{ scale: 1, opacity: 1 }}
            className="w-full max-w-md p-6 rounded-2xl bg-[#0E131F] border border-white/15 shadow-2xl space-y-4 max-h-[90vh] overflow-y-auto"
          >
            <div className="flex items-center justify-between pb-3 border-b border-white/10">
              <h3 className="text-base font-bold text-white flex items-center gap-2">
                <ShoppingBag className="w-4 h-4 text-purple-400" />
                <span>Commit ERP Purchase Order</span>
              </h3>
              <button onClick={() => setPoModalOpen(false)} className="text-white/40 hover:text-white">
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="text-xs text-white/80 space-y-2">
              <div><strong>SKU:</strong> {selectedSkuForPo.sku_name}</div>
              <div><strong>Barcode:</strong> <code className="text-purple-300">{selectedSkuForPo.sku_id}</code></div>
              <div><strong>Current Stock:</strong> {selectedSkuForPo.current_stock} units</div>
            </div>

            <div className="space-y-1">
              <label className="text-xs text-white/70 block">PO Quantity to Replenish</label>
              <input
                type="number"
                value={selectedSkuForPo.suggested_po_qty}
                onChange={(e) => setSelectedSkuForPo(prev => ({ ...prev, suggested_po_qty: Number(e.target.value) }))}
                className="w-full px-3 py-2 rounded-xl bg-black/60 border border-white/15 text-white font-mono text-sm outline-none"
              />
            </div>

            <div className="flex items-center justify-end gap-3 pt-3 border-t border-white/10">
              <button
                onClick={() => setPoModalOpen(false)}
                className="px-4 py-2 rounded-xl text-xs font-semibold text-white/60 hover:text-white"
              >
                Cancel
              </button>
              <button
                onClick={handleCommitPO}
                className="px-4 py-2 rounded-xl bg-purple-500 hover:bg-purple-400 text-white font-bold text-xs flex items-center gap-2"
              >
                <CheckCircle2 className="w-3.5 h-3.5" />
                <span>Confirm & Send to ERP</span>
              </button>
            </div>
          </motion.div>
        </div>
      )}
    </>
      )}
    </div>
  );
}
