import { memo, useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { AnimatePresence, motion } from 'framer-motion';
import { Bell, Keyboard, LogOut, Moon, Search, Sun, UploadCloud, Webhook } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import CitySelector from './CitySelector';
import ConnectionStatus from './ui/connection-status';
import { useSocketStore } from '../stores/socketStore';
import UniversalDataImporter from './UniversalDataImporter';
import StorefrontSettingsModal from './StorefrontSettingsModal';
import { Wordmark } from './brand/Logo';
import Avatar from './ui/Avatar';
import { useTheme } from './theme-provider';
import './CitySelector.css';

const pop = {
  initial: { opacity: 0, y: -4 },
  animate: { opacity: 1, y: 0, transition: { duration: 0.16, ease: [0.2, 0.9, 0.1, 1] } },
  exit: { opacity: 0, y: -4, transition: { duration: 0.1 } },
};

function useOutsideClose(ref, onClose) {
  useEffect(() => {
    const handle = (event) => {
      if (ref.current && !ref.current.contains(event.target)) onClose();
    };
    document.addEventListener('mousedown', handle);
    return () => document.removeEventListener('mousedown', handle);
  }, [ref, onClose]);
}

function IconButton({ label, children, ...props }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      className="relative grid h-9 w-9 place-items-center text-muted-foreground transition-colors hover:bg-foreground/[0.06] hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      {...props}
    >
      {children}
    </button>
  );
}

/**
 * The shift clock: local time and the time left until midnight, when the
 * night's unsold near-expiry stock becomes waste. The app's one constant
 * reminder of the deadline the markdown queue works against.
 */
function ShiftClock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 30000);
    return () => clearInterval(id);
  }, []);
  const midnight = new Date(now);
  midnight.setHours(24, 0, 0, 0);
  const mins = Math.max(0, Math.round((midnight - now) / 60000));
  const left = `${Math.floor(mins / 60)}h ${String(mins % 60).padStart(2, '0')}m`;
  return (
    <div className="hidden items-center gap-3 border-l border-foreground/15 pl-4 font-mono text-[11px] uppercase tracking-[0.12em] md:flex">
      <span className="text-foreground">{now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false })}</span>
      <span className="text-muted-foreground">{left} to midnight</span>
    </div>
  );
}

function Notifications() {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  const { notifications, markRead, clearNotifications } = useSocketStore();
  const unread = notifications.filter((n) => !n.read).length;
  useOutsideClose(ref, () => setOpen(false));

  return (
    <div className="relative" ref={ref}>
      <IconButton label="Notifications" onClick={() => setOpen((value) => !value)}>
        <Bell size={17} strokeWidth={1.75} />
        {unread > 0 && (
          <span className="absolute right-0.5 top-0.5 grid h-4 min-w-4 place-items-center bg-coral-500 px-1 font-mono text-[9.5px] font-semibold text-white">
            {unread > 99 ? '99+' : unread}
          </span>
        )}
      </IconButton>
      <AnimatePresence>
        {open && (
          <motion.div {...pop} className="absolute right-0 top-11 w-[340px] border border-foreground bg-popover shadow-label">
            <div className="flex items-center justify-between border-b border-foreground/15 px-4 py-3">
              <p className="eyebrow !text-foreground">Notifications</p>
              <div className="flex gap-3 text-xs font-medium text-muted-foreground">
                {unread > 0 && (
                  <button type="button" className="hover:text-foreground" onClick={() => notifications.forEach((n) => markRead(n.id))}>
                    Mark all read
                  </button>
                )}
                {notifications.length > 0 && (
                  <button type="button" className="hover:text-foreground" onClick={clearNotifications}>Clear</button>
                )}
              </div>
            </div>
            <div className="max-h-[360px] overflow-y-auto">
              {notifications.length === 0 ? (
                <p className="px-4 py-10 text-center text-sm text-muted-foreground">Nothing new.</p>
              ) : (
                notifications.map((n) => (
                  <button
                    type="button"
                    key={n.id}
                    onClick={() => markRead(n.id)}
                    className="flex w-full gap-3 border-b border-foreground/10 px-4 py-3 text-left transition-colors last:border-0 hover:bg-foreground/[0.04]"
                  >
                    <span className={`mt-1.5 h-2 w-2 shrink-0 ${n.read ? 'bg-foreground/20' : n.type === 'danger' ? 'bg-coral-500' : n.type === 'warning' ? 'bg-amber-400' : 'bg-fresh'}`} />
                    <span className="min-w-0">
                      <span className={`block text-[13px] ${n.read ? 'text-muted-foreground' : 'text-foreground'}`}>{n.message}</span>
                      <span className="font-mono text-[11px] text-muted-foreground">{n.timestamp}</span>
                    </span>
                  </button>
                ))
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function UserMenu({ onOpenSettings }) {
  const { user, logout } = useAuth();
  const { theme, setTheme } = useTheme();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  useOutsideClose(ref, () => setOpen(false));
  const name = user?.full_name || user?.email?.split('@')[0] || 'Operator';
  const night = theme === 'dark';

  const item = 'flex w-full items-center gap-2.5 px-4 py-2.5 text-[13px] text-foreground transition-colors hover:bg-foreground/[0.05]';
  return (
    <div className="relative" ref={ref}>
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className="flex items-center gap-2 py-1 pl-1 pr-1.5 transition-colors hover:bg-foreground/[0.06]"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label="Account menu"
      >
        <Avatar name={name} size={30} />
      </button>
      <AnimatePresence>
        {open && (
          <motion.div {...pop} role="menu" className="absolute right-0 top-11 w-64 border border-foreground bg-popover shadow-label">
            <div className="flex items-center gap-3 border-b border-foreground/15 px-4 py-3.5">
              <Avatar name={name} size={38} />
              <div className="min-w-0">
                <p className="truncate text-sm font-semibold">{name}</p>
                <p className="truncate text-xs text-muted-foreground">{user?.email}</p>
                <p className="eyebrow mt-1 truncate !text-[10px]">{(user?.role || 'operator').replace(/[-_]/g, ' ')}</p>
              </div>
            </div>
            <button type="button" className={item} onClick={() => setTheme(night ? 'light' : 'dark')}>
              {night ? <Sun size={15} /> : <Moon size={15} />} {night ? 'Day mode' : 'Night shift mode'}
            </button>
            <button type="button" className={item} onClick={() => { setOpen(false); onOpenSettings(); }}>
              <Webhook size={15} /> Webhooks & integrations
            </button>
            <button
              type="button"
              className={item}
              onClick={() => { setOpen(false); window.dispatchEvent(new CustomEvent('darkstori:open-command-palette')); }}
            >
              <Keyboard size={15} /> Command menu
              <kbd className="ml-auto border border-foreground/20 px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">Ctrl K</kbd>
            </button>
            <button
              type="button"
              className={`${item} border-t border-foreground/15 text-coral-600 dark:text-coral-400`}
              onClick={() => { logout(); navigate('/login'); }}
            >
              <LogOut size={15} /> Sign out
            </button>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

const Navbar = memo(() => {
  const [importerOpen, setImporterOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);

  useEffect(() => {
    const openImporter = () => setImporterOpen(true);
    const openSettings = () => setSettingsOpen(true);
    window.addEventListener('darkstori:open-importer', openImporter);
    window.addEventListener('darkstori:open-settings', openSettings);
    return () => {
      window.removeEventListener('darkstori:open-importer', openImporter);
      window.removeEventListener('darkstori:open-settings', openSettings);
    };
  }, []);

  return (
    <header className="fixed inset-x-0 top-0 z-50 flex h-[var(--topbar-height)] items-center gap-4 border-b border-foreground bg-background px-4 md:px-5">
      <Link to="/decisions" className="shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
        <Wordmark size={26} />
      </Link>

      <ShiftClock />

      <button
        type="button"
        onClick={() => window.dispatchEvent(new CustomEvent('darkstori:open-command-palette'))}
        className="mx-auto hidden h-9 w-full max-w-sm items-center gap-2 border border-foreground/20 bg-card px-3 text-left text-[13px] text-muted-foreground transition-colors hover:border-foreground sm:flex"
      >
        <Search size={15} strokeWidth={1.75} />
        <span className="flex-1 truncate">Search products, stores, actions</span>
        <kbd className="border border-foreground/20 px-1.5 py-0.5 font-mono text-[10px]">Ctrl K</kbd>
      </button>

      <div className="ml-auto flex items-center gap-1 sm:ml-0">
        <CitySelector />
        <button
          type="button"
          onClick={() => setImporterOpen(true)}
          className="hidden h-9 items-center gap-1.5 px-3 text-[13px] font-medium text-muted-foreground transition-colors hover:bg-foreground/[0.06] hover:text-foreground lg:flex"
        >
          <UploadCloud size={16} strokeWidth={1.75} /> Import
        </button>
        <ConnectionStatus />
        <Notifications />
        <UserMenu onOpenSettings={() => setSettingsOpen(true)} />
      </div>

      <UniversalDataImporter isOpen={importerOpen} onClose={() => setImporterOpen(false)} />
      <StorefrontSettingsModal isOpen={settingsOpen} onClose={() => setSettingsOpen(false)} />
    </header>
  );
});

Navbar.displayName = 'Navbar';
export default Navbar;
