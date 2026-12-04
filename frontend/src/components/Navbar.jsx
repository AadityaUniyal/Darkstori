import { memo, useState, useRef, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { 
  Bell, LogOut, ChevronDown, Search, UploadCloud, Webhook, Store,
  Keyboard
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { useCity } from '../context/CityContext';
import CitySelector from './CitySelector';
import ConnectionStatus from './ui/connection-status';
import { ThemeToggle } from './ThemeToggle';
import { useSocketStore } from '../stores/socketStore';
import UniversalDataImporter from './UniversalDataImporter';
import StorefrontSettingsModal from './StorefrontSettingsModal';
import './Navbar.css';
import './CitySelector.css';

const Navbar = memo(() => {
  const { user, isAuthenticated, logout } = useAuth();
  const navigate = useNavigate();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef(null);

  // Notifications State & Modals
  const [notificationsOpen, setNotificationsOpen] = useState(false);
  const [importerOpen, setImporterOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const notifRef = useRef(null);
  const { notifications, markRead, clearNotifications } = useSocketStore();
  const unreadCount = notifications.filter(n => !n.read).length;

  useEffect(() => {
    const handleOpenImporter = () => setImporterOpen(true);
    const handleOpenSettings = () => setSettingsOpen(true);
    window.addEventListener('darkstori:open-importer', handleOpenImporter);
    window.addEventListener('darkstori:open-settings', handleOpenSettings);

    const handleClick = (e) => {
      if (menuRef.current && !menuRef.current.contains(e.target)) {
        setMenuOpen(false);
      }
      if (notifRef.current && !notifRef.current.contains(e.target)) {
        setNotificationsOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClick);
    return () => {
      window.removeEventListener('darkstori:open-importer', handleOpenImporter);
      window.removeEventListener('darkstori:open-settings', handleOpenSettings);
      document.removeEventListener('mousedown', handleClick);
    };
  }, []);

  const initials = user?.full_name ? user.full_name.charAt(0).toUpperCase() : (user?.email ? user.email.charAt(0).toUpperCase() : 'O');

  return (
    <nav className="navbar">
      {/* Left: Brand + Active Store Pill */}
      <div className="flex items-center gap-3">
        <div className="navbar-brand cursor-pointer" onClick={() => navigate('/')}>
          <span className="brand-text">Darkstori</span>
        </div>

        {isAuthenticated && user?.store && (
          <div className="hidden md:flex items-center gap-2 px-2.5 py-1 rounded-md bg-zinc-900 border border-zinc-800 text-xs text-zinc-300">
            <Store size={13} className="text-amber-400 shrink-0" />
            <span className="font-medium truncate max-w-[160px] text-zinc-200">{user.store.name}</span>
            <span className="text-zinc-600">·</span>
            <span className="text-zinc-400">{user.store.city}</span>
          </div>
        )}
      </div>

      {/* Center: Command Palette Trigger */}
      {isAuthenticated && (
        <div className="flex-1 max-w-md mx-4 hidden sm:block">
          <button 
            onClick={() => window.dispatchEvent(new CustomEvent('darkstori:open-command-palette'))}
            className="w-full flex items-center justify-between bg-zinc-900/60 hover:bg-zinc-800/80 border border-zinc-800/80 hover:border-zinc-700 rounded-lg px-3 py-1.5 cursor-pointer transition-all text-left text-xs text-zinc-400 group"
          >
            <div className="flex items-center gap-2 min-w-0">
              <Search className="text-zinc-500 group-hover:text-zinc-300 transition-colors w-3.5 h-3.5 shrink-0" />
              <span className="truncate">Search commands, pages, stores...</span>
            </div>
            <kbd className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-zinc-800 text-zinc-400 border border-zinc-700 shrink-0">⌘K</kbd>
          </button>
        </div>
      )}

      {/* Right Actions */}
      <div className="navbar-actions flex items-center gap-2">
        {isAuthenticated ? (
          <>
            <CitySelector />

            <button
              onClick={() => setImporterOpen(true)}
              className="hidden lg:flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-zinc-900/60 hover:bg-zinc-800 border border-zinc-800 hover:border-zinc-700 text-zinc-300 text-xs font-medium transition-all cursor-pointer"
              title="Import Batch CSV"
            >
              <UploadCloud size={13} className="text-zinc-400" />
              <span>Import</span>
            </button>

            <ConnectionStatus />
            <ThemeToggle />
            
            {/* Notification Drawer */}
            <div className="notification-container relative" ref={notifRef}>
              <button 
                className={`icon-button notification-bell-btn ${unreadCount > 0 ? 'has-unread' : ''}`} 
                title="Notifications"
                onClick={() => setNotificationsOpen(v => !v)}
              >
                <Bell size={15} />
                {unreadCount > 0 && <span className="unread-badge">{unreadCount}</span>}
              </button>

              {notificationsOpen && (
                <div className="notification-drawer">
                  <div className="notification-drawer-header">
                    <h3>Notifications</h3>
                    <div className="notification-header-actions">
                      {unreadCount > 0 && (
                        <button className="mark-read-btn" onClick={() => notifications.forEach(n => markRead(n.id))}>
                          Mark read
                        </button>
                      )}
                      {notifications.length > 0 && (
                        <button className="clear-all-btn" onClick={clearNotifications}>
                          Clear
                        </button>
                      )}
                    </div>
                  </div>
                  <div className="notification-drawer-divider" />
                  <div className="notification-list">
                    {notifications.length === 0 ? (
                      <div className="notification-empty">No notifications</div>
                    ) : (
                      notifications.map(n => (
                        <div 
                          key={n.id} 
                          className={`notification-item ${n.read ? 'read' : 'unread'} ${n.type}`}
                          onClick={() => markRead(n.id)}
                        >
                          <div className="notification-icon-wrap">
                            <span className="notification-dot" />
                          </div>
                          <div className="notification-content">
                            <p className="notification-message">{n.message}</p>
                            <span className="notification-time">{n.timestamp}</span>
                          </div>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              )}
            </div>

            {/* Operator Menu */}
            <div className="user-menu relative" ref={menuRef}>
              <button className="user-button" onClick={() => setMenuOpen((v) => !v)}>
                <span className="user-avatar">{initials}</span>
                <span className="hidden sm:inline user-name text-xs font-medium">{user?.full_name || user?.email?.split('@')[0] || 'Operator'}</span>
                <ChevronDown size={13} className={`user-chevron ${menuOpen ? 'open' : ''}`} />
              </button>
              {menuOpen && (
                <div className="user-dropdown">
                  <div className="user-dropdown-header">
                    <span className="user-dropdown-email">{user?.email}</span>
                    <span className="user-dropdown-role font-mono text-zinc-400 text-[11px]">{user?.organization || 'Workspace'}</span>
                    {user?.store?.name && (
                      <div className="text-[11px] text-amber-400/90 font-medium mt-1">
                        {user.store.name}
                      </div>
                    )}
                  </div>
                  <div className="user-dropdown-divider" />
                  <button
                    onClick={() => {
                      setMenuOpen(false);
                      setSettingsOpen(true);
                    }}
                    className="user-dropdown-item w-full text-left flex items-center justify-between"
                  >
                    <span className="flex items-center gap-2">
                      <Webhook size={14} className="text-zinc-400" />
                      <span>Webhooks & Integrations</span>
                    </span>
                  </button>
                  <button
                    onClick={() => {
                      setMenuOpen(false);
                      window.dispatchEvent(new CustomEvent('darkstori:open-command-palette'));
                    }}
                    className="user-dropdown-item w-full text-left flex items-center justify-between"
                  >
                    <span className="flex items-center gap-2">
                      <Keyboard size={14} className="text-zinc-400" />
                      <span>Command Menu</span>
                    </span>
                    <kbd className="text-[9px] font-mono px-1 py-0.5 rounded bg-zinc-800 text-zinc-400">⌘K</kbd>
                  </button>
                  <div className="user-dropdown-divider" />
                  <button
                    className="user-dropdown-item text-rose-400 hover:text-rose-300 flex items-center gap-2"
                    onClick={() => { logout(); navigate('/login'); }}
                  >
                    <LogOut size={14} />
                    <span>Sign Out</span>
                  </button>
                </div>
              )}
            </div>
          </>
        ) : (
          <div className="flex items-center gap-2">
            <button className="login-btn cursor-pointer text-xs" onClick={() => navigate('/login')}>
              <span>Sign In</span>
            </button>
            <button
              className="px-3.5 py-1.5 rounded-lg bg-amber-400 hover:bg-amber-300 text-black text-xs font-semibold transition-all cursor-pointer shadow-sm"
              onClick={() => navigate('/register')}
            >
              <span>Get Started</span>
            </button>
          </div>
        )}
      </div>
      <UniversalDataImporter isOpen={importerOpen} onClose={() => setImporterOpen(false)} />
      <StorefrontSettingsModal isOpen={settingsOpen} onClose={() => setSettingsOpen(false)} />
    </nav>
  );
});

Navbar.displayName = 'Navbar';

export default Navbar;
