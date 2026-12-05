import { useEffect, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useMutation } from '@tanstack/react-query';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import { AlertCircle, ArrowLeft, ArrowRight, Eye, EyeOff, Loader2 } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { useRole } from '../context/RoleContext';
import { Wordmark } from '../components/brand/Logo';
import { Button, Pill, PriceTag } from '../components/ui/page';
import ServerWakeNotice from '../components/ServerWakeNotice';
import { api } from '../services/api';

// Everyone lands on tonight's queue: it is the product.
const HOME = '/decisions';

// Roles a new workspace member can have. Admins (who switch store policies)
// are assigned on the server, not chosen here.
const ROLES = [
  { value: 'store-gm', label: 'Store manager' },
  { value: 'executive', label: 'Operations lead' },
];

const MODES = [
  { id: 'login', label: 'Sign in' },
  { id: 'register', label: 'Create workspace' },
];

const EASE = [0.2, 0.9, 0.1, 1];

function Field({ label, error, hint, children }) {
  return (
    <label className="block">
      <span className="eyebrow mb-2 block !text-foreground">{label}</span>
      <span className={`flex h-12 items-center gap-2 border bg-card px-3.5 transition-colors focus-within:border-foreground focus-within:shadow-label-sm ${error ? 'border-coral-500' : 'border-foreground/25'}`}>
        {children}
      </span>
      {error ? (
        <span className="mt-1.5 block text-xs text-coral-600 dark:text-coral-400">{error}</span>
      ) : hint ? (
        <span className="mt-1.5 block text-xs text-muted-foreground">{hint}</span>
      ) : null}
    </label>
  );
}

const inputClass = 'h-full w-full min-w-0 bg-transparent text-[15px] text-foreground placeholder:text-muted-foreground/70 outline-none';

function useMinutesToMidnight() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 30000);
    return () => clearInterval(id);
  }, []);
  const midnight = new Date(now);
  midnight.setHours(24, 0, 0, 0);
  return { now, mins: Math.max(0, Math.round((midnight - now) / 60000)) };
}

/** The left half: the night's deadline, printed large. */
function DeadlinePanel() {
  const { now, mins } = useMinutesToMidnight();
  return (
    <aside className="relative hidden flex-col justify-between overflow-hidden bg-foreground p-10 text-background lg:flex">
      <Link to="/" aria-label="Darkstori home" className="text-background [&_*]:!text-background"><Wordmark size={28} /></Link>
      <div>
        <p className="font-mono text-[11px] uppercase tracking-[0.14em] opacity-60">
          {now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false })} · until stock expires tonight
        </p>
        <p className="mt-3 font-sign text-[clamp(6rem,11vw,11rem)] font-black leading-[0.8] tabular-nums">
          {Math.floor(mins / 60)}h {String(mins % 60).padStart(2, '0')}m
        </p>
        <p className="mt-6 max-w-sm font-serif text-3xl italic leading-tight opacity-90">
          Whatever is still on the shelf at midnight is waste. Price it before then.
        </p>
      </div>
      <div className="flex items-end justify-between gap-6">
        <div className="rotate-[-4deg] border border-background/30 bg-background p-4 text-foreground shadow-[6px_6px_0_0_rgba(255,210,63,0.9)]">
          <p className="eyebrow">Curd 400 g · 5 h left</p>
          <PriceTag was={60} now={48} size="md" className="mt-2" />
        </div>
        <p className="max-w-[180px] text-right font-mono text-[10.5px] uppercase leading-relaxed tracking-[0.08em] opacity-50">
          Example label. Real prices come from your stores’ data.
        </p>
      </div>
    </aside>
  );
}

export default function AuthPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const reduce = useReducedMotion();
  const { login, register, demoLogin } = useAuth();
  const { setRole: setGlobalRole } = useRole();

  const sandboxEnabled = import.meta.env.VITE_ENABLE_SANDBOX === 'true';
  const params = new URLSearchParams(location.search);
  const requestedMode = params.get('mode');
  const initialMode = location.pathname === '/register' || requestedMode === 'register'
    ? 'register'
    : sandboxEnabled && requestedMode === 'demo' ? 'demo' : 'login';

  const [mode, setMode] = useState(initialMode);
  const [role, setRole] = useState('store-gm');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [fullName, setFullName] = useState('');
  const [organization, setOrganization] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [errors, setErrors] = useState({});
  const [created, setCreated] = useState(null);
  const [launching, setLaunching] = useState(false);

  const modes = sandboxEnabled ? [...MODES, { id: 'demo', label: 'Sandbox' }] : MODES;

  // Start a sleeping server booting while the person types.
  useEffect(() => { api.prewarm(); }, []);

  const authMutation = useMutation({
    mutationFn: (payload) => (mode === 'login'
      ? login({ email: payload.email, password: payload.password })
      : register({
        email: payload.email,
        password: payload.password,
        full_name: payload.fullName,
        organization: payload.organization,
        role: payload.role,
      })),
    onSuccess: () => {
      setGlobalRole(role);
      if (mode === 'register') setCreated({ fullName, organization });
      else navigate(HOME, { replace: true });
    },
    onError: (err) => setErrors({ submit: err.message || 'Sign-in failed. Check your email and password.' }),
  });

  const switchMode = (next) => {
    setMode(next);
    setErrors({});
  };

  const validate = () => {
    const next = {};
    if (!email) next.email = 'Enter your work email';
    else if (!/\S+@\S+\.\S+/.test(email)) next.email = 'That doesn’t look like an email address';
    if (!password) next.password = 'Enter your password';
    if (mode === 'register') {
      if (!fullName.trim()) next.fullName = 'Enter your name';
      if (!organization.trim()) next.organization = 'Enter your company name';
      if (password && password.length < 8) next.password = 'Use at least 8 characters';
      else if (password && !/[A-Z]/.test(password)) next.password = 'Add at least one capital letter';
      else if (password && !/[0-9]/.test(password)) next.password = 'Add at least one digit';
    }
    setErrors(next);
    return Object.keys(next).length === 0;
  };

  const handleSubmit = (event) => {
    event.preventDefault();
    if (!validate()) return;
    authMutation.mutate({ email, password, fullName, organization, role });
  };

  const launchSandbox = async () => {
    setLaunching(true);
    setErrors({});
    try {
      setGlobalRole('store-gm');
      await demoLogin({ id: 'store-gm', role: 'store-gm', title: 'Store manager', city: '' });
      navigate(HOME, { replace: true });
    } catch (e) {
      setErrors({ submit: e?.message || 'Could not start the sandbox session.' });
    } finally {
      setLaunching(false);
    }
  };

  const fade = reduce
    ? {}
    : { initial: { opacity: 0, y: 12 }, animate: { opacity: 1, y: 0 }, exit: { opacity: 0, y: -8 }, transition: { duration: 0.3, ease: EASE } };

  return (
    <div className="grid min-h-screen grid-cols-[minmax(0,1fr)] bg-background lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <DeadlinePanel />

      <main className="flex min-h-screen flex-col px-5 py-6 sm:px-12">
        <div className="flex items-center justify-between">
          <Link to="/" className="inline-flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.12em] text-muted-foreground hover:text-foreground">
            <ArrowLeft size={14} /> Home
          </Link>
          <span className="lg:hidden"><Wordmark size={24} /></span>
        </div>

        <div className="mx-auto flex w-full max-w-[460px] flex-1 flex-col justify-center py-10">
          <div className="mb-6 empty:hidden"><ServerWakeNotice placement="inline" /></div>
          <div className="mb-10 flex border border-foreground" role="tablist" aria-label="Account">
            {modes.map((m) => (
              <button
                key={m.id}
                type="button"
                role="tab"
                aria-selected={mode === m.id}
                onClick={() => switchMode(m.id)}
                className={`relative flex-1 px-3 py-2.5 font-mono text-[11px] font-medium uppercase tracking-[0.12em] transition-colors [&:not(:first-child)]:border-l [&:not(:first-child)]:border-foreground ${mode === m.id ? 'text-background' : 'text-foreground hover:bg-foreground/[0.05]'}`}
              >
                {mode === m.id && (
                  <motion.span layoutId="auth-tab" className="absolute inset-0 bg-foreground" transition={{ type: 'spring', stiffness: 500, damping: 40 }} />
                )}
                <span className="relative">{m.label}</span>
              </button>
            ))}
          </div>

          <AnimatePresence mode="wait" initial={false}>
            {created ? (
              <motion.div key="created" {...fade}>
                <p className="eyebrow">Workspace created</p>
                <h1 className="mt-2 font-sign text-6xl font-black uppercase leading-[0.88]">You’re in, {created.fullName.split(' ')[0]}.</h1>
                <p className="mt-4 text-[15px] leading-relaxed text-muted-foreground">
                  Add your first store and import its batches with Import in the top bar. Tonight’s queue fills from there.
                </p>
                <dl className="mt-8 divide-y divide-foreground/15 border-y border-foreground/15 font-mono text-[13px]">
                  <div className="flex justify-between py-3"><dt className="text-muted-foreground">Organisation</dt><dd className="truncate">{created.organization}</dd></div>
                  <div className="flex justify-between py-3"><dt className="text-muted-foreground">Stores</dt><dd>None yet</dd></div>
                </dl>
                <Button variant="primary" size="lg" className="mt-8 w-full" onClick={() => navigate(HOME, { replace: true })}>
                  Open tonight’s queue <ArrowRight size={16} />
                </Button>
              </motion.div>
            ) : mode === 'demo' ? (
              <motion.div key="demo" {...fade}>
                <p className="eyebrow">Shared sandbox</p>
                <h1 className="mt-2 font-sign text-6xl font-black uppercase leading-[0.88]">Try it on sample stores</h1>
                <p className="mt-4 text-[15px] leading-relaxed text-muted-foreground">
                  Signs you in as the store manager of two sample Bangalore stores. Everyone shares this workspace, and it resets itself when its batches run out or turn a day old.
                </p>
                {errors.submit && <ErrorBanner message={errors.submit} />}
                <Button variant="sticker" size="lg" className="mt-8 w-full" onClick={launchSandbox} disabled={launching}>
                  {launching ? <><Loader2 size={16} className="animate-spin" /> Starting…</> : <>Open the sandbox queue <ArrowRight size={16} /></>}
                </Button>
                <p className="mt-4 flex items-center gap-2 text-xs text-muted-foreground"><Pill tone="amber">Sample data</Pill> Every figure in the sandbox is generated.</p>
              </motion.div>
            ) : (
              <motion.div key={mode} {...fade}>
                <h1 className="font-sign text-[4.25rem] font-black uppercase leading-[0.86]">
                  {mode === 'login' ? 'Welcome back' : 'New workspace'}
                </h1>
                <p className="mt-3 text-[15px] text-muted-foreground">
                  {mode === 'login' ? 'Tonight’s queue is where you left it.' : 'Create it now; add each store and its stock after.'}
                </p>

                {errors.submit && <ErrorBanner message={errors.submit} />}

                <form onSubmit={handleSubmit} noValidate className="mt-8 space-y-5">
                  {mode === 'register' && (
                    <div className="grid gap-5 sm:grid-cols-2">
                      <Field label="Your name" error={errors.fullName}>
                        <input className={inputClass} autoComplete="name" placeholder="Priya Sharma" value={fullName} onChange={(e) => setFullName(e.target.value)} />
                      </Field>
                      <Field label="Company" error={errors.organization}>
                        <input className={inputClass} autoComplete="organization" placeholder="Northwind Grocers" value={organization} onChange={(e) => setOrganization(e.target.value)} />
                      </Field>
                    </div>
                  )}

                  <Field label="Work email" error={errors.email}>
                    <input className={inputClass} type="email" autoComplete="email" placeholder="you@company.com" value={email} onChange={(e) => setEmail(e.target.value)} />
                  </Field>

                  <Field label="Password" error={errors.password} hint={mode === 'register' ? 'At least 8 characters, with a capital letter and a digit.' : null}>
                    <input
                      className={inputClass}
                      type={showPassword ? 'text' : 'password'}
                      autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                      placeholder={mode === 'login' ? 'Your password' : 'Choose a password'}
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                    />
                    <button type="button" onClick={() => setShowPassword((v) => !v)} className="shrink-0 text-muted-foreground hover:text-foreground" aria-label={showPassword ? 'Hide password' : 'Show password'}>
                      {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
                    </button>
                  </Field>

                  {mode === 'register' && (
                    <fieldset>
                      <legend className="eyebrow mb-2 !text-foreground">Your role</legend>
                      <div className="grid grid-cols-2 border border-foreground/25">
                        {ROLES.map((r) => (
                          <button
                            key={r.value}
                            type="button"
                            onClick={() => setRole(r.value)}
                            aria-pressed={role === r.value}
                            className={`px-3 py-3 text-sm font-medium transition-colors [&:not(:first-child)]:border-l [&:not(:first-child)]:border-foreground/25 ${role === r.value ? 'bg-foreground text-background' : 'hover:bg-foreground/[0.05]'}`}
                          >
                            {r.label}
                          </button>
                        ))}
                      </div>
                    </fieldset>
                  )}

                  <Button type="submit" variant="primary" size="lg" className="!mt-8 w-full" disabled={authMutation.isPending}>
                    {authMutation.isPending
                      ? <><Loader2 size={16} className="animate-spin" /> {mode === 'login' ? 'Signing in…' : 'Creating workspace…'}</>
                      : <>{mode === 'login' ? 'Sign in' : 'Create workspace'} <ArrowRight size={16} /></>}
                  </Button>
                </form>

                <p className="mt-6 text-sm text-muted-foreground">
                  {mode === 'login' ? 'New to Darkstori? ' : 'Already have a workspace? '}
                  <button type="button" onClick={() => switchMode(mode === 'login' ? 'register' : 'login')} className="font-semibold text-foreground underline underline-offset-4 hover:bg-sticker-400 hover:text-ink-950">
                    {mode === 'login' ? 'Create one' : 'Sign in'}
                  </button>
                </p>
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      </main>
    </div>
  );
}

function ErrorBanner({ message }) {
  return (
    <div role="alert" className="mt-6 flex items-start gap-2.5 border border-coral-500 bg-coral-500/10 px-3.5 py-3 text-sm text-coral-700 dark:text-coral-300">
      <AlertCircle size={16} className="mt-0.5 shrink-0" />
      <span>{message}</span>
    </div>
  );
}
