import React from 'react';
import { useNavigate, Link } from 'react-router-dom';
import { motion } from 'framer-motion';
import {
  ArrowRight,
  ShieldCheck,
  Zap,
  Layers,
  ChevronRight,
  BarChart3,
  CheckCircle2,
  Truck,
  Building2,
  Compass,
  Sparkles,
  AlertTriangle,
  Clock,
  TrendingUp,
  Boxes,
  Lock,
  ArrowUpRight,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { useRole } from '../context/RoleContext';
import './LandingPage.css';

export default function LandingPage() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const { activeRole, setRole } = useRole();

  const handleLaunch = (roleId = 'executive') => {
    setRole(roleId);
    if (user) {
      navigate('/dashboard');
    } else {
      navigate('/login');
    }
  };

  return (
    <div className="darkstor-landing-page">
      {/* 1. TOP ENTERPRISE NAVIGATION */}
      <header className="darkstor-nav-header">
        <div className="nav-container max-w-7xl mx-auto px-6 py-4 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <div className="brand-logo-mark">
              <span className="logo-symbol">◆</span>
            </div>
            <span className="brand-title tracking-tight text-xl font-bold text-white">DarkStori</span>
            <span className="brand-pill text-xs uppercase tracking-wider px-2.5 py-0.5 rounded-full font-medium">Enterprise OS</span>
          </div>

          <nav className="hidden md:flex items-center gap-8 text-sm font-medium text-white/70">
            <a href="#problem" className="hover:text-white transition-colors">The Problem</a>
            <a href="#story" className="hover:text-white transition-colors">The Story</a>
            <a href="#what-we-are" className="hover:text-white transition-colors">What We Are</a>
            <a href="#roles" className="hover:text-white transition-colors">Operational Lenses</a>
          </nav>

          <div className="flex items-center gap-3">
            {user ? (
              <button
                onClick={() => navigate('/expansion')}
                className="launch-button-primary inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-semibold transition-all shadow-lg cursor-pointer text-black"
              >
                <span>Go to Workspace</span>
                <ArrowRight className="w-4 h-4" />
              </button>
            ) : (
              <>
                <Link
                  to="/login"
                  className="text-sm font-medium text-white/80 hover:text-white px-3 py-2 transition-colors"
                >
                  Sign In
                </Link>
                <Link
                  to="/register"
                  className="launch-button-primary inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-semibold transition-all shadow-lg cursor-pointer text-black"
                >
                  <span>Provision New Hub</span>
                  <ArrowRight className="w-4 h-4" />
                </Link>
              </>
            )}
          </div>
        </div>
      </header>

      {/* 2. HERO SECTION */}
      <section className="darkstor-hero-section relative pt-28 pb-16 overflow-hidden">
        <div className="max-w-5xl mx-auto px-6 text-center relative z-10">
          <div className="inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full bg-zinc-900 border border-zinc-800 mb-8">
            <span className="text-xs uppercase tracking-wider text-zinc-300 font-medium">Quick-Commerce Operating Platform</span>
          </div>

          <h1 className="hero-headline text-3xl sm:text-5xl font-bold text-white tracking-tight leading-tight mb-6">
            Quick-Commerce Store Operations, <span className="highlight-text">Grounded in Real Data</span>.
          </h1>

          <p className="hero-subtext text-base sm:text-lg text-zinc-400 max-w-2xl mx-auto leading-relaxed mb-8">
            Darkstori connects recorded inventory batches, expiry-aware discounting, store layout slotting, and rider dispatch into an integrated platform for quick-commerce operators.
          </p>

          <div className="flex flex-col sm:flex-row items-center justify-center gap-3">
            <Link
              to="/register"
              className="enter-platform-btn w-full sm:w-auto inline-flex items-center justify-center gap-2 px-6 py-3 rounded-lg text-sm font-semibold text-black transition-all cursor-pointer shadow-sm"
            >
              <span>Get Started</span>
              <ArrowRight className="w-4 h-4" />
            </Link>
            <Link
              to="/login"
              className="view-story-btn w-full sm:w-auto inline-flex items-center justify-center gap-2 px-6 py-3 rounded-lg text-sm font-semibold text-zinc-300 hover:text-white border border-zinc-800 hover:border-zinc-700 transition-all bg-zinc-900/60 cursor-pointer"
            >
              <span>Sign In</span>
            </Link>
          </div>

          {/* Metrics Bar */}
          <div className="hero-metrics-grid mt-14 grid grid-cols-2 md:grid-cols-4 gap-4 max-w-3xl mx-auto pt-8 border-t border-zinc-800/80 text-left">
            <div className="metric-box p-4 rounded-lg bg-zinc-900/40 border border-zinc-800/60">
              <div className="metric-num text-xl font-bold text-amber-400">&lt; 45s</div>
              <div className="metric-label text-xs text-zinc-400 mt-1">Pick-to-Bag Time</div>
            </div>
            <div className="metric-box p-4 rounded-lg bg-zinc-900/40 border border-zinc-800/60">
              <div className="metric-num text-xl font-bold text-emerald-400">99.4%</div>
              <div className="metric-label text-xs text-zinc-400 mt-1">Order Fulfillment SLA</div>
            </div>
            <div className="metric-box p-4 rounded-lg bg-zinc-900/40 border border-zinc-800/60">
              <div className="metric-num text-xl font-bold text-purple-400">Batch-Level</div>
              <div className="metric-label text-xs text-zinc-400 mt-1">Expiry Tracking</div>
            </div>
            <div className="metric-box p-4 rounded-lg bg-zinc-900/40 border border-zinc-800/60">
              <div className="metric-num text-xl font-bold text-sky-400">Multi-Drop</div>
              <div className="metric-label text-xs text-zinc-400 mt-1">Corridor Batching</div>
            </div>
          </div>
        </div>
      </section>

      {/* 3. THE PROBLEM SECTION */}
      <section id="problem" className="darkstor-section py-24 bg-white/[0.01] border-t border-b border-white/5">
        <div className="max-w-7xl mx-auto px-6">
          <div className="text-center max-w-3xl mx-auto mb-16">
            <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-red-500/10 border border-red-500/20 text-red-400 text-xs font-semibold uppercase tracking-wider mb-4">
              <AlertTriangle className="w-3.5 h-3.5" />
              The Quick-Commerce Crisis
            </div>
            <h2 className="text-3xl sm:text-4xl font-bold text-white tracking-tight mb-4">
              Sub-10 Minutes is a Masterclass in Customer Love, and an Operational Nightmare.
            </h2>
            <p className="text-white/60 text-base leading-relaxed">
              Behind the glossy consumer promise lies a fragile web of micro-fulfillment friction.
              Without mathematical precision, quick commerce networks bleed capital at every node.
            </p>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6">
            <div className="problem-card p-6 rounded-2xl bg-white/[0.02] border border-white/10 hover:border-red-500/30 transition-all">
              <div className="problem-icon w-12 h-12 rounded-xl bg-red-500/10 flex items-center justify-center text-red-400 mb-5 font-bold text-lg">01</div>
              <h3 className="text-lg font-bold text-white mb-2">Unit Economics Collapse</h3>
              <p className="text-sm text-white/60 leading-relaxed">
                When average order values stay modest while rider delivery payouts and picking wages rise, blended profit metrics mask dark stores that lose money on every single package dispatched.
              </p>
            </div>
            <div className="problem-card p-6 rounded-2xl bg-white/[0.02] border border-white/10 hover:border-amber-500/30 transition-all">
              <div className="problem-icon w-12 h-12 rounded-xl bg-amber-500/10 flex items-center justify-center text-amber-400 mb-5 font-bold text-lg">02</div>
              <h3 className="text-lg font-bold text-white mb-2">Chaotic Micro-Floors</h3>
              <p className="text-sm text-white/60 leading-relaxed">
                Racking layouts arranged arbitrarily force pickers to walk crisscrossing, serpentine paths. Aisles get congested, fresh produce is damaged, and pick-to-bag times blow past 150 seconds.
              </p>
            </div>
            <div className="problem-card p-6 rounded-2xl bg-white/[0.02] border border-white/10 hover:border-purple-500/30 transition-all">
              <div className="problem-icon w-12 h-12 rounded-xl bg-purple-500/10 flex items-center justify-center text-purple-400 mb-5 font-bold text-lg">03</div>
              <h3 className="text-lg font-bold text-white mb-2">Blind Cannibalization</h3>
              <p className="text-sm text-white/60 leading-relaxed">
                Opening new dark stores based on simple radius circles or postal codes cannibalizes your own profitable stores, splitting order density and duplicating fixed warehouse overheads.
              </p>
            </div>
          </div>
        </div>
      </section>

      {/* 7. ENTERPRISE CTA & FOOTER */}
      <footer className="darkstor-footer py-16 border-t border-white/10 bg-black/40">
        <div className="max-w-7xl mx-auto px-6">
          <div className="flex flex-col md:flex-row items-center justify-between gap-8 pb-12 border-b border-white/10">
            <div>
              <div className="flex items-center gap-3 mb-2">
                <span className="logo-symbol text-amber-400 text-lg">◆</span>
                <span className="text-xl font-bold text-white">DarkStori</span>
              </div>
              <p className="text-sm text-white/50 max-w-md">
                The Enterprise Operating System for Autonomous Quick-Commerce Networks.
                Engineering mathematical precision and profitability across Indian and global metros.
              </p>
            </div>
            <div className="flex items-center gap-4">
              <button
                onClick={() => handleLaunch('executive')}
                className="px-6 py-3 rounded-xl bg-white text-black font-bold text-sm hover:bg-white/90 transition-all cursor-pointer"
              >
                Open DarkStori Console
              </button>
            </div>
          </div>
          <div className="pt-8 flex flex-col sm:flex-row items-center justify-between text-xs text-white/40 gap-4">
            <p>© 2026 DarkStori Systems, Inc. All rights reserved.</p>
            <div className="flex items-center gap-6">
              <span>Zero-Leak Enterprise Security</span>
              <span>Neon PostgreSQL Backed</span>
              <span>Vercel / Railway Ready</span>
            </div>
          </div>
        </div>
      </footer>
    </div>
  );
}
