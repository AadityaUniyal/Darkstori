/**
 * Darkstori API client.
 *
 * The backend exposes only what the markdown loop needs: auth, stores,
 * ingestion, the decision loop, stock and evaluation evidence. Every wrapper
 * here maps to one of those routes; there are no local fallbacks.
 */

import axios from 'axios';
import { useServerStatus } from '../stores/serverStatusStore';

const BASE_URL = import.meta.env.VITE_API_URL || '';

const apiClient = axios.create({
  baseURL: BASE_URL,
  headers: { 'Content-Type': 'application/json' },
  timeout: 15000,
});

// Attach JWT token to every request
apiClient.interceptors.request.use((config) => {
  const token = localStorage.getItem('auth_token');
  if (token) {
    try {
      const payload = JSON.parse(atob(token.split('.')[1]));
      if (payload.exp * 1000 < Date.now()) {
        localStorage.removeItem('auth_token');
        window.dispatchEvent(new CustomEvent('auth:logout'));
        config.headers.Authorization = '';
        return config;
      }
    } catch { /* ignore malformed tokens */ }
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

// ── Waking server ─────────────────────────────────────────────────────────────
// The API is hosted on a plan that sleeps when idle; the first request after a
// quiet spell can take up to a minute. A request pending longer than SLOW_MS,
// or one that failed without reaching the app, raises the "waking up" notice.
// Reads (and writes that provably never reached a server) are retried for up
// to WAKE_WINDOW_MS. Any response from the app clears the notice.

export const SLOW_MS = 4000;
const WAKE_WINDOW_MS = 75000;
const WAKE_STATUSES = new Set([502, 503, 504]);

const wakeState = () => useServerStatus.getState();

/** True when the error says the app itself was not reached (asleep, booting, or unreachable). */
export function isWakeFailure(error) {
  if (error?.code === 'ERR_CANCELED') return false;
  if (!error?.response) return true;
  return WAKE_STATUSES.has(error.response.status);
}

function retryable(config, error) {
  const method = (config.method || 'get').toLowerCase();
  if (method === 'get' || method === 'head') return true;
  // A write is retried only if it never reached any server (connection refused, DNS, offline).
  return !error.response && error.code === 'ERR_NETWORK';
}

const clearSlowTimer = (config) => {
  if (config?._slowTimer) {
    clearTimeout(config._slowTimer);
    config._slowTimer = null;
  }
};

apiClient.interceptors.request.use((config) => {
  config._wakeStart = config._wakeStart ?? Date.now();
  clearSlowTimer(config);
  config._slowTimer = setTimeout(() => wakeState().markWaking(false), SLOW_MS);
  return config;
});

apiClient.interceptors.response.use(
  (response) => {
    clearSlowTimer(response.config);
    if (wakeState().waking) wakeState().markAwake();
    return response;
  },
  async (error) => {
    const config = error.config;
    clearSlowTimer(config);
    if (!config || !isWakeFailure(error)) {
      if (error.response && wakeState().waking) wakeState().markAwake();
      return Promise.reject(error);
    }
    const elapsed = Date.now() - (config._wakeStart || Date.now());
    if (!retryable(config, error) || elapsed > WAKE_WINDOW_MS) {
      wakeState().markWaking(false);
      return Promise.reject(error);
    }
    config._wakeAttempt = (config._wakeAttempt || 0) + 1;
    wakeState().markWaking(true);
    const delay = Math.min(2000 * config._wakeAttempt, 8000);
    await new Promise((resolve) => { setTimeout(resolve, delay); });
    return apiClient(config);
  },
);

// Handle 401 globally with token refresh
let isRefreshing = false;
let failedQueue = [];

const processQueue = (error, token = null) => {
  failedQueue.forEach(prom => {
    if (error) {
      prom.reject(error);
    } else {
      prom.resolve(token);
    }
  });
  failedQueue = [];
};

apiClient.interceptors.response.use(
  (res) => res,
  async (err) => {
    const originalRequest = err.config;
    if (err.response?.status === 401 && !originalRequest._retry) {
      const refreshToken = localStorage.getItem('refresh_token');
      if (refreshToken && !originalRequest.url?.includes('/auth/')) {
        if (isRefreshing) {
          return new Promise((resolve, reject) => {
            failedQueue.push({ resolve, reject });
          }).then(token => {
            originalRequest.headers.Authorization = `Bearer ${token}`;
            return apiClient(originalRequest);
          });
        }
        originalRequest._retry = true;
        isRefreshing = true;
        try {
          const { data } = await apiClient.post('/api/v1/auth/refresh', { refresh_token: refreshToken });
          localStorage.setItem('auth_token', data.access_token);
          if (data.refresh_token) {
            localStorage.setItem('refresh_token', data.refresh_token);
          }
          processQueue(null, data.access_token);
          originalRequest.headers.Authorization = `Bearer ${data.access_token}`;
          return apiClient(originalRequest);
        } catch (refreshErr) {
          processQueue(refreshErr, null);
          localStorage.removeItem('auth_token');
          localStorage.removeItem('refresh_token');
          window.dispatchEvent(new CustomEvent('auth:logout'));
          if (!window.location.pathname.startsWith('/login')) {
            window.location.href = '/login';
          }
          return Promise.reject(refreshErr);
        } finally {
          isRefreshing = false;
        }
      }
      // No refresh token available — force logout unless in sandbox demo mode
      if (localStorage.getItem('darkstor_persona') || refreshToken?.includes('demo')) {
        return Promise.reject(err);
      }
      localStorage.removeItem('auth_token');
      localStorage.removeItem('refresh_token');
      window.dispatchEvent(new CustomEvent('auth:logout'));
      if (!window.location.pathname.startsWith('/login')) {
        window.location.href = '/login';
      }
    }
    return Promise.reject(err);
  }
);

// ── Auth ───────────────────────────────────────────────────────────────────────

const login = async (credentials) => {
  const response = await apiClient.post('/api/v1/auth/login', credentials);
  if (response.data.access_token) {
    localStorage.setItem('auth_token', response.data.access_token);
    if (response.data.refresh_token) {
      localStorage.setItem('refresh_token', response.data.refresh_token);
    }
  }
  return response.data;
};

const register = async (userData) => {
  const response = await apiClient.post('/api/v1/auth/register', userData);
  if (response.data.access_token) {
    localStorage.setItem('auth_token', response.data.access_token);
    if (response.data.refresh_token) {
      localStorage.setItem('refresh_token', response.data.refresh_token);
    }
  }
  return response.data;
};

const demoLogin = async (persona) => {
  const response = await apiClient.post('/api/v1/auth/demo-login', {
    persona_id: persona.id,
    role: persona.role,
    email: `${persona.id}@darkstor.demo`,
    full_name: persona.title,
  });
  if (response.data.access_token) {
    localStorage.setItem('auth_token', response.data.access_token);
    if (response.data.refresh_token) {
      localStorage.setItem('refresh_token', response.data.refresh_token);
    }
  }
  return response.data;
};

const logout = async () => {
  try {
    const refreshToken = localStorage.getItem('refresh_token');
    await apiClient.post('/api/v1/auth/logout', { refresh_token: refreshToken || '' });
  } catch {
    // Best-effort server-side logout — continue with local cleanup
  }
  localStorage.removeItem('auth_token');
  localStorage.removeItem('refresh_token');
};

const getMe = async () => {
  const response = await apiClient.get('/api/v1/auth/me');
  return response.data;
};

const forgotPassword = async (email) => {
  const response = await apiClient.post('/api/v1/auth/forgot-password', { email });
  return response.data;
};

const resetPassword = async (token, newPassword) => {
  const response = await apiClient.post('/api/v1/auth/reset-password', { token, new_password: newPassword });
  return response.data;
};

// ── Stores ─────────────────────────────────────────────────────────────────────

const getStores = async (params = {}) => {
  const response = await apiClient.get('/api/v1/stores', { params });
  if (Array.isArray(response.data)) return response.data;
  if (Array.isArray(response.data?.stores)) return response.data.stores;
  return [];
};

const getStoreStats = async () => {
  const response = await apiClient.get('/api/v1/stores/stats');
  return response.data;
};

const getStore = async (storeId) => {
  const response = await apiClient.get(`/api/v1/stores/${storeId}`);
  return response.data;
};

const createStore = async (storeData) => {
  const response = await apiClient.post('/api/v1/stores', storeData);
  return response.data;
};

// The cities this workspace operates in: the distinct cities of its stores.
const getFocusCities = async () => {
  const stores = await getStores();
  return [...new Set(stores.map((store) => store.city).filter(Boolean))].map((city) => ({ city }));
};

// ── Ingestion ──────────────────────────────────────────────────────────────────

/**
 * Post a file's worth of batch snapshots in one transaction. Pass
 * `idempotencyKey` (e.g. a hash of the file) so re-sending the same file is a
 * no-op; the server then answers with `replayed: true`.
 */
const syncInventoryBatchesBulk = async (batches, { idempotencyKey } = {}) => {
  const response = await apiClient.post('/api/v1/ingestion/inventory/batches/bulk', batches, {
    headers: idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined,
    timeout: 60000,
  });
  return response.data;
};

const syncInventoryBatch = async (batch) => {
  const response = await apiClient.post('/api/v1/ingestion/inventory/batches', batch);
  return response.data;
};

const ingestOrderEvent = async (event) => {
  const response = await apiClient.post('/api/v1/ingestion/orders', event);
  return response.data;
};

const testStorefrontWebhook = async (data) => {
  const response = await apiClient.post('/api/v1/ingestion/storefront/webhook/test', data);
  return response.data;
};

// ── Health ─────────────────────────────────────────────────────────────────────

const getHealth = async () => {
  const response = await apiClient.get('/api/health/live');
  return response.data;
};

/** Fire-and-forget request that starts a sleeping server booting. */
const prewarm = () => {
  getHealth().catch(() => { /* the waking notice reports failures */ });
};

// ── Markdown decision loop ─────────────────────────────────────────────────────

const getDecisionQueue = async (city) => {
  const response = await apiClient.get('/api/v1/decision-loop', { params: { city } });
  return response.data;
};

const getDecisionImpact = async (days = 90) => {
  const response = await apiClient.get('/api/v1/decision-loop/impact', { params: { days } });
  return response.data;
};

const applyDecisionRecommendation = async (recommendationId, { batch_version, physical_count, shrinkage_reason } = {}) => {
  const response = await apiClient.post(
    `/api/v1/decision-loop/${encodeURIComponent(recommendationId)}/apply`,
    // batch_version lets the server reject the apply if the batch changed since the queue loaded.
    { batch_version, physical_count, shrinkage_reason },
    { headers: { 'Idempotency-Key': window.crypto?.randomUUID?.() || `${Date.now()}-${recommendationId}` } },
  );
  return response.data;
};

const recordDecisionFeedback = async (recommendationId, outcome, reason) => {
  const response = await apiClient.post(
    `/api/v1/decision-loop/${encodeURIComponent(recommendationId)}/feedback`,
    { outcome, reason },
  );
  return response.data;
};

const recordDecisionOutcome = async (recommendationId, outcome) => {
  const response = await apiClient.post(
    `/api/v1/decision-loop/${encodeURIComponent(recommendationId)}/outcome`,
    outcome,
  );
  return response.data;
};

const getStorePolicies = async (city) => {
  const response = await apiClient.get('/api/v1/decision-loop/policies', { params: city ? { city } : {} });
  return response.data;
};

const setStorePolicy = async (storeId, policy, explorationRate) => {
  const body = explorationRate == null ? { policy } : { policy, exploration_rate: explorationRate };
  const response = await apiClient.put(`/api/v1/decision-loop/stores/${storeId}/markdown-policy`, body);
  return response.data;
};

const getInboundSigningStatus = async () => {
  const response = await apiClient.get('/api/v1/ingestion/storefront/webhook/secret');
  return response.data;
};

const rotateInboundSigningSecret = async () => {
  const response = await apiClient.post('/api/v1/ingestion/storefront/webhook/secret/rotate');
  return response.data;
};

const getPolicyEvaluation = async (days = 90) => {
  const response = await apiClient.get('/api/v1/decision-loop/policy-evaluation', { params: { days } });
  return response.data;
};

const getPolicySimulation = async ({ elasticity = 1.5, load_factor = 1.0 } = {}) => {
  const response = await apiClient.get('/api/v1/decision-loop/policy-simulation', {
    params: { elasticity, load_factor },
    timeout: 30000,
  });
  return response.data;
};

// ── Stock ledger ───────────────────────────────────────────────────────────────

const getStock = async (city) => {
  const response = await apiClient.get('/api/v1/stock', { params: city ? { city } : {} });
  return response.data;
};

const getStockMovements = async (batchId) => {
  const response = await apiClient.get(`/api/v1/stock/${encodeURIComponent(batchId)}/movements`);
  return response.data;
};

// ── Evaluation evidence (public) ───────────────────────────────────────────────

const getEvidenceIndex = async () => {
  const response = await apiClient.get('/api/v1/evidence');
  return response.data;
};

const getEvidenceReport = async (name) => {
  const response = await apiClient.get(`/api/v1/evidence/${encodeURIComponent(name)}`);
  return response.data;
};

export const api = {
  // Auth
  login,
  demoLogin,
  register,
  logout,
  getMe,
  forgotPassword,
  resetPassword,

  // Stores
  getStores,
  getStoreStats,
  getStore,
  createStore,
  getFocusCities,

  // Ingestion
  syncInventoryBatchesBulk,
  syncInventoryBatch,
  ingestOrderEvent,
  testStorefrontWebhook,

  // Decision loop
  getDecisionQueue,
  getDecisionImpact,
  applyDecisionRecommendation,
  recordDecisionFeedback,
  recordDecisionOutcome,
  getPolicySimulation,
  getPolicyEvaluation,
  getInboundSigningStatus,
  rotateInboundSigningSecret,
  getStorePolicies,
  setStorePolicy,

  // Stock
  getStock,
  getStockMovements,

  // Evidence
  getEvidenceIndex,
  getEvidenceReport,

  // System
  getHealth,
  prewarm,
};

export default apiClient;
