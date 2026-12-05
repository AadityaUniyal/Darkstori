import { lazy, Suspense, useState, useEffect } from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';

// Public & Core Pages
const LandingPage      = lazy(() => import('./pages/LandingPage'));
const AuthPage         = lazy(() => import('./pages/AuthPage'));
const NotFound         = lazy(() => import('./pages/NotFound'));

// The three signed-in screens. Their chunks are fetched as soon as the app
// shell mounts, so moving between them never waits on the network.
const loadBenchmarks = () => import('./features/benchmarks/BenchmarksPage');
const loadDecisions  = () => import('./features/decisions/DecisionsPage');
const loadStock      = () => import('./features/stock/StockPage');
const BenchmarksPage = lazy(loadBenchmarks);
const DecisionsPage  = lazy(loadDecisions);
const StockPage      = lazy(loadStock);

import Navbar from './components/Navbar';
import Sidebar from './components/Sidebar';
import ErrorBoundary from './components/ErrorBoundary';
import PrivateRoute from './components/PrivateRoute';
import RangoliLoader from './components/RangoliLoader';
import LiveSocketListener from './components/LiveSocketListener';
import CommandPalette from './components/CommandPalette';
import KeyboardShortcutsModal from './components/KeyboardShortcutsModal';
import ProductTourModal from './components/ProductTourModal';
import ServerWakeNotice from './components/ServerWakeNotice';
import { useRole } from './context/RoleContext';
import { AuthProvider } from './context/AuthContext';
import { CityProvider } from './context/CityContext';
import { RoleProvider } from './context/RoleContext';
import { ThemeProvider } from './components/theme-provider';
import { Toaster } from 'sonner';

import './App.css';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      staleTime: 5 * 60 * 1000,
      refetchOnWindowFocus: false,
      gcTime: 30 * 60 * 1000,
    },
  },
});

const pageVariants = {
  initial: { opacity: 0, y: 14 },
  animate: {
    opacity: 1,
    y: 0,
    transition: { duration: 0.34, ease: [0.16, 1, 0.3, 1] },
  },
  exit: {
    opacity: 0,
    y: -6,
    transition: { duration: 0.14, ease: 'easeIn' },
  },
};

// Inside the signed-in app pages only cross-fade, briefly: operators move
// between screens all evening and a long entrance reads as lag.
const calmVariants = {
  initial: { opacity: 0 },
  animate: { opacity: 1, transition: { duration: 0.12, ease: 'easeOut' } },
  exit: { opacity: 0, transition: { duration: 0.08, ease: 'easeIn' } },
};

function AnimatedPage({ children, calm = false }) {
  const prefersReducedMotion = useReducedMotion();
  return (
    <motion.div
      variants={prefersReducedMotion ? undefined : calm ? calmVariants : pageVariants}
      initial={prefersReducedMotion ? false : 'initial'}
      animate={prefersReducedMotion ? undefined : 'animate'}
      exit={prefersReducedMotion ? undefined : 'exit'}
      className="w-full flex-1 flex flex-col"
    >
      {children}
    </motion.div>
  );
}

function AppContent() {
  const location = useLocation();
  const isAuthPage = location.pathname === '/login' || location.pathname === '/auth' || location.pathname === '/register';
  const isLandingPage = location.pathname === '/' || location.pathname === '/welcome';
  const [commandPaletteOpen, setCommandPaletteOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const { setRole } = useRole();
  const inApp = !isAuthPage && !isLandingPage;

  useEffect(() => {
    if (!inApp) return undefined;
    const prefetch = () => { loadDecisions(); loadStock(); loadBenchmarks(); };
    // The deadline makes it run even when the tab is busy or in the background.
    if (window.requestIdleCallback) {
      const handle = window.requestIdleCallback(prefetch, { timeout: 2000 });
      return () => window.cancelIdleCallback(handle);
    }
    const handle = setTimeout(prefetch, 300);
    return () => clearTimeout(handle);
  }, [inApp]);

  // A new screen starts at its top, not at the previous screen's scroll depth.
  useEffect(() => {
    window.scrollTo({ top: 0, left: 0, behavior: 'instant' });
  }, [location.pathname]);

  useEffect(() => {
    const handleKeyDown = (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 'k') {
        e.preventDefault();
        setCommandPaletteOpen((prev) => !prev);
      } else if (e.key === '?' && !['INPUT', 'TEXTAREA'].includes(e.target.tagName)) {
        e.preventDefault();
        setShortcutsOpen((prev) => !prev);
      }
    };
    const handleCustomOpen = () => setCommandPaletteOpen(true);

    window.addEventListener('keydown', handleKeyDown);
    window.addEventListener('darkstori:open-command-palette', handleCustomOpen);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
      window.removeEventListener('darkstori:open-command-palette', handleCustomOpen);
    };
  }, [setRole]);

  if (isLandingPage) {
    return (
      <Suspense fallback={<RangoliLoader />}>
        <AnimatePresence mode="wait">
          <AnimatedPage key="landing">
            <LandingPage />
          </AnimatedPage>
        </AnimatePresence>
      </Suspense>
    );
  }


  if (isAuthPage) {
    return (
      <Suspense fallback={<RangoliLoader />}>
        <AnimatePresence mode="wait">
          <AnimatedPage key={location.pathname}>
            <Routes location={location}>
              <Route path="/login" element={<AuthPage />} />
              <Route path="/auth" element={<AuthPage />} />
              <Route path="/register" element={<AuthPage />} />
              <Route path="*" element={<Navigate to="/login" replace />} />
            </Routes>
          </AnimatedPage>
        </AnimatePresence>
      </Suspense>
    );
  }

  return (
    <div className="app">
      <Navbar />
      <ServerWakeNotice placement="app" />
      <CommandPalette isOpen={commandPaletteOpen} onClose={() => setCommandPaletteOpen(false)} />
      <KeyboardShortcutsModal isOpen={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />
      <ProductTourModal />
      <div className="app-container">
        <Sidebar />
        <main className="main-content">
          {/* No exit animation in the app: with lazy pages, waiting for the old
              screen to leave kept it on screen, faded, until the next one loaded. */}
          <Suspense fallback={<RangoliLoader />}>
              <Routes location={location} key={location.pathname}>
                <Route path="/decisions"   element={<PrivateRoute><AnimatedPage calm><DecisionsPage /></AnimatedPage></PrivateRoute>} />
                <Route path="/stock"       element={<PrivateRoute><AnimatedPage calm><StockPage /></AnimatedPage></PrivateRoute>} />
                <Route path="/benchmarks"  element={<PrivateRoute><AnimatedPage calm><BenchmarksPage /></AnimatedPage></PrivateRoute>} />
                <Route path="/evidence"    element={<Navigate to="/benchmarks" replace />} />
                <Route path="/inventory"   element={<Navigate to="/stock" replace />} />

                {/* Seamless Legacy Workspaces & Aliases */}
                <Route path="/dashboard"     element={<Navigate to="/decisions" replace />} />
                {/* Pages for features that were cut send people to tonight's queue. */}
                {['/directory','/noc','/holodeck','/cockpit','/network','/vision','/vision-pack','/resilience','/simulator','/neighborhoods','/analytics','/forecast','/recommendations','/floor','/terminal','/dispatch','/expansion','/competitor','/economics','/playbooks'].map((path) => (
                  <Route key={path} path={path} element={<Navigate to="/decisions" replace />} />
                ))}

                <Route path="/not-found"     element={<AnimatedPage calm><NotFound /></AnimatedPage>} />
                <Route path="*"              element={<Navigate to="/not-found" replace />} />
              </Routes>
          </Suspense>
        </main>
      </div>
    </div>
  );
}

function App() {
  return (
    <ThemeProvider defaultTheme="light" storageKey="darkstori-ui-theme-v3">
      <QueryClientProvider client={queryClient}>
        <ErrorBoundary>
          <CityProvider>
            <RoleProvider>
              <AuthProvider>
                <LiveSocketListener />
                <Toaster position="top-right" richColors />
                <Router future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
                  <AppContent />
                </Router>
              </AuthProvider>
            </RoleProvider>
          </CityProvider>
        </ErrorBoundary>
      </QueryClientProvider>
    </ThemeProvider>
  );
}

export default App;
