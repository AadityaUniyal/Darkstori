import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import {
  Activity, ClipboardCheck, CornerDownLeft, MapPin, Moon, Package, Search, Sparkles, Sun, UploadCloud, Webhook, X,
} from 'lucide-react';
import { useCity } from '../context/CityContext';
import { useTheme } from './theme-provider';

const CATEGORIES = ['All', 'Go to', 'City', 'Action'];
const EASE = [0.2, 0.9, 0.1, 1];

/**
 * Ctrl/⌘K menu. It lists only what the app has: the markdown queue, stock,
 * the evidence page, the configured cities and a few actions.
 */
export default function CommandPalette({ isOpen, onClose }) {
  const navigate = useNavigate();
  const reduce = useReducedMotion();
  const { selectedCity, setSelectedCity, cities } = useCity();
  const { theme, setTheme } = useTheme();
  const [query, setQuery] = useState('');
  const [selectedCategory, setSelectedCategory] = useState('All');
  const [selectedIndex, setSelectedIndex] = useState(0);
  const inputRef = useRef(null);
  const open = isOpen;

  const close = () => {
    onClose?.();
  };

  useEffect(() => {
    if (open) {
      const timer = setTimeout(() => inputRef.current?.focus(), 40);
      setQuery('');
      setSelectedCategory('All');
      setSelectedIndex(0);
      return () => clearTimeout(timer);
    }
    return undefined;
  }, [open]);

  const night = theme === 'dark';
  const items = useMemo(() => {
    const cityNames = (cities || []).map((city) => (typeof city === 'string' ? city : city.city_name)).filter(Boolean);
    return [
      { id: 'nav-decisions', type: 'Go to', icon: ClipboardCheck, title: 'Markdown queue', subtitle: 'Tonight’s near-expiry batches and suggested prices', action: () => navigate('/decisions') },
      { id: 'nav-stock', type: 'Go to', icon: Package, title: 'Stock', subtitle: 'Batches on hand and every recorded movement', action: () => navigate('/stock') },
      { id: 'nav-evidence', type: 'Go to', icon: Activity, title: 'Evidence', subtitle: 'How the pricing is tested', action: () => navigate('/benchmarks') },
      ...cityNames.map((name) => ({
        id: `city-${name}`,
        type: 'City',
        icon: MapPin,
        title: `Switch to ${name}`,
        subtitle: name === selectedCity ? 'Current city' : 'Sets the city in the top bar',
        action: () => setSelectedCity(name),
      })),
      { id: 'act-import', type: 'Action', icon: UploadCloud, title: 'Import catalog or inventory CSV', subtitle: 'Load SKUs or batches with expiry dates', action: () => window.dispatchEvent(new CustomEvent('darkstori:open-importer')) },
      { id: 'act-settings', type: 'Action', icon: Webhook, title: 'Webhooks & integrations', subtitle: 'Where applied prices are sent', action: () => window.dispatchEvent(new CustomEvent('darkstori:open-settings')) },
      { id: 'act-theme', type: 'Action', icon: night ? Sun : Moon, title: night ? 'Day mode' : 'Night shift mode', subtitle: 'Switch between ink on paper and paper on ink', action: () => setTheme(night ? 'light' : 'dark') },
      { id: 'act-tour', type: 'Action', icon: Sparkles, title: 'How Darkstori works', subtitle: 'A four-step tour of the markdown loop', action: () => window.dispatchEvent(new CustomEvent('darkstori:open-tour')) },
    ];
  }, [cities, selectedCity, setSelectedCity, navigate, night, setTheme]);

  const q = query.trim().toLowerCase();
  const filtered = items.filter((item) => (
    (selectedCategory === 'All' || item.type === selectedCategory)
    && (!q || `${item.title} ${item.subtitle} ${item.type}`.toLowerCase().includes(q))
  ));

  const run = (item) => {
    item.action();
    close();
  };

  const handleKeyDown = (e) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setSelectedIndex((prev) => (prev < filtered.length - 1 ? prev + 1 : 0));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setSelectedIndex((prev) => (prev > 0 ? prev - 1 : filtered.length - 1));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      if (filtered[selectedIndex]) run(filtered[selectedIndex]);
    } else if (e.key === 'Escape') {
      close();
    }
  };

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.15 }}
          className="fixed inset-0 z-[1000] flex items-start justify-center bg-foreground/40 px-4 pt-16 md:pt-24"
          onClick={close}
        >
          <motion.div
            role="dialog"
            aria-modal="true"
            aria-label="Command menu"
            initial={reduce ? { opacity: 0 } : { opacity: 0, y: -8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={reduce ? { opacity: 0 } : { opacity: 0, y: -6 }}
            transition={{ duration: 0.2, ease: EASE }}
            className="w-full max-w-xl overflow-hidden border border-foreground bg-background text-foreground shadow-label"
            onClick={(e) => e.stopPropagation()}
            onKeyDown={handleKeyDown}
          >
            <div className="flex items-center gap-3 border-b border-foreground px-4 py-3">
              <Search size={16} strokeWidth={1.75} className="shrink-0 text-muted-foreground" />
              <input
                ref={inputRef}
                type="text"
                placeholder="Go to a page, switch city, or run an action"
                aria-label="Search commands"
                value={query}
                onChange={(e) => { setQuery(e.target.value); setSelectedIndex(0); }}
                className="flex-1 bg-transparent text-[15px] text-foreground outline-none placeholder:text-muted-foreground"
              />
              {query && (
                <button
                  type="button"
                  onClick={() => { setQuery(''); inputRef.current?.focus(); }}
                  className="p-1 text-muted-foreground transition-colors hover:text-foreground"
                  aria-label="Clear search"
                >
                  <X size={14} />
                </button>
              )}
              <kbd className="hidden border border-foreground/20 px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground sm:inline-block">Esc</kbd>
            </div>

            <div className="flex overflow-x-auto border-b border-foreground/15" role="tablist" aria-label="Filter">
              {CATEGORIES.map((cat) => (
                <button
                  key={cat}
                  type="button"
                  role="tab"
                  aria-selected={selectedCategory === cat}
                  onClick={() => { setSelectedCategory(cat); setSelectedIndex(0); }}
                  className={`relative whitespace-nowrap px-4 py-2 font-mono text-[10.5px] font-medium uppercase tracking-[0.12em] transition-colors ${
                    selectedCategory === cat ? 'text-foreground' : 'text-muted-foreground hover:text-foreground'
                  }`}
                >
                  {cat}
                  {selectedCategory === cat && (
                    <motion.span layoutId="palette-cat" className="absolute inset-x-2 bottom-0 h-[3px] bg-sticker-400" transition={{ duration: reduce ? 0 : 0.2, ease: EASE }} />
                  )}
                </button>
              ))}
            </div>

            <div className="max-h-96 overflow-y-auto py-1" role="listbox" aria-label="Commands">
              {filtered.length === 0 ? (
                <div className="px-4 py-10 text-center">
                  <p className="font-sign text-2xl font-extrabold uppercase text-foreground">No match</p>
                  <p className="mt-1 text-xs text-muted-foreground">Try “queue”, “evidence” or a city name.</p>
                </div>
              ) : (
                filtered.map((item, idx) => {
                  const Icon = item.icon;
                  const isSelected = idx === selectedIndex;
                  return (
                    <div
                      key={item.id}
                      role="option"
                      aria-selected={isSelected}
                      tabIndex={-1}
                      onClick={() => run(item)}
                      onMouseEnter={() => setSelectedIndex(idx)}
                      className={`relative flex cursor-pointer items-center justify-between gap-3 px-4 py-2.5 ${isSelected ? 'bg-foreground/[0.06]' : ''}`}
                    >
                      {isSelected && <span className="absolute inset-y-1 left-0 w-1 bg-sticker-400" />}
                      <div className="flex min-w-0 items-center gap-3">
                        <Icon size={16} strokeWidth={1.75} className={isSelected ? 'text-foreground' : 'text-muted-foreground'} />
                        <div className="min-w-0">
                          <p className="truncate text-sm font-medium text-foreground">{item.title}</p>
                          <p className="truncate text-xs text-muted-foreground">{item.subtitle}</p>
                        </div>
                      </div>
                      <span className="flex shrink-0 items-center gap-2">
                        <span className="font-mono text-[10px] uppercase tracking-[0.1em] text-muted-foreground">{item.type}</span>
                        {isSelected && <CornerDownLeft size={13} className="text-foreground" />}
                      </span>
                    </div>
                  );
                })
              )}
            </div>

            <div className="flex items-center gap-4 border-t border-foreground/15 px-4 py-2 font-mono text-[10px] uppercase tracking-[0.1em] text-muted-foreground">
              <span><kbd className="border border-foreground/20 px-1">↑↓</kbd> Move</span>
              <span><kbd className="border border-foreground/20 px-1">↵</kbd> Open</span>
              <span><kbd className="border border-foreground/20 px-1">Esc</kbd> Close</span>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
