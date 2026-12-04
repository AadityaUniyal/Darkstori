/**
 * Shared page building blocks in the "shelf label" language: hairline rules,
 * square corners, signage numerals, mono labels. Every screen is built from
 * these so the whole app reads as one printed system.
 */

const TONE_TEXT = {
  ink: 'text-foreground',
  brand: 'text-fresh',
  fresh: 'text-fresh',
  coral: 'text-coral-600 dark:text-coral-400',
  amber: 'text-amber-700 dark:text-amber-300',
  sticker: 'text-sticker-700 dark:text-sticker-300',
  azure: 'text-azure-700 dark:text-azure-300',
};

export function IconBox({ icon: Icon, tone = 'ink', size = 18, className = '' }) {
  if (!Icon) return null;
  return (
    <span className={`grid h-9 w-9 shrink-0 place-items-center border border-foreground/20 bg-background ${TONE_TEXT[tone] || TONE_TEXT.ink} ${className}`}>
      <Icon size={size} strokeWidth={1.75} aria-hidden />
    </span>
  );
}

export function PageHeader({ eyebrow, title, description, actions, badge, index }) {
  // No entrance animation: in the signed-in app headings render settled, so
  // nothing reads washed out while a page loads.
  return (
    <header className="mb-8 border-b border-foreground/15 pb-6">
      <div className="flex flex-wrap items-end justify-between gap-6">
        <div className="min-w-0">
          <p className="eyebrow flex items-center gap-3">
            {index && <span className="text-foreground">{index}</span>}
            {eyebrow}
          </p>
          <div className="mt-2 flex flex-wrap items-baseline gap-3">
            <h1
              className="font-sign text-[clamp(2.6rem,5vw,4.25rem)] font-extrabold uppercase leading-[0.9] tracking-[-0.01em] text-foreground"
            >
              {title}
            </h1>
            {badge}
          </div>
          {description && <p className="mt-3 max-w-2xl text-[15px] leading-relaxed text-muted-foreground">{description}</p>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
    </header>
  );
}

export function Panel({ title, description, actions, children, className = '', padded = true, index }) {
  return (
    <section className={`sheet ${className}`}>
      {(title || actions) && (
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-foreground/15 px-5 py-3.5">
          <div className="min-w-0">
            {title && (
              <h2 className="flex items-baseline gap-2.5 text-[15px] font-semibold text-foreground">
                {index && <span className="font-mono text-[11px] font-medium text-muted-foreground">{index}</span>}
                {title}
              </h2>
            )}
            {description && <p className="mt-1 text-[13px] leading-relaxed text-muted-foreground">{description}</p>}
          </div>
          {actions}
        </div>
      )}
      <div className={padded ? 'p-5' : ''}>{children}</div>
    </section>
  );
}

/** A number as it would be printed on a shelf sign: label above, big condensed figure. */
// Tiles render settled (no stagger); an `index` prop from older call sites is ignored.
export function StatTile({ label, value, hint, tone = 'ink', accent }) {
  return (
    <div className="relative border-foreground/15 bg-card px-5 py-4 [&:not(:first-child)]:border-l">
      <p className="eyebrow">{label}</p>
      <p className={`mt-1.5 font-sign text-[2.75rem] font-extrabold leading-none ${TONE_TEXT[tone] || TONE_TEXT.ink}`}>
        {accent ? <span className="bg-sticker-400 px-1.5 text-ink-950">{value}</span> : value}
      </p>
      {hint && <p className="mt-2 text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}

/** A row of StatTiles sharing one ruled frame. */
export function StatStrip({ children, className = '' }) {
  return <div className={`sheet grid grid-cols-2 lg:grid-cols-4 [&>*:nth-child(3)]:max-lg:border-l-0 [&>*:nth-child(n+3)]:max-lg:border-t ${className}`}>{children}</div>;
}

export function Pill({ tone = 'ink', children, className = '' }) {
  const tones = {
    ink: 'border-foreground/25 text-foreground',
    brand: 'border-fresh/40 text-fresh',
    fresh: 'border-fresh/40 text-fresh',
    coral: 'border-coral-500/50 bg-coral-500/10 text-coral-700 dark:text-coral-300',
    amber: 'border-amber-500/50 bg-amber-400/15 text-amber-800 dark:text-amber-200',
    azure: 'border-azure-500/40 text-azure-700 dark:text-azure-300',
    sticker: 'border-ink-950 bg-sticker-400 text-ink-950',
  };
  return (
    <span className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 font-mono text-[10.5px] font-medium uppercase tracking-[0.08em] ${tones[tone] || tones.ink} ${className}`}>
      {children}
    </span>
  );
}

export function Button({ variant = 'secondary', size = 'md', className = '', children, ...props }) {
  const variants = {
    primary: 'bg-foreground text-background shadow-label-sm hover:-translate-x-px hover:-translate-y-px hover:shadow-label active:translate-x-0.5 active:translate-y-0.5 active:shadow-none border border-foreground',
    sticker: 'bg-sticker-400 text-ink-950 border border-ink-950 shadow-label-sm hover:-translate-x-px hover:-translate-y-px hover:shadow-label active:translate-x-0.5 active:translate-y-0.5 active:shadow-none',
    secondary: 'border border-foreground/30 bg-transparent text-foreground hover:border-foreground hover:bg-foreground/[0.04]',
    ghost: 'text-muted-foreground hover:bg-foreground/[0.06] hover:text-foreground',
    danger: 'border border-coral-600 bg-coral-500 text-white hover:bg-coral-600',
  };
  const sizes = { sm: 'h-8 px-3 text-xs', md: 'h-10 px-4 text-[13px]', lg: 'h-12 px-6 text-sm' };
  return (
    <button
      type="button"
      className={`inline-flex items-center justify-center gap-2 font-semibold transition-all duration-150 disabled:pointer-events-none disabled:opacity-45 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background ${variants[variant] || variants.secondary} ${sizes[size]} ${className}`}
      {...props}
    >
      {children}
    </button>
  );
}

export function Skeleton({ className = '' }) {
  return (
    <div
      className={`animate-shimmer bg-foreground/[0.06] ${className}`}
      style={{ backgroundImage: 'linear-gradient(90deg, transparent 0, hsl(var(--foreground) / 0.06) 50%, transparent 100%)', backgroundSize: '800px 100%' }}
    />
  );
}

export function EmptyState({ icon, tone = 'ink', title, children, action }) {
  return (
    <div className="flex flex-col items-center px-6 py-14 text-center">
      {icon && <IconBox icon={icon} tone={tone} size={20} className="h-12 w-12" />}
      <h3 className="mt-5 font-sign text-3xl font-extrabold uppercase leading-none text-foreground">{title}</h3>
      {children && <p className="mt-3 max-w-md text-sm leading-relaxed text-muted-foreground">{children}</p>}
      {action && <div className="mt-6">{action}</div>}
    </div>
  );
}

/**
 * A price as printed on a markdown label: the old price struck through and the
 * new one on a sticker. `size` scales the whole tag.
 */
export function PriceTag({ was, now, size = 'md', className = '' }) {
  const big = { sm: 'text-3xl', md: 'text-5xl', lg: 'text-7xl' }[size];
  const small = { sm: 'text-sm', md: 'text-lg', lg: 'text-2xl' }[size];
  return (
    <span className={`inline-flex items-end gap-2.5 ${className}`}>
      {was != null && <s className={`font-sign font-bold text-muted-foreground decoration-coral-500 decoration-2 ${small}`}>₹{was}</s>}
      <span className={`-rotate-2 border border-ink-950 bg-sticker-400 px-2 pb-0.5 font-sign font-black leading-none text-ink-950 shadow-label-sm ${big}`}>
        ₹{now}
      </span>
    </span>
  );
}
