import { useState, useEffect } from 'react';
import { motion } from 'framer-motion';
import { Send, X, RefreshCw, Copy, Check } from 'lucide-react';
import { toast } from 'sonner';
import { api } from '../services/api';
import { Button, Pill } from './ui/page';

const labelClass = 'eyebrow block';
const inputClass = 'h-9 w-full min-w-0 flex-1 border border-foreground/30 bg-background px-3 font-mono text-xs text-foreground outline-none transition-colors placeholder:text-muted-foreground focus:border-foreground';

const PLATFORMS = [
  { id: 'shopify', label: 'Shopify Plus / Headless' },
  { id: 'nextjs', label: 'Custom Next.js / React' },
  { id: 'woocommerce', label: 'WooCommerce / POS' },
  { id: 'blinkit_merchant', label: 'Blinkit Merchant API' },
  { id: 'zepto_dark', label: 'Zepto Dark Partner' },
  { id: 'custom_webhook', label: 'Custom REST webhook' },
];

const EVENTS = [
  { key: 'priceUpdate', label: 'inventory.price_update', desc: 'Push each applied markdown price' },
  { key: 'stockout', label: 'inventory.stockout', desc: 'Push when shelf stock reaches 0 units' },
  { key: 'orderDispatched', label: 'order.dispatched', desc: 'Notify the storefront when an order leaves' },
  { key: 'expiryAlert', label: 'resilience.expiry_alert', desc: 'Alert the store manager 2 h before expiry' },
];

const STORAGE_KEY = 'darkstor_storefront_config';

// 32 random bytes from the browser's CSPRNG. There is deliberately no fallback:
// a signing secret must never come from a predictable source such as the clock.
const generateSecureSecret = () => {
  const bytes = new Uint8Array(32);
  globalThis.crypto.getRandomValues(bytes);
  return 'whsec_in_' + Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
};

// Only non-secret settings are kept in the browser. Versions before this one
// also wrote the signing secret here, so anything else found is dropped.
const SAFE_CONFIG_KEYS = ['platform', 'webhookUrl', 'events', 'updatedAt'];

const loadSavedConfig = () => {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null');
    if (!saved || typeof saved !== 'object') return null;
    const safe = Object.fromEntries(SAFE_CONFIG_KEYS.filter((k) => k in saved).map((k) => [k, saved[k]]));
    if (Object.keys(saved).some((k) => !SAFE_CONFIG_KEYS.includes(k))) {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(safe));
    }
    return safe;
  } catch {
    return null;
  }
};

/**
 * The workspace's inbound signing secret: admins create or rotate it here and
 * see it once; the server keeps it encrypted and never returns it again.
 */
export function InboundSigningSecret() {
  const [status, setStatus] = useState(null);
  const [revealed, setRevealed] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    api.getInboundSigningStatus().then((data) => live && setStatus(data)).catch(() => live && setStatus(false));
    return () => { live = false; };
  }, []);
  if (status === false) {
    return <p className="mt-2 text-[11px] text-muted-foreground">An admin of this workspace manages its signing secret.</p>;
  }
  if (!status) return null;
  const rotate = async () => {
    setBusy(true);
    try {
      const data = await api.rotateInboundSigningSecret();
      setStatus(data);
      setRevealed(data.secret);
      toast.success('New signing secret created. The old one no longer verifies.');
    } catch (error) {
      toast.error(error?.response?.data?.detail || 'Could not rotate the signing secret');
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="mt-3 border-t border-dashed border-foreground/25 pt-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="font-mono text-[11px] text-foreground">
          Organization {status.organization_id} · {status.configured
            ? `secret set${status.rotated_at ? ` ${new Date(status.rotated_at).toLocaleDateString()}` : ''}`
            : 'no secret yet: inbound webhooks are refused'}
        </p>
        <Button variant="secondary" size="sm" onClick={rotate} disabled={busy}>
          <RefreshCw size={12} /> {status.configured ? 'Rotate secret' : 'Create secret'}
        </Button>
      </div>
      {revealed && (
        <div className="mt-2">
          <input type="text" readOnly value={revealed} aria-label="New inbound signing secret" className={`${inputClass} select-all`} />
          <p className="mt-1 text-[11px] text-coral-600 dark:text-coral-400">Copy it now; it is not shown again.</p>
        </div>
      )}
    </div>
  );
}

export default function StorefrontSettingsModal({ isOpen, onClose }) {
  const [platform, setPlatform] = useState('shopify');
  const [webhookUrl, setWebhookUrl] = useState('https://storefront.example.com/webhooks/darkstori');
  const [hmacSecret, setHmacSecret] = useState(() => generateSecureSecret());
  const [copiedKey, setCopiedKey] = useState(false);
  const [copiedInbound, setCopiedInbound] = useState(false);
  const [isPinging, setIsPinging] = useState(false);
  const [testResult, setTestResult] = useState(null);

  // Subscribed events
  const [events, setEvents] = useState({
    priceUpdate: true,
    stockout: true,
    orderDispatched: true,
    expiryAlert: false,
  });

  useEffect(() => {
    const saved = loadSavedConfig();
    if (saved?.platform) setPlatform(saved.platform);
    if (saved?.webhookUrl) setWebhookUrl(saved.webhookUrl);
    if (saved?.events) setEvents(saved.events);
  }, [isOpen]);

  if (!isOpen) return null;

  const handleCopySecret = () => {
    navigator.clipboard.writeText(hmacSecret);
    setCopiedKey(true);
    toast.success('HMAC Secret copied to clipboard');
    setTimeout(() => setCopiedKey(false), 2000);
  };

  const handleCopyInboundUrl = () => {
    const origin = typeof window !== 'undefined' ? window.location.origin : 'https://darkstori.onrender.com';
    const inboundUrl = `${origin}/api/v1/ingestion/storefront/webhook/receive`;
    navigator.clipboard.writeText(inboundUrl);
    setCopiedInbound(true);
    toast.success('Inbound Webhook Receiver URL copied to clipboard');
    setTimeout(() => setCopiedInbound(false), 2000);
  };

  const handleGenerateSecret = () => {
    const fresh = generateSecureSecret();
    setHmacSecret(fresh);
    toast.info('Generated new cryptographically secure HMAC Secret Key.');
  };

  const handleTestPing = async () => {
    setIsPinging(true);
    setTestResult(null);
    try {
      const res = await api.testStorefrontWebhook({
        webhook_url: webhookUrl,
        hmac_secret: hmacSecret,
        event_type: 'inventory.price_update',
        payload: {
          sku: 'SKU-AMUL-500ML',
          name: 'Amul Taaza Toned Milk 500ml',
          base_price: 27.0,
          current_price: 27.0,
          discount_pct: 0,
          inventory_available: 184,
          out_of_stock: false,
          pincode: '560038',
          hub_id: 'BLR-INDIRANAGAR-04'
        }
      });
      setTestResult(res);
      if (res.status === 'delivered') {
        toast.success(`Webhook test delivered successfully! Status: ${res.status_code}`);
      } else if (res.status === 'simulated') {
        toast.info(`Webhook verified & simulated: ${res.detail}`);
      } else {
        toast.warning(`Webhook endpoint responded with HTTP ${res.status_code}`);
      }
    } catch (e) {
      toast.error(e?.response?.data?.detail || 'Failed to ping storefront webhook endpoint');
      setTestResult({
        status: 'error',
        status_code: 500,
        detail: e?.message || 'Network request failed'
      });
    } finally {
      setIsPinging(false);
    }
  };

  const handleSave = () => {
    // The signing secret is never persisted in the browser.
    const config = {
      platform,
      webhookUrl,
      events,
      updatedAt: new Date().toISOString()
    };
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(config));
    } catch {
      // Storage unavailable
    }
    toast.success('Storefront settings saved. The signing secret is not stored in this browser.');
    onClose();
  };

  const inboundUrl = typeof window !== 'undefined'
    ? `${window.location.origin}/api/v1/ingestion/storefront/webhook/receive`
    : 'https://darkstori.onrender.com/api/v1/ingestion/storefront/webhook/receive';

  return (
    <div className="fixed inset-0 z-[1000] flex items-start justify-center overflow-y-auto bg-foreground/40 p-4" onClick={onClose}>
      <motion.div
        role="dialog"
        aria-modal="true"
        aria-labelledby="storefront-title"
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.22, ease: [0.2, 0.9, 0.1, 1] }}
        className="relative my-8 w-full max-w-2xl border border-foreground bg-background text-foreground shadow-label"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3 border-b border-foreground px-6 py-4">
          <div>
            <p className="eyebrow">Settings · integrations</p>
            <h3 id="storefront-title" className="mt-1 font-sign text-3xl font-extrabold uppercase leading-none">Webhooks &amp; integrations</h3>
            <p className="mt-1.5 text-xs text-muted-foreground">Where applied markdown prices are sent, and how your storefront talks back.</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close settings"
            className="grid h-8 w-8 shrink-0 place-items-center text-muted-foreground transition-colors hover:bg-foreground/[0.06] hover:text-foreground"
          >
            <X size={18} />
          </button>
        </div>

        <div className="max-h-[70vh] space-y-6 overflow-y-auto px-6 py-5">
          <section>
            <p className={labelClass}>Storefront platform</p>
            <div className="mt-2 grid grid-cols-2 border-l border-t border-foreground/20 sm:grid-cols-3">
              {PLATFORMS.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  aria-pressed={platform === item.id}
                  onClick={() => setPlatform(item.id)}
                  className={`relative border-b border-r border-foreground/20 px-3 py-2.5 text-left text-xs font-medium transition-colors ${
                    platform === item.id ? 'bg-foreground text-background' : 'text-foreground hover:bg-foreground/[0.05]'
                  }`}
                >
                  {item.label}
                </button>
              ))}
            </div>
          </section>

          <section className="space-y-4">
            <div className="border border-foreground/20 bg-card p-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className={labelClass}>Darkstori inbound receiver</p>
                <Pill tone="ink">HMAC-SHA256 verified</Pill>
              </div>
              <div className="mt-2 flex items-center gap-2">
                <input type="text" readOnly value={inboundUrl} aria-label="Inbound receiver URL" className={`${inputClass} select-all`} />
                <Button variant="secondary" size="sm" onClick={handleCopyInboundUrl} className="h-9 shrink-0">
                  {copiedInbound ? <Check size={14} /> : <Copy size={14} />} {copiedInbound ? 'Copied' : 'Copy'}
                </Button>
              </div>
              <p className="mt-2 text-[11px] leading-relaxed text-muted-foreground">
                Point your order webhooks here. Each request carries <code className="font-mono text-foreground">X-Darkstori-Organization</code> and{' '}
                <code className="font-mono text-foreground">X-Darkstori-Signature: t=&lt;unix&gt;,v1=&lt;HMAC-SHA256 of &quot;t.org.body&quot;&gt;</code>,
                signed with your workspace’s own secret. Signatures older than 5 minutes are refused.
              </p>
              <InboundSigningSecret />
            </div>

            <label className="block">
              <span className={labelClass}>Outbound webhook URL (POST)</span>
              <input
                type="url"
                value={webhookUrl}
                onChange={(e) => setWebhookUrl(e.target.value)}
                placeholder="https://storefront.example.com/webhooks/darkstori"
                className={`${inputClass} mt-1.5`}
              />
            </label>

            <div>
              <div className="flex items-center justify-between">
                <label htmlFor="hmac-secret" className={labelClass}>HMAC SHA-256 signing secret</label>
                <button
                  type="button"
                  onClick={handleGenerateSecret}
                  className="inline-flex items-center gap-1 font-mono text-[10.5px] uppercase tracking-[0.08em] text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
                >
                  <RefreshCw size={11} /> Generate new
                </button>
              </div>
              <div className="mt-1.5 flex items-center gap-2">
                <input
                  id="hmac-secret"
                  type="text"
                  value={hmacSecret}
                  onChange={(e) => setHmacSecret(e.target.value)}
                  className={inputClass}
                />
                <Button variant="secondary" size="sm" onClick={handleCopySecret} className="h-9 shrink-0">
                  {copiedKey ? <Check size={14} /> : <Copy size={14} />} {copiedKey ? 'Copied' : 'Copy'}
                </Button>
              </div>
            </div>
          </section>

          <section>
            <p className={labelClass}>Event subscriptions</p>
            <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
              {EVENTS.map((ev) => (
                <label
                  key={ev.key}
                  className={`flex cursor-pointer items-start gap-2.5 border px-3 py-2.5 transition-colors ${
                    events[ev.key] ? 'border-foreground bg-card' : 'border-foreground/20 hover:border-foreground/50'
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={events[ev.key]}
                    onChange={(e) => setEvents({ ...events, [ev.key]: e.target.checked })}
                    className="mt-0.5 h-3.5 w-3.5 accent-[#0A1018] dark:accent-[#F5F2EA]"
                  />
                  <span>
                    <span className="block font-mono text-[11px] font-semibold text-foreground">{ev.label}</span>
                    <span className="block text-[11px] text-muted-foreground">{ev.desc}</span>
                  </span>
                </label>
              ))}
            </div>
          </section>


          <section className="border border-dashed border-foreground/35 p-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className={labelClass}>Test the outbound webhook</p>
              <Button variant="secondary" size="sm" onClick={handleTestPing} disabled={isPinging}>
                <Send size={12} className={isPinging ? 'animate-pulse' : ''} /> {isPinging ? 'Testing…' : 'Send test ping'}
              </Button>
            </div>

            {testResult && (
              <div className="mt-3 space-y-1 border-t border-dashed border-foreground/25 pt-3 font-mono text-[11px]">
                <div className="flex items-center justify-between">
                  <span className="text-muted-foreground">
                    Status <strong className={testResult.status_code === 200 ? 'text-fresh' : 'text-amber-700 dark:text-amber-300'}>{testResult.status_code} ({testResult.status})</strong>
                  </span>
                  {testResult.latency_ms && <span className="tabular-nums text-muted-foreground">{testResult.latency_ms} ms</span>}
                </div>
                <div className="truncate text-[10.5px] text-muted-foreground">Target: {testResult.target_url}</div>
                {testResult.hmac_signature && (
                  <div className="truncate text-[10.5px] text-muted-foreground">X-Darkstori-Signature: {testResult.hmac_signature.slice(0, 32)}…</div>
                )}
                <div className="pt-1 text-[10.5px] text-foreground">{testResult.detail}</div>
              </div>
            )}
          </section>
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-foreground/15 px-6 py-4">
          <Button variant="ghost" size="sm" onClick={onClose}>Cancel</Button>
          <Button variant="primary" size="sm" onClick={handleSave}>Save settings</Button>
        </div>
      </motion.div>
    </div>
  );
}
