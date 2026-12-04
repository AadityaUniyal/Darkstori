/**
 * Deterministic generated avatar: a square label tile with the person's
 * initials in signage type, on one of a few flat brand tones. Same name, same
 * tile; nothing is fetched from a third party, so no user data leaves the app.
 */
// Neutral tones only: sticker yellow, coral and amber carry meaning elsewhere.
const TONES = [
  'bg-brand-200 text-ink-950',
  'bg-azure-200 text-ink-950',
  'bg-paper-300 text-ink-950',
  'bg-ink-200 text-ink-950',
  'bg-paper-200 text-ink-950',
];

function hash(text) {
  let h = 2166136261;
  for (let i = 0; i < text.length; i += 1) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

export function initials(name = '') {
  const clean = name.replace(/@.*/, '').replace(/[._-]+/g, ' ').trim();
  const parts = clean.split(/\s+/).filter(Boolean);
  if (parts.length === 0) return '?';
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

export default function Avatar({ name = '', size = 36, status, className = '' }) {
  const tone = TONES[hash(name || '?') % TONES.length];
  return (
    <span className={`relative inline-block shrink-0 ${className}`} style={{ width: size, height: size }}>
      <span
        className={`grid h-full w-full place-items-center rounded-sm border border-ink-950 font-sign font-extrabold uppercase leading-none ${tone}`}
        style={{ fontSize: Math.max(11, size * 0.46) }}
        aria-hidden="true"
      >
        {initials(name)}
      </span>
      {status && (
        <span
          className={`absolute -bottom-0.5 -right-0.5 border-2 border-background ${status === 'online' ? 'bg-fresh' : 'bg-muted-foreground'}`}
          style={{ width: size * 0.3, height: size * 0.3 }}
        />
      )}
    </span>
  );
}
