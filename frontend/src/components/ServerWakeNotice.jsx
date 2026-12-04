import { useEffect, useState } from 'react';
import { useServerStatus } from '../stores/serverStatusStore';

/**
 * Shown while the API looks asleep (see services/api.js). The backend runs on
 * a free host that idles out; the first request after a quiet spell can take
 * up to a minute. Disappears on the next successful response.
 *
 * placement "app": a strip fixed under the top bar.
 * placement "inline": a ruled note in the page flow (login page).
 */
export default function ServerWakeNotice({ placement = 'app' }) {
  const waking = useServerStatus((state) => state.waking);
  const retrying = useServerStatus((state) => state.retrying);
  const since = useServerStatus((state) => state.since);
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (!waking) return undefined;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [waking]);

  if (!waking) return null;
  const seconds = since ? Math.max(0, Math.round((now - since) / 1000)) : 0;

  const body = (
    <>
      <span aria-hidden className="h-2 w-2 shrink-0 animate-pulse border border-amber-500 bg-amber-400 motion-reduce:animate-none" />
      <span className="font-semibold text-foreground">Server waking up</span>
      <span className="text-muted-foreground">
        The free host sleeps when idle; the first request can take up to a minute.
        {retrying ? ' Retrying automatically.' : ' Still waiting for a reply.'}
      </span>
      <span className="ml-auto shrink-0 tabular-nums text-muted-foreground">{seconds}s</span>
    </>
  );

  if (placement === 'inline') {
    return (
      <div role="status" aria-live="polite" className="flex flex-wrap items-center gap-x-2.5 gap-y-1 border border-foreground/25 border-l-4 border-l-amber-400 bg-card px-3.5 py-2.5 font-mono text-[11px] uppercase leading-relaxed tracking-[0.06em]">
        {body}
      </div>
    );
  }

  return (
    <div
      role="status"
      aria-live="polite"
      className="fixed inset-x-0 top-[var(--topbar-height)] z-40 flex flex-wrap items-center gap-x-2.5 gap-y-1 border-b border-foreground bg-background px-4 py-2 font-mono text-[11px] uppercase leading-relaxed tracking-[0.06em] md:px-5"
    >
      {body}
    </div>
  );
}
