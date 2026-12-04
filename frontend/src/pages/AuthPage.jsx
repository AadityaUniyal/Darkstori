import React, { useState } from 'react';
import { useNavigate, useLocation, Link } from 'react-router-dom';
import { useMutation } from '@tanstack/react-query';
import { motion } from 'framer-motion';
import {
  Mail,
  Lock,
  Eye,
  EyeOff,
  User,
  AlertCircle,
  Loader2,
  CheckCircle2,
  Building2,
  Sparkles,
  ArrowRight,
  ChevronLeft,
  Compass,
  Layers,
  Truck
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { useRole } from '../context/RoleContext';
import { useCity } from '../context/CityContext';
import AmbientBackground from '../components/AmbientBackground';
import './AuthPage.css';

const UNIFIED_PERSONAS = [
  {
    id: 'executive',
    role: 'executive',
    title: 'Executive / Expansion Director',
    badge: 'Cupertino Sapphire & Gold',
    city: 'All 5 Metros',
    icon: Compass,
    accentColor: '#F59E0B',
    targetRoute: '/expansion',
    description: 'Greenfield scouting, competitor Huff gravity displacement, CapEx & breakeven models, portfolio ROI.'
  },
  {
    id: 'store-gm',
    role: 'store-gm',
    title: 'Dark Store General Manager',
    badge: 'Industrial Saffron & Emerald',
    city: 'HSR Layout & Indiranagar',
    icon: Layers,
    accentColor: '#FF9F1C',
    targetRoute: '/decisions',
    description: 'Sub-120s dispatch cadence, single-pass TSP picker routing, Golden Zone slotting, Sigmoid zero-waste.'
  },
  {
    id: 'fleet-commander',
    role: 'fleet-commander',
    title: 'Fleet Commander / NOC Chief',
    badge: 'Last-Mile Swarm Fleet',
    city: 'NOC War Room (5 Cities)',
    icon: Truck,
    accentColor: '#10B981',
    targetRoute: '/dispatch',
    description: '10-minute SLA radar, Clarke-Wright multi-drop VRP dispatch, live Doppler monsoon flood protection.'
  }
];

export default function AuthPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const { login, register, isAuthenticated, demoLogin } = useAuth();
  const { setRole: setGlobalRole } = useRole();
  const { setSelectedCity: setGlobalCity } = useCity();

  const sandboxEnabled = import.meta.env.VITE_ENABLE_SANDBOX === 'true';
  const queryParams = new URLSearchParams(location.search);
  const requestedMode = queryParams.get('mode');
  const initialMode = location.pathname === '/register' || requestedMode === 'register'
    ? 'register'
    : (sandboxEnabled && requestedMode === 'demo' ? 'demo' : 'login');
  const initialRoleParam = queryParams.get('role');
  
  const [authMode, setAuthMode] = useState(initialMode);
  const [selectedRole, setSelectedRole] = useState(initialRoleParam || 'executive');
  const [selectedCity, setSelectedCity] = useState('');

  // Input Fields for New Users & Returning Users
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [fullName, setFullName] = useState('');
  const [organization, setOrganization] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [errors, setErrors] = useState({});
  const [onboardingSuccess, setOnboardingSuccess] = useState(null);

  // Auth Mutation
  const authMutation = useMutation({
    mutationFn: async (payload) => {
      if (authMode === 'login') {
        return await login({ email: payload.email, password: payload.password });
      } else if (authMode === 'register') {
        return await register({
          email: payload.email,
          password: payload.password,
          full_name: payload.fullName,
          organization: payload.organization,
          role: payload.role,
        });
      }
    },
    onSuccess: (data) => {
      setGlobalRole(selectedRole);
      setGlobalCity(selectedCity);
      if (authMode === 'register') {
        setOnboardingSuccess({
          fullName,
          organization,
          role: selectedRole,
          targetRoute: selectedRole === 'store-gm' ? '/decisions' : selectedRole === 'fleet-commander' ? '/dispatch' : '/expansion'
        });
      } else {
        const target = selectedRole === 'store-gm' ? '/decisions' : selectedRole === 'fleet-commander' ? '/dispatch' : '/expansion';
        navigate(target, { replace: true });
      }
    },
    onError: (err) => {
      setErrors({ submit: err.message || 'Authentication failed. Please verify credentials.' });
    }
  });

  const validate = () => {
    const newErrors = {};
    if (!email) {
      newErrors.email = 'Email address is required';
    } else if (!/\S+@\S+\.\S+/.test(email)) {
      newErrors.email = 'Enter a valid email (e.g. operator@darkstori.com)';
    }

    if (authMode === 'register') {
      if (!fullName.trim()) newErrors.fullName = 'Full name is required';
      if (!organization.trim()) newErrors.organization = 'Enterprise organization or network name is required';
      
      // Strict password criteria matching backend
      if (!password) {
        newErrors.password = 'Password is required';
      } else if (password.length < 8) {
        newErrors.password = 'Password must be at least 8 characters';
      } else if (!/[A-Z]/.test(password)) {
        newErrors.password = 'Password must contain at least one uppercase letter (A-Z)';
      } else if (!/[0-9]/.test(password)) {
        newErrors.password = 'Password must contain at least one digit (0-9)';
      }

    } else if (authMode === 'login') {
      if (!password) {
        newErrors.password = 'Password is required';
      }
    }

    setErrors(newErrors);
    return Object.keys(newErrors).length === 0;
  };

  const handleSubmit = (e) => {
    e.preventDefault();
    if (!validate()) return;
    authMutation.mutate({
      email,
      password,
      fullName,
      organization,
      role: selectedRole,
    });
  };

  const handleLaunchPersona = async (persona) => {
    try {
      setGlobalRole(persona.role);
      await demoLogin({
        id: persona.id,
        role: persona.role,
        title: persona.title,
        city: selectedCity || persona.city
      });
      navigate(persona.targetRoute, { replace: true });
    } catch (e) {
      setErrors({ submit: e?.message || 'Failed to initialize operator session.' });
    }
  };

  return (
    <div className="auth-page-root">
      <AmbientBackground />

      {/* Top Bar */}
      <div className="auth-top-bar">
        <Link to="/" className="back-home-link">
          <ChevronLeft size={16} />
          <span>Back to DarkStori Overview</span>
        </Link>
        <div className="auth-brand-badge">
          <span className="brand-dot-pulse" />
          <span>DarkStori Autonomous Operating System</span>
        </div>
      </div>

      <div className="auth-main-card-container">
        <motion.div
          initial={{ opacity: 0, y: 16 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.4 }}
          className="auth-glass-box"
          style={{ maxWidth: authMode === 'register' ? '680px' : '520px' }}
        >
          {/* Header Switcher */}
          <div className="auth-tab-pill-bar">
            <button
              className={`auth-tab-btn ${authMode === 'login' ? 'active' : ''}`}
              onClick={() => { setAuthMode('login'); setErrors({}); }}
            >
              Sign In
            </button>
            <button
              className={`auth-tab-btn ${authMode === 'register' ? 'active' : ''}`}
              onClick={() => { setAuthMode('register'); setErrors({}); }}
            >
              Register New Hub
            </button>
            {sandboxEnabled && (
              <button
                className={`auth-tab-btn ${authMode === 'demo' ? 'active' : ''}`}
                onClick={() => { setAuthMode('demo'); setErrors({}); }}
              >
                <Sparkles size={14} className="sparkle-gold" />
                <span>Local Sandbox</span>
              </button>
            )}
          </div>

          {/* NEW USER ONBOARDING SUCCESS CONFIRMATION */}
          {onboardingSuccess && (
            <div className="p-6 text-center space-y-5">
              <div className="w-16 h-16 rounded-full bg-emerald-500/20 text-emerald-400 mx-auto flex items-center justify-center border border-emerald-500/40">
                <CheckCircle2 size={32} />
              </div>
              <div>
                <h2 className="text-2xl font-bold text-white tracking-tight">Workspace created</h2>
                <p className="text-sm text-white/70 max-w-md mx-auto mt-1.5">
                  Welcome <strong className="text-white">{onboardingSuccess.fullName}</strong>. Add your first verified store from the map before using inventory, dispatch, or optimisation workflows.
                </p>
              </div>

              <div className="p-4 rounded-xl bg-white/[0.04] border border-white/10 text-xs font-mono text-left max-w-md mx-auto space-y-2.5">
                <div className="flex justify-between items-center text-white/70">
                  <span>Store status:</span>
                  <span className="text-amber-400 font-bold">No store registered yet</span>
                </div>
                <div className="flex justify-between items-center text-white/70">
                  <span>Assigned Operational Lens:</span>
                  <span className="text-[#00F0FF] font-bold uppercase">{onboardingSuccess.role}</span>
                </div>
                <div className="flex justify-between items-center text-white/70">
                  <span>Organization:</span>
                  <span className="text-white/90">{onboardingSuccess.organization}</span>
                </div>
              </div>

              <button
                onClick={() => navigate(onboardingSuccess.targetRoute, { replace: true })}
                className="w-full max-w-md mx-auto py-3.5 rounded-xl bg-gradient-to-r from-[#FF9F1C] to-[#FFB703] text-black font-bold text-sm tracking-wide shadow-lg shadow-[#FF9F1C]/25 flex items-center justify-center gap-2 hover:brightness-110 transition-all cursor-pointer"
              >
                  <span>Open workspace and add a store</span>
                <ArrowRight size={16} />
              </button>
            </div>
          )}

          {/* STANDARD SIGN IN / REGISTER FORM */}
          {!onboardingSuccess && authMode !== 'demo' && (
            <div className="auth-form-wrapper">
              <div className="auth-form-header">
                <h2>
                  {authMode === 'login' ? 'Sign In to DarkStori' : 'Provision Enterprise DarkStori Hub'}
                </h2>
                <p>
                  {authMode === 'login'
                    ? 'Enter your credentials to access your dark store operations shift.'
                    : 'Create a workspace first, then register each physical store from an operator-selected location.'}
                </p>
              </div>

              {errors.submit && (
                <div className="auth-error-banner">
                  <AlertCircle size={16} />
                  <span>{errors.submit}</span>
                </div>
              )}

              <form onSubmit={handleSubmit} className="auth-form-fields">
                {authMode === 'register' && (
                  <>
                    {/* SECTION 1: OPERATOR IDENTITY */}
                    <div className="text-[11px] font-mono uppercase tracking-wider text-amber-400/90 font-bold mb-1">
                      1. Operator & Organization
                    </div>
                    <div className="input-group-row">
                      <div className="input-wrap">
                        <label>Full Name</label>
                        <div className="input-with-icon">
                          <User size={16} className="field-icon" />
                          <input
                            type="text"
                            placeholder="e.g. Aaditya Uniyal"
                            value={fullName}
                            onChange={(e) => setFullName(e.target.value)}
                          />
                        </div>
                        {errors.fullName && <span className="field-error">{errors.fullName}</span>}
                      </div>

                      <div className="input-wrap">
                        <label>Company / Brand Name</label>
                        <div className="input-with-icon">
                          <Building2 size={16} className="field-icon" />
                          <input
                            type="text"
                            placeholder="e.g. Zepto Express Hubs"
                            value={organization}
                            onChange={(e) => setOrganization(e.target.value)}
                          />
                        </div>
                        {errors.organization && <span className="field-error">{errors.organization}</span>}
                      </div>
                    </div>

                    {/* SECTION 2: WORKSPACE ROLE */}
                    <div className="text-[11px] font-mono uppercase tracking-wider text-amber-400/90 font-bold mt-3 mb-1">
                      2. Workspace role
                    </div>
                    <div className="input-group-row">
                      <div className="input-wrap">
                        <label>Operational lens</label>
                        <select
                          value={selectedRole}
                          onChange={(e) => setSelectedRole(e.target.value)}
                          className="w-full bg-[#0a0f18] border border-white/10 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-[#F59E0B]"
                        >
                          <option value="executive">Executive — expansion and economics</option>
                          <option value="store-gm">Store GM — floor and inventory</option>
                          <option value="fleet-commander">Fleet commander — dispatch</option>
                        </select>
                      </div>
                    </div>
                  </>
                )}

                {/* SECTION 3: CREDENTIALS */}
                {authMode === 'register' && (
                  <div className="text-[11px] font-mono uppercase tracking-wider text-amber-400/90 font-bold mt-3 mb-1">
                    3. Access credentials
                  </div>
                )}

                <div className="input-wrap">
                  <label>Work Email</label>
                  <div className="input-with-icon">
                    <Mail size={16} className="field-icon" />
                    <input
                      type="email"
                      placeholder="operator@darkstori.com"
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                    />
                  </div>
                  {errors.email && <span className="field-error">{errors.email}</span>}
                </div>

                <div className="input-wrap">
                  <label>Password</label>
                  <div className="input-with-icon">
                    <Lock size={16} className="field-icon" />
                    <input
                      type={showPassword ? 'text' : 'password'}
                      placeholder={authMode === 'register' ? 'Min 8 chars, 1 uppercase, 1 digit' : '••••••••••••'}
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                    />
                    <button
                      type="button"
                      className="toggle-password"
                      onClick={() => setShowPassword(!showPassword)}
                    >
                      {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
                    </button>
                  </div>
                  {errors.password && <span className="field-error">{errors.password}</span>}
                  {authMode === 'register' && (
                    <span className="text-[10px] text-white/40 mt-1 block">
                      Requirement: At least 8 characters with 1 uppercase letter and 1 digit.
                    </span>
                  )}
                </div>

                <button
                  type="submit"
                  disabled={authMutation.isPending}
                  className="auth-submit-btn cursor-pointer mt-4"
                >
                  {authMutation.isPending ? (
                    <span className="flex items-center justify-center gap-2">
                      <Loader2 size={16} className="animate-spin" />
                      Provisioning on Neon PostgreSQL...
                    </span>
                  ) : (
                    <span>
                      {authMode === 'login' ? 'Sign In to DarkStori' : 'Register Workspace & Launch'}
                    </span>
                  )}
                </button>
              </form>
            </div>
          )}

          {/* FAST-PASS ROLES MODE */}
          {sandboxEnabled && !onboardingSuccess && authMode === 'demo' && (
            <div className="p-6 space-y-4">
              <div className="text-center mb-6">
                <h3 className="text-lg font-bold text-white tracking-tight">Local fixture sandbox</h3>
                <p className="text-xs text-white/60 mt-1">
                  Uses generated identities and fixture context for local UI development; it is not live operational telemetry.
                </p>
              </div>

              <div className="space-y-3">
                {UNIFIED_PERSONAS.map((persona) => {
                  const Icon = persona.icon;
                  return (
                    <div
                      key={persona.id}
                      onClick={() => handleLaunchPersona(persona)}
                      className="p-4 rounded-xl bg-white/[0.03] hover:bg-white/[0.07] border border-white/10 hover:border-white/20 transition-all cursor-pointer flex items-center justify-between group"
                    >
                      <div className="flex items-center gap-3.5">
                        <div
                          className="w-10 h-10 rounded-xl flex items-center justify-center shrink-0"
                          style={{ backgroundColor: `${persona.accentColor}20`, color: persona.accentColor }}
                        >
                          <Icon size={20} />
                        </div>
                        <div>
                          <div className="flex items-center gap-2">
                            <span className="font-bold text-xs text-white group-hover:text-amber-400 transition-colors">
                              {persona.title}
                            </span>
                            <span
                              className="px-2 py-0.5 rounded text-[10px] font-mono"
                              style={{ backgroundColor: `${persona.accentColor}15`, color: persona.accentColor }}
                            >
                              {persona.city}
                            </span>
                          </div>
                          <p className="text-[11px] text-white/50 mt-0.5 max-w-md line-clamp-1">
                            {persona.description}
                          </p>
                        </div>
                      </div>
                      <ArrowRight size={16} className="text-white/40 group-hover:text-white transition-all transform group-hover:translate-x-1" />
                    </div>
                  );
                })}
              </div>

              <div className="pt-4 text-center">
                <button
                  onClick={() => setAuthMode('login')}
                  className="text-xs text-white/50 hover:text-white underline transition-colors cursor-pointer"
                >
                  Return to email / password sign in
                </button>
              </div>
            </div>
          )}
        </motion.div>
      </div>
    </div>
  );
}
