import { memo, useState, useEffect } from 'react';
import { NavLink } from 'react-router-dom';
import {
  Compass,
  Package,
  Layers,
  Truck,
  BarChart3,
  ShieldAlert,
  DollarSign,
  Scan,
  Smartphone,
  ChevronLeft,
  ChevronRight,
  Activity,
  ClipboardCheck
} from 'lucide-react';
import './Sidebar.css';

// Pages are grouped by the data behind them, so a reviewer sees what is live
// first. "Labs" pages run on modeled scenarios or sample data and say so.
const NAVIGATION_SECTIONS = [
  {
    title: 'Live operations',
    items: [
      { path: '/decisions',  icon: ClipboardCheck, label: 'Markdown Decisions' },
    ]
  },
  {
    title: 'Evidence',
    items: [
      { path: '/benchmarks', icon: Activity,   label: 'Engine Benchmarks & Profiler' },
    ]
  },
  {
    title: 'Labs · modeled or sample data',
    items: [
      { path: '/inventory',  icon: Package,    label: 'Demand & Inbound Dock' },
      { path: '/dispatch',   icon: Truck,      label: 'Dispatch & COD Vault' },
      { path: '/expansion',  icon: Compass,    label: 'Catchment & Expansion' },
      { path: '/floor',      icon: Layers,     label: 'Floor Twin & Heatmap' },
      { path: '/terminal',   icon: Smartphone, label: 'Handheld Picker PWA' },
      { path: '/vision',     icon: Scan,       label: 'Vision Packing & QA' },
      { path: '/playbooks',  icon: ShieldAlert,label: 'Disruption Playbooks' },
      { path: '/economics',  icon: DollarSign, label: 'Unit Economics & EBITDA' },
      { path: '/competitor', icon: BarChart3,  label: 'Competitor Radar & Intel' },
    ]
  }
];

const Sidebar = memo(() => {
  const [isCollapsed, setIsCollapsed] = useState(false);
  const [windowWidth, setWindowWidth] = useState(window.innerWidth);

  useEffect(() => {
    const handleResize = () => {
      setWindowWidth(window.innerWidth);
      if (window.innerWidth < 1024) {
        setIsCollapsed(true);
      } else {
        setIsCollapsed(false);
      }
    };
    window.addEventListener('resize', handleResize);
    handleResize();
    return () => window.removeEventListener('resize', handleResize);
  }, []);

  const mobileRoutes = [
    { path: '/decisions',  icon: ClipboardCheck, label: 'Decisions' },
    { path: '/inventory',  icon: Package,    label: 'Inventory' },
    { path: '/floor',      icon: Layers,     label: 'Floor' },
    { path: '/dispatch',   icon: Truck,      label: 'Dispatch' },
  ];

  const isMobile = windowWidth < 640;

  if (isMobile) {
    return (
      <nav className="fixed bottom-0 left-0 right-0 h-[56px] bg-zinc-950/95 backdrop-blur-xl border-t border-zinc-800 flex justify-around items-center z-[1000] pb-safe px-2">
        {mobileRoutes.map((item) => (
          <NavLink
            key={item.path}
            to={item.path}
            className={({ isActive }) =>
              `flex flex-col items-center gap-1 text-[10px] font-medium flex-1 text-center py-1 transition-all rounded-lg ${
                isActive ? 'text-amber-400 bg-zinc-900' : 'text-zinc-400 hover:text-zinc-200'
              }`
            }
          >
            {({ isActive }) => (
              <>
                <item.icon size={17} strokeWidth={isActive ? 2.2 : 1.75} />
                <span>{item.label}</span>
              </>
            )}
          </NavLink>
        ))}
      </nav>
    );
  }

  return (
    <aside className={`flex flex-col bg-zinc-950/90 backdrop-blur-xl border-r border-zinc-800/80 h-[calc(100vh-56px)] sticky top-[56px] z-[900] overflow-y-auto transition-[width] duration-200 ease-out flex-shrink-0 ${isCollapsed ? 'w-[68px]' : 'w-[240px]'}`}>
      <nav className="flex-1 py-3 px-2 flex flex-col gap-4 overflow-y-auto scrollbar-thin">
        {NAVIGATION_SECTIONS.map((section, idx) => (
          <div key={idx} className="flex flex-col gap-0.5">
            {!isCollapsed ? (
              <div className="px-3 text-[11px] font-semibold text-zinc-500 uppercase tracking-wider mb-1">
                {section.title}
              </div>
            ) : (
              <div className="h-px bg-zinc-800/80 mx-2 mb-2 mt-1"></div>
            )}
            
            {section.items.map((item) => (
              <NavLink
                key={item.path}
                to={item.path}
                title={isCollapsed ? item.label : undefined}
                className={({ isActive }) =>
                  `flex items-center gap-3 px-3 py-2 rounded-lg transition-all text-xs font-medium ${
                    isActive 
                      ? 'bg-zinc-800/90 text-amber-400 font-semibold border border-zinc-700/60 shadow-sm' 
                      : 'text-zinc-400 hover:text-zinc-200 hover:bg-zinc-900/60'
                  }`
                }
              >
                <div className="flex items-center justify-center flex-shrink-0">
                  <item.icon size={16} strokeWidth={1.8} />
                </div>
                {!isCollapsed && <span className="truncate">{item.label}</span>}
              </NavLink>
            ))}
          </div>
        ))}
      </nav>

      {/* Collapse Toggle */}
      {windowWidth >= 1024 && (
        <button
          className="w-full py-2.5 border-t border-zinc-800/80 flex items-center justify-center text-zinc-500 hover:bg-zinc-900 hover:text-zinc-300 transition-colors cursor-pointer text-xs"
          onClick={() => setIsCollapsed(!isCollapsed)}
          title={isCollapsed ? "Expand Sidebar" : "Collapse Sidebar"}
        >
          {isCollapsed ? <ChevronRight size={15} /> : <ChevronLeft size={15} />}
        </button>
      )}
    </aside>
  );
});

Sidebar.displayName = 'Sidebar';

export default Sidebar;
