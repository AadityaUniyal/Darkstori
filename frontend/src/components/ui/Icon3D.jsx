/**
 * A lucide icon on a flat, square label tile (the IconBox look at several
 * sizes). The name and props are kept for existing callers; `interactive` is
 * accepted but no longer tilts the tile.
 */
const TONES = {
  brand: 'text-fresh',
  fresh: 'text-fresh',
  azure: 'text-azure-700 dark:text-azure-300',
  amber: 'text-amber-700 dark:text-amber-300',
  coral: 'text-coral-600 dark:text-coral-400',
  sticker: 'text-sticker-700 dark:text-sticker-300',
  ink: 'text-foreground',
};

const SIZES = { sm: [32, 15], md: [44, 20], lg: [64, 28], xl: [88, 38] };

// eslint-disable-next-line no-unused-vars
export default function Icon3D({ icon: Icon, tone = 'brand', size = 'md', interactive = true, className = '' }) {
  const [box, glyph] = SIZES[size] || SIZES.md;
  return (
    <span
      aria-hidden="true"
      className={`inline-grid shrink-0 place-items-center border border-foreground/20 bg-background ${TONES[tone] || TONES.brand} ${className}`}
      style={{ width: box, height: box }}
    >
      {Icon && <Icon size={glyph} strokeWidth={1.75} />}
    </span>
  );
}
