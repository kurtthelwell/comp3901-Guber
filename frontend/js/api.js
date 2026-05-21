/**
 * Guber API client
 * Wraps all server endpoints with auth headers, error handling, and storage.
 *
 * Usage:
 *   import api from '../js/api.js';
 *   const data = await api.login(email, password);
 *   const schedule = await api.getSchedule();
 */

const API_BASE = window.API_BASE || 'http://localhost:5000';

// ── Token storage ────────────────────────────────────────────────────────────

const Auth = {
  setSession(data) {
    localStorage.setItem('guber_token', data.token);
    localStorage.setItem('guber_user',  JSON.stringify({
      user_id: data.user_id,
      name:    data.name,
      role:    data.role,
    }));
  },
  getToken()   { return localStorage.getItem('guber_token'); },
  getUser()    {
    const raw = localStorage.getItem('guber_user');
    return raw ? JSON.parse(raw) : null;
  },
  getRole()    { return Auth.getUser()?.role ?? null; },
  isLoggedIn() { return Boolean(Auth.getToken()); },
  clear() {
    localStorage.removeItem('guber_token');
    localStorage.removeItem('guber_user');
  },
};

// ── Core fetch wrapper ────────────────────────────────────────────────────────

async function request(method, path, body = null, isFormData = false) {
  const headers = {};
  const token = Auth.getToken();
  if (token) headers['Authorization'] = `Bearer ${token}`;
  if (body && !isFormData) headers['Content-Type'] = 'application/json';

  const options = { method, headers };
  if (body) options.body = isFormData ? body : JSON.stringify(body);

  let res;
  try {
    res = await fetch(`${API_BASE}${path}`, options);
  } catch (err) {
    throw new ApiError(0, 'Network error — is the server running?');
  }

  // Handle 401 globally: clear session and reload to login
  if (res.status === 401) {
    Auth.clear();
    if (!path.includes('/auth/login')) window.location.href = '/login.html';
    const data = await res.json().catch(() => ({}));
    throw new ApiError(401, data.error || 'Session expired');
  }

  let json;
  try { json = await res.json(); }
  catch { json = {}; }

  if (!res.ok) {
    throw new ApiError(res.status, json.error || `HTTP ${res.status}`);
  }
  return json;
}

class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
    this.name = 'ApiError';
  }
}

// ── Auth endpoints ────────────────────────────────────────────────────────────

const api = {

  Auth, // expose for components

  // POST /api/auth/login
  async login(email, password) {
    const data = await request('POST', '/api/auth/login', { email, password });
    Auth.setSession(data);
    return data;
  },

  logout() {
    Auth.clear();
    window.location.href = '/login.html';
  },

  // POST /api/auth/register
  async register(payload) {
    const data = await request('POST', '/api/auth/register', payload);
    Auth.setSession(data);
    return data;
  },

  // ── User profile ────────────────────────────────────────────────────────────

  // GET /api/user/profile
  async getProfile() {
    return request('GET', '/api/user/profile');
  },

  // PUT /api/user/profile
  async updateProfile(payload) {
    return request('PUT', '/api/user/profile', payload);
  },

  // PATCH /api/user/addresses/:id/primary
  async setPrimaryAddress(addressId) {
    return request('PATCH', `/api/user/addresses/${addressId}/primary`);
  },

  // DELETE /api/user/addresses/:id
  async deleteAddress(addressId) {
    return request('DELETE', `/api/user/addresses/${addressId}`);
  },

  // PATCH /api/notifications/read
  async markNotificationsRead(ids = null) {
    return request('PATCH', '/api/notifications/read', ids ? { ids } : {});
  },

  // GET /api/driver/history
  async getDriverHistory() {
    return request('GET', '/api/driver/history');
  },

  // ── Resident endpoints ──────────────────────────────────────────────────────

  // GET /api/schedule?date=&status=&community=
  async getSchedule(params = {}) {
    const qs = new URLSearchParams(params).toString();
    return request('GET', `/api/schedule${qs ? '?' + qs : ''}`);
  },

  // GET /api/notifications
  async getNotifications() {
    return request('GET', '/api/notifications');
  },

  // GET /api/zones
  async getZones() {
    return request('GET', '/api/zones');
  },

  // GET /api/communities/status
  async getCommunityStatus() {
    return request('GET', '/api/communities/status');
  },

  // POST /api/request-pickup
  async requestPickup({ address_id, request_type = 'standard', preferred_date, notes }) {
    return request('POST', '/api/request-pickup', {
      address_id, request_type, preferred_date, notes,
    });
  },

  // POST /api/bin-scan  (multipart/form-data)
  async binScan(formData) {
    return request('POST', '/api/bin-scan', formData, true);
  },

  // GET /api/health
  async health() {
    return request('GET', '/api/health');
  },

  // ── Admin endpoints ─────────────────────────────────────────────────────────

  // GET /api/admin/trucks
  async getTrucks() {
    return request('GET', '/api/admin/trucks');
  },

  // GET /api/admin/routes/:id/stops
  async getRouteStops(routeId) {
    return request('GET', `/api/admin/routes/${routeId}/stops`);
  },

  // POST /api/admin/override
  async adminOverride(payload) {
    return request('POST', '/api/admin/override', payload);
  },

  // POST /api/admin/threshold
  async setThreshold(threshold) {
    return request('POST', '/api/admin/threshold', { threshold });
  },

  // POST /api/admin/truck-capacity
  async setTruckCapacity(truck_id, capacity_kg) {
    return request('POST', '/api/admin/truck-capacity', { truck_id, capacity_kg });
  },

  // POST /api/admin/generate-default-schedule
  async generateDefaultSchedule(date) {
    return request('POST', '/api/admin/generate-default-schedule', date ? { date } : {});
  },

  // POST /api/admin/run-scheduler
  async runScheduler(date) {
    return request('POST', '/api/admin/run-scheduler', date ? { date } : {});
  },

  // GET /api/admin/waste-categories
  async getWasteCategories() {
    return request('GET', '/api/admin/waste-categories');
  },

  // POST /api/admin/waste-categories
  async createWasteCategory(name, description = '') {
    return request('POST', '/api/admin/waste-categories', { name, description });
  },

  // PUT /api/admin/waste-categories/:id
  async updateWasteCategory(id, payload) {
    return request('PUT', `/api/admin/waste-categories/${id}`, payload);
  },

  // DELETE /api/admin/waste-categories/:id
  async deactivateWasteCategory(id) {
    return request('DELETE', `/api/admin/waste-categories/${id}`);
  },

  // GET /api/reports/collection-frequency?start_date=&end_date=
  async reportCollectionFrequency(params = {}) {
    const qs = new URLSearchParams(params).toString();
    return request('GET', `/api/reports/collection-frequency${qs ? '?' + qs : ''}`);
  },

  // GET /api/reports/clearance-time?start_date=&end_date=
  async reportClearanceTime(params = {}) {
    const qs = new URLSearchParams(params).toString();
    return request('GET', `/api/reports/clearance-time${qs ? '?' + qs : ''}`);
  },

  // GET /api/user/addresses
  async getAddresses() {
    return request('GET', '/api/user/addresses');
  },

  // POST /api/user/addresses
  async addAddress(payload) {
    return request('POST', '/api/user/addresses', payload);
  },

  // GET /api/driver/route
  async getDriverRoute() {
    return request('GET', '/api/driver/route');
  },

  // POST /api/driver/stops/:id/complete
  async completeStop(stopId) {
    return request('POST', `/api/driver/stops/${stopId}/complete`);
  },

  // POST /api/driver/incident
  async reportIncident(payload) {
    return request('POST', '/api/driver/incident', payload);
  },

  // GET /api/trucks/:id/location
  async getTruckLocation(truckId) {
    return request('GET', `/api/trucks/${truckId}/location`);
  },

  // POST /api/auth/otp  ← STUB (requires SMS provider)
  async requestOtp(_phone) {
    throw new ApiError(501, '[STUB] OTP requires an SMS provider (e.g. Twilio). Not yet implemented.');
  },
};

// ── UI helpers ───────────────────────────────────────────────────────────────

/**
 * Show an inline toast message in a container element.
 * @param {HTMLElement} el - element with class 'toast'
 * @param {string} message
 * @param {'error'|'success'|'info'} type
 */
function showToast(el, message, type = 'error') {
  if (!el) return;
  el.className = `toast toast-${type}`;
  el.textContent = message;
  el.classList.remove('hidden');
  if (type !== 'error') {
    setTimeout(() => el.classList.add('hidden'), 4000);
  }
}

function hideToast(el) {
  if (el) el.classList.add('hidden');
}

/**
 * Show/hide a loading spinner on a button.
 */
function setLoading(btn, loading) {
  if (!btn) return;
  if (loading) {
    btn.dataset.originalText = btn.textContent;
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner"></span>';
  } else {
    btn.disabled = false;
    btn.textContent = btn.dataset.originalText || btn.textContent;
  }
}

export default api;
export { Auth, showToast, hideToast, setLoading, ApiError };
