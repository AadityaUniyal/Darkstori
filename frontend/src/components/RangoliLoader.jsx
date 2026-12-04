import { motion, useReducedMotion } from 'framer-motion';
import { LogoMark } from './brand/Logo';

/** Route-level loading state: the price-tag mark and a mono "Loading" line with a stepping rule. */
export default function RangoliLoader({ label = 'Loading' }) {
  const reduce = useReducedMotion();
  return (
    <div className="flex min-h-[50vh] w-full flex-col items-center justify-center gap-4 text-foreground" role="status" aria-live="polite">
      <motion.div
        animate={reduce ? undefined : { rotate: [0, -6, 0] }}
        transition={{ duration: 1.2, repeat: Infinity, ease: [0.2, 0.9, 0.1, 1] }}
      >
        <LogoMark size={44} />
      </motion.div>
      <div className="flex flex-col items-center gap-2">
        <p className="font-mono text-[11px] font-medium uppercase tracking-[0.18em] text-muted-foreground">{label}…</p>
        <span className="relative block h-[3px] w-24 overflow-hidden bg-foreground/10">
          {!reduce && (
            <motion.span
              className="absolute inset-y-0 w-8 bg-foreground"
              animate={{ x: [-32, 96] }}
              transition={{ duration: 1.1, repeat: Infinity, ease: 'linear' }}
            />
          )}
        </span>
      </div>
    </div>
  );
}
