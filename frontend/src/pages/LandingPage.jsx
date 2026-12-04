import { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { AnimatePresence, motion, useReducedMotion, useScroll } from 'framer-motion';
import { ArrowRight, ArrowUpRight } from 'lucide-react';
import { Wordmark } from '../components/brand/Logo';
import { PriceTag } from '../components/ui/page';
import { freshnessDiscount, suggestedPrice } from '../lib/markdownRule';
import { api } from '../services/api';

const EASE = [0.2, 0.9, 0.1, 1];

/* ------------------------------------------------------------------ */
/* Nav                                                                 */
/* ------------------------------------------------------------------ */

function LandingNav() {
  return (
    <header className="fixed inset-x-0 top-0 z-50 border-b border-foreground bg-background">
      <div className="mx-auto flex h-14 max-w-[1440px] items-center justify-between px-5 md:px-8">
        <Link to="/" aria-label="Darkstori home"><Wordmark size={24} /></Link>
        <nav className="hidden items-center gap-8 font-mono text-[11px] uppercase tracking-[0.14em] md:flex">
          <a href="#tonight" className="hover:underline">How it works</a>
          <a href="#rule" className="hover:underline">The rule</a>
          <a href="#evidence" className="hover:underline">Evidence</a>
        </nav>
        <div className="flex items-center gap-2">
          <Link to="/login" className="px-3 py-2 text-sm font-medium hover:underline">Sign in</Link>
          <Link to="/register" className="inline-flex h-9 items-center gap-1.5 border border-foreground bg-foreground px-4 text-sm font-semibold text-background transition-transform hover:-translate-y-px">
            Get started <ArrowRight size={15} />
          </Link>
        </div>
      </div>
    </header>
  );
}

/* ------------------------------------------------------------------ */
/* Hero                                                                */
/* ------------------------------------------------------------------ */

// Example products only: these are what a near-expiry shelf looks like, not data.
const TICKER = [
  'Toned milk 500 ml · 6 h left', 'Coriander bunch · 4 h left', 'Paneer 200 g · 9 h left', 'Brown bread · 11 h left',
  'Strawberries 200 g · 3 h left', 'Curd 400 g · 7 h left', 'Spinach 250 g · 5 h left', 'Chicken breast 500 g · 8 h left',
];

function Hero() {
  const reduce = useReducedMotion();
  const words = ['It', 'goes', 'off', 'at', 'midnight.'];
  return (
    <section className="relative flex min-h-[100svh] flex-col justify-between pt-14">
      <div className="mx-auto w-full max-w-[1440px] px-5 pt-10 md:px-8 md:pt-14">
        <p className="eyebrow flex items-center gap-3">
          <span className="inline-block h-2 w-2 animate-pulse bg-coral-500" />
          Markdown pricing for quick-commerce dark stores
        </p>
        <h1 className="mt-6 font-sign text-[clamp(4.5rem,14.5vw,15rem)] font-black uppercase leading-[0.82] tracking-[-0.02em]">
          {words.map((word, i) => (
            <span key={word} className="mr-[0.18em] inline-block overflow-hidden pb-[0.04em] align-top">
              <motion.span
                className={`inline-block ${word === 'midnight.' ? 'text-coral-500' : ''}`}
                initial={reduce ? false : { y: '105%' }}
                animate={{ y: 0 }}
                transition={{ delay: 0.08 * i, duration: 0.8, ease: EASE }}
              >
                {word}
              </motion.span>
            </span>
          ))}
        </h1>
        <div className="mt-8 grid gap-8 border-t border-foreground pt-6 md:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)] md:gap-16">
          <p className="max-w-xl font-serif text-[clamp(1.6rem,2.6vw,2.4rem)] italic leading-[1.1]">
            Darkstori tells each store what to mark down tonight, by how much, and learns from what sold.
          </p>
          <div className="flex flex-col justify-between gap-6">
            <p className="text-[15px] leading-relaxed text-muted-foreground">
              Batches near expiry come in from your stock system. Each gets a suggested price and the reason for it. The manager applies or dismisses it in one tap, the price goes to your storefront, and the outcome is recorded so the next price is better.
            </p>
            <div className="flex flex-wrap gap-3">
              <Link to="/login?mode=demo" className="inline-flex h-12 items-center gap-2 border border-ink-950 bg-sticker-400 px-6 text-sm font-bold text-ink-950 shadow-label transition-transform hover:-translate-x-px hover:-translate-y-px active:translate-x-0.5 active:translate-y-0.5 active:shadow-none">
                Try the sandbox <ArrowRight size={16} />
              </Link>
              <a href="#tonight" className="inline-flex h-12 items-center gap-2 border border-foreground px-6 text-sm font-semibold transition-colors hover:bg-foreground hover:text-background">
                Watch one evening
              </a>
            </div>
          </div>
        </div>
      </div>

      <div className="mt-12 -rotate-1 overflow-hidden border-y border-ink-950 bg-sticker-400 py-3 text-ink-950" aria-hidden>
        <div className="flex w-max animate-marquee gap-10 whitespace-nowrap font-sign text-2xl font-extrabold uppercase">
          {[...TICKER, ...TICKER].map((item, i) => (
            <span key={i} className="flex items-center gap-10">{item}<span>✦</span></span>
          ))}
        </div>
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* One evening: scroll is the clock                                    */
/* ------------------------------------------------------------------ */

const BASE_PRICE = 40;
const UNITS = 10;
const DECIDE_AT = 0.4; // share of the evening at which the markdown is applied
const freshnessAt = (p) => 0.92 - p * 0.57;

const BEATS = [
  { from: 0, title: 'The batch arrives', body: 'Ten bags of spinach come in from the stock system, expiring tonight. Full price, ₹40.' },
  { from: 0.18, title: 'Freshness drops', body: 'Hour by hour the recorded freshness falls, and the estimate of what will sell at full price is updated.' },
  { from: DECIDE_AT - 0.06, title: 'A price, with a reason', body: 'The store’s policy suggests a markdown and shows why: freshness, stock on hand, recent sales.' },
  { from: DECIDE_AT + 0.04, title: 'One tap', body: 'The manager applies it. The new price reaches the storefront once, through an outbox that survives retries.' },
  { from: 0.8, title: 'What happened is kept', body: 'At close, units sold and wasted are recorded against the decision, so tomorrow’s suggestion starts from evidence.' },
];

function clock(p) {
  const minutes = Math.min(1439, 18 * 60 + Math.round(p * 6 * 60));
  return `${String(Math.floor(minutes / 60)).padStart(2, '0')}:${String(minutes % 60).padStart(2, '0')}`;
}

function OneEvening() {
  const ref = useRef(null);
  const { scrollYProgress } = useScroll({ target: ref, offset: ['start start', 'end end'] });
  const [p, setP] = useState(0);
  useEffect(() => scrollYProgress.on('change', (v) => setP(Math.min(1, Math.max(0, v)))), [scrollYProgress]);

  const decisionFreshness = Number(freshnessAt(DECIDE_AT).toFixed(2));
  const decisionPrice = useMemo(() => suggestedPrice(BASE_PRICE, decisionFreshness), [decisionFreshness]);
  const decisionDiscount = Math.round(freshnessDiscount(decisionFreshness) * 100);
  const decided = p >= DECIDE_AT;
  const freshness = freshnessAt(p);
  const sold = p < DECIDE_AT ? Math.round((p / DECIDE_AT) * 2) : 2 + Math.round(((p - DECIDE_AT) / (1 - DECIDE_AT)) * 7);
  const beat = [...BEATS].reverse().find((b) => p >= b.from) || BEATS[0];
  const hoursLeft = Math.max(0, 6 - p * 6);
  const segments = Math.round(freshness * 10);

  return (
    <section id="tonight" ref={ref} className="relative h-[460vh] border-t border-foreground">
      <div className="sticky top-14 flex h-[calc(100svh-3.5rem)] flex-col overflow-hidden">
        <div className="mx-auto grid w-full max-w-[1440px] flex-1 grid-cols-1 content-center items-center gap-8 px-5 md:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] md:px-8">
          <div>
            <p className="eyebrow">One evening, one batch</p>
            <p className="mt-2 font-sign text-[clamp(4.5rem,9vw,9.5rem)] font-black leading-[0.8] tabular-nums">{clock(p)}</p>
            <div className="mt-6 h-1.5 w-full max-w-sm bg-foreground/10">
              <div className="h-full bg-foreground" style={{ width: `${p * 100}%` }} />
            </div>
            <p className="mt-2 font-mono text-[11px] uppercase tracking-[0.12em] text-muted-foreground">{hoursLeft.toFixed(1)} h to expiry</p>
          </div>

          <div className="order-3 md:order-none">
            <div className="relative w-[min(88vw,360px)] border border-foreground bg-card shadow-label">
              <div className="border-b border-foreground/15 px-5 py-4">
                <p className="eyebrow">Example store · Produce</p>
                <p className="mt-1 text-lg font-semibold">Spinach 250 g</p>
              </div>
              <div className="flex min-h-[150px] items-center px-5 py-6">
                <AnimatePresence mode="wait" initial={false}>
                  {decided ? (
                    <motion.div key="marked" initial={{ scale: 1.6, rotate: -14, opacity: 0 }} animate={{ scale: 1, rotate: 0, opacity: 1 }} transition={{ type: 'spring', stiffness: 520, damping: 22 }}>
                      <PriceTag was={BASE_PRICE} now={decisionPrice} size="lg" />
                    </motion.div>
                  ) : (
                    <motion.p key="full" exit={{ opacity: 0.3 }} className="font-sign text-7xl font-black leading-none">₹{BASE_PRICE}</motion.p>
                  )}
                </AnimatePresence>
                {decided && <span className="ml-auto self-start border border-ink-950 bg-coral-500 px-2 py-1 font-mono text-[11px] font-semibold text-white">−{decisionDiscount}%</span>}
              </div>
              <div className="border-t border-dashed border-foreground/40" />
              <div className="space-y-3 px-5 py-4 font-mono text-[12px]">
                <div>
                  <div className="flex justify-between"><span className="text-muted-foreground">Freshness</span><span>{Math.round(freshness * 100)}%</span></div>
                  <div className="mt-1.5 grid grid-cols-10 gap-0.5">
                    {Array.from({ length: 10 }, (_, i) => (
                      <span key={i} className={`h-2 ${i < segments ? (freshness > 0.6 ? 'bg-fresh' : freshness > 0.45 ? 'bg-amber-400' : 'bg-coral-500') : 'bg-foreground/10'}`} />
                    ))}
                  </div>
                </div>
                <div className="flex justify-between"><span className="text-muted-foreground">Sold</span><span>{sold} of {UNITS}</span></div>
                <div className="flex justify-between"><span className="text-muted-foreground">Status</span><span>{p > 0.97 ? `Closed · ${UNITS - sold} wasted` : decided ? 'Marked down' : 'Full price'}</span></div>
              </div>
            </div>
            <p className="mt-3 max-w-[360px] font-mono text-[10.5px] uppercase leading-relaxed tracking-[0.08em] text-muted-foreground">
              Illustration of one batch. The price comes from the real freshness rule; the sales are made up.
            </p>
          </div>

          <div className="md:pl-6">
            <AnimatePresence mode="wait">
              <motion.div key={beat.title} initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -10 }} transition={{ duration: 0.35, ease: EASE }}>
                <p className="font-mono text-[11px] uppercase tracking-[0.14em] text-muted-foreground">
                  {String(BEATS.indexOf(beat) + 1).padStart(2, '0')} / {String(BEATS.length).padStart(2, '0')}
                </p>
                <h3 className="mt-2 font-sign text-[clamp(2.25rem,3.6vw,3.25rem)] font-extrabold uppercase leading-[0.9]">{beat.title}</h3>
                <p className="mt-4 max-w-sm text-[15px] leading-relaxed text-muted-foreground">{beat.body}</p>
              </motion.div>
            </AnimatePresence>
          </div>
        </div>
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* The rule, live                                                      */
/* ------------------------------------------------------------------ */

function RuleCurve({ freshness }) {
  const points = Array.from({ length: 101 }, (_, i) => {
    const f = i / 100;
    return `${f * 300},${120 - (freshnessDiscount(f) * 120) / 0.85}`;
  }).join(' ');
  const d = freshnessDiscount(freshness);
  return (
    <svg viewBox="-8 -8 316 150" className="w-full" role="img" aria-label="The discount falls as recorded freshness rises">
      <line x1="0" y1="120" x2="300" y2="120" className="stroke-foreground/30" />
      <line x1="0" y1="0" x2="0" y2="120" className="stroke-foreground/30" />
      <polyline points={points} fill="none" className="stroke-foreground" strokeWidth="2" />
      <line x1={freshness * 300} y1="0" x2={freshness * 300} y2="120" className="stroke-coral-500" strokeDasharray="3 3" />
      <rect x={freshness * 300 - 6} y={120 - (d * 120) / 0.85 - 6} width="12" height="12" className="fill-sticker-400 stroke-ink-950" />
      <text x="300" y="138" textAnchor="end" className="fill-muted-foreground font-mono text-[9px]">freshness →</text>
      <text x="4" y="8" className="fill-muted-foreground font-mono text-[9px]">discount</text>
    </svg>
  );
}

function RuleDemo() {
  const [freshness, setFreshness] = useState(0.62);
  const [price, setPrice] = useState(60);
  const discount = freshnessDiscount(freshness);
  const now = suggestedPrice(price, freshness);

  return (
    <section id="rule" className="border-t border-foreground">
      <div className="mx-auto grid max-w-[1440px] gap-10 px-5 py-24 md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] md:gap-16 md:px-8">
        <div>
          <p className="eyebrow">Try the rule</p>
          <h2 className="mt-3 font-sign text-[clamp(3rem,6vw,5.5rem)] font-black uppercase leading-[0.88]">
            The same rule <span className="font-serif font-normal normal-case italic">the queue uses,</span> in your browser.
          </h2>
          <p className="mt-5 max-w-md text-[15px] leading-relaxed text-muted-foreground">
            Stores on the freshness rule discount by recorded freshness alone. Stores on the inventory-aware plan also weigh stock on hand and recent sales; that needs a store’s history, so it isn’t shown here.
          </p>
          <div className="mt-10 space-y-8">
            <label className="block">
              <span className="flex justify-between font-mono text-[12px] uppercase tracking-[0.1em]"><span>Recorded freshness</span><span>{Math.round(freshness * 100)}%</span></span>
              <input type="range" min="0" max="1" step="0.01" value={freshness} onChange={(e) => setFreshness(Number(e.target.value))} className="mt-3 w-full accent-coral-500" />
            </label>
            <label className="block">
              <span className="flex justify-between font-mono text-[12px] uppercase tracking-[0.1em]"><span>Full price</span><span>₹{price}</span></span>
              <input type="range" min="10" max="400" step="5" value={price} onChange={(e) => setPrice(Number(e.target.value))} className="mt-3 w-full accent-coral-500" />
            </label>
          </div>
        </div>
        <div className="flex flex-col justify-between border border-foreground bg-card p-6 shadow-label md:p-8">
          <div className="flex items-start justify-between gap-4">
            <div>
              <p className="eyebrow">Suggested price</p>
              <div className="mt-4 min-h-[88px]">
                {discount > 0 ? <PriceTag was={price} now={now} size="lg" /> : <p className="font-sign text-7xl font-black leading-none">₹{price}</p>}
              </div>
            </div>
            <p className="text-right font-mono text-[12px] uppercase tracking-[0.1em]">
              {discount > 0 ? <span className="bg-coral-500 px-2 py-1 text-white">−{Math.round(discount * 100)}%</span> : <span className="text-fresh">No markdown</span>}
            </p>
          </div>
          <div className="mt-8"><RuleCurve freshness={freshness} /></div>
          <p className="mt-4 font-mono text-[11px] leading-relaxed text-muted-foreground">
            discount = 1 / (1 + e^(7.5 · (freshness − 0.52))); none at 90% freshness or above; capped at 85%.
          </p>
        </div>
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* What's inside, evidence, close                                      */
/* ------------------------------------------------------------------ */

const INSIDE = [
  ['Two policies, one queue', 'A freshness rule, and an inventory-aware plan that weighs stock on hand and recent sales. Each store runs one; the other is computed in shadow.'],
  ['Applied once', 'Applying a price is one database transaction with an outbox entry, so a retry never sends it twice.'],
  ['Every decision kept', 'Suggested, applied or dismissed, and what sold. Outcomes are reported as observed, not as a causal comparison.'],
  ['Says when it doesn’t know', 'Products without enough sales history fall back to the rule, and the queue says so.'],
];

const EVIDENCE = [
  ['33.0% vs 36.1%', 'demand-forecast error (WAPE): gradient-boosted model vs the best simple baseline, 8.6% lower', 'FreshRetailNet-50K · 50,000 perishable series · held-out final week'],
  ['1.4% vs 16.8%', 'median profit left on the table (regret, % of batch value): inventory-aware plan vs age-only rule', 'Simulation on generated batches'],
  ['24 ms', 'p50 to build a store’s decision queue', 'Local load test, one client'],
];

function Inside() {
  return (
    <section className="border-t border-foreground">
      <div className="mx-auto max-w-[1440px] px-5 py-24 md:px-8">
        <p className="eyebrow">What’s inside</p>
        <div className="mt-8 grid border-l border-t border-foreground md:grid-cols-2">
          {INSIDE.map(([title, body], i) => (
            <motion.div
              key={title}
              initial={{ opacity: 0, y: 20 }}
              whileInView={{ opacity: 1, y: 0 }}
              viewport={{ once: true, margin: '-80px' }}
              transition={{ delay: 0.05 * i, duration: 0.5, ease: EASE }}
              className="group border-b border-r border-foreground p-8 transition-colors duration-200 hover:bg-sticker-400 hover:text-ink-950"
            >
              <p className="font-mono text-[11px] text-muted-foreground group-hover:text-ink-950">{String(i + 1).padStart(2, '0')}</p>
              <h3 className="mt-6 font-sign text-4xl font-extrabold uppercase leading-none">{title}</h3>
              <p className="mt-4 max-w-md text-[15px] leading-relaxed text-muted-foreground group-hover:text-ink-950/80">{body}</p>
            </motion.div>
          ))}
        </div>
      </div>
    </section>
  );
}

function Evidence() {
  return (
    <section id="evidence" className="border-t border-foreground bg-foreground text-background">
      <div className="mx-auto max-w-[1440px] px-5 py-24 md:px-8">
        <p className="font-mono text-[11px] uppercase tracking-[0.14em] opacity-60">Evidence, with how it was measured</p>
        <div className="mt-10 divide-y divide-background/20 border-y border-background/20">
          {EVIDENCE.map(([value, what, how]) => (
            <div key={value} className="grid gap-2 py-8 md:grid-cols-[minmax(0,1.1fr)_minmax(0,1.2fr)_minmax(0,0.8fr)] md:items-baseline md:gap-8">
              <p className="font-sign text-[clamp(3rem,6.5vw,6rem)] font-black uppercase leading-none">{value}</p>
              <p className="text-lg">{what}</p>
              <p className="font-mono text-[11px] uppercase leading-relaxed tracking-[0.1em] opacity-60">{how}</p>
            </div>
          ))}
        </div>
        <p className="mt-8 max-w-2xl text-sm opacity-70">
          No store has run Darkstori in production yet. These are offline, simulation and engineering results, not field results, and they are labelled that way everywhere they appear.
        </p>
      </div>
    </section>
  );
}

function Close() {
  return (
    <section className="border-t border-foreground">
      <Link to="/login?mode=demo" className="group block">
        <div className="mx-auto flex max-w-[1440px] items-end justify-between gap-6 px-5 py-20 transition-colors duration-300 group-hover:bg-sticker-400 group-hover:text-ink-950 md:px-8">
          <p className="font-sign text-[clamp(3.5rem,10vw,10rem)] font-black uppercase leading-[0.85]">
            Price it<br />before midnight
          </p>
          <ArrowUpRight className="h-[clamp(3rem,8vw,8rem)] w-[clamp(3rem,8vw,8rem)] shrink-0 transition-transform duration-300 group-hover:-translate-y-2 group-hover:translate-x-2" strokeWidth={1.25} />
        </div>
      </Link>
      <footer className="border-t border-foreground">
        <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-4 px-5 py-6 font-mono text-[11px] uppercase tracking-[0.1em] text-muted-foreground md:px-8">
          <Wordmark size={20} />
          <span>Built for dark-store managers in India</span>
          <Link to="/login" className="hover:text-foreground hover:underline">Sign in</Link>
        </div>
      </footer>
    </section>
  );
}

export default function LandingPage() {
  // The API sleeps when idle; a no-op request now means it is awake by the
  // time a visitor reaches sign-in.
  useEffect(() => { api.prewarm(); }, []);
  return (
    <div className="min-h-screen bg-background text-foreground">
      <LandingNav />
      <main>
        <Hero />
        <OneEvening />
        <RuleDemo />
        <Inside />
        <Evidence />
        <Close />
      </main>
    </div>
  );
}
