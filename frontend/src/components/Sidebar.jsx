import { NavLink } from 'react-router-dom';
import { motion } from 'framer-motion';
import { NAV_SECTIONS, MOBILE_NAV } from './navigation';

/**
 * The left rail reads like an index printed down the side of a manifest:
 * numbered entries in signage type, the current one marked with a sticker bar.
 */
function DesktopRail() {
  let counter = 0;
  return (
    <aside className="sticky top-[var(--topbar-height)] hidden h-[calc(100dvh-var(--topbar-height))] w-[var(--rail-width)] shrink-0 flex-col border-r border-foreground bg-background md:flex">
      <nav aria-label="Main" className="flex-1 overflow-y-auto py-5">
        {NAV_SECTIONS.map((section) => (
          <div key={section.title} className="mb-6">
            <p className="eyebrow px-5 pb-2">{section.title}</p>
            <ul>
              {section.items.map((item) => {
                counter += 1;
                const number = String(counter).padStart(2, '0');
                return (
                  <li key={item.path}>
                    <NavLink to={item.path} className="group relative block px-5 py-2.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring">
                      {({ isActive }) => (
                        <>
                          {isActive && (
                            <motion.span
                              layoutId="rail-active"
                              className="absolute inset-y-1 left-0 w-1.5 bg-sticker-400"
                              transition={{ type: 'spring', stiffness: 500, damping: 40 }}
                            />
                          )}
                          <span className="flex items-baseline gap-3">
                            <span className={`font-mono text-[11px] ${isActive ? 'text-foreground' : 'text-muted-foreground'}`}>{number}</span>
                            <span className={`font-sign text-[1.55rem] font-extrabold uppercase leading-none transition-colors ${isActive ? 'text-foreground' : 'text-foreground/45 group-hover:text-foreground'}`}>
                              {item.label}
                            </span>
                          </span>
                          <span className="ml-[34px] mt-1 block text-xs text-muted-foreground">{item.hint}</span>
                        </>
                      )}
                    </NavLink>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </nav>
      <p className="border-t border-foreground/15 px-5 py-4 font-mono text-[10.5px] uppercase leading-relaxed tracking-[0.1em] text-muted-foreground">
        Every figure here is recorded or measured. Simulations say so.
      </p>
    </aside>
  );
}

function MobileNav() {
  return (
    <nav aria-label="Main" className="fixed inset-x-0 bottom-0 z-50 grid border-t border-foreground bg-background md:hidden" style={{ gridTemplateColumns: `repeat(${MOBILE_NAV.length}, minmax(0, 1fr))`, paddingBottom: 'env(safe-area-inset-bottom, 0px)' }}>
      {MOBILE_NAV.map((item) => {
        const Icon = item.icon;
        return (
          <NavLink key={item.path} to={item.path} className="relative flex flex-col items-center gap-1 py-2.5">
            {({ isActive }) => (
              <>
                {isActive && <motion.span layoutId="mobile-active" className="absolute inset-x-6 top-0 h-1 bg-sticker-400" />}
                <Icon size={19} strokeWidth={1.75} className={isActive ? 'text-foreground' : 'text-muted-foreground'} />
                <span className={`font-mono text-[10px] uppercase tracking-[0.08em] ${isActive ? 'text-foreground' : 'text-muted-foreground'}`}>{item.label}</span>
              </>
            )}
          </NavLink>
        );
      })}
    </nav>
  );
}

export default function Sidebar() {
  return (
    <>
      <DesktopRail />
      <MobileNav />
    </>
  );
}
