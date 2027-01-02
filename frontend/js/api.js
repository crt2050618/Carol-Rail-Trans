/* AeroPattern Backend API Client */
window.AeroAPI = (() => {
  async function request(url, options = {}) {
    const resp = await fetch(url, {
      headers: {
        ...(options.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
        ...(options.headers || {}),
      },
      ...options,
    });
    const text = await resp.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { detail: text };
    }
    if (!resp.ok) {
      throw new Error(data.detail || data.error || `请求失败 (HTTP ${resp.status})`);
    }
    return data;
  }

  return {
    getSettings: () => request("/api/settings", {signal: window.AbortSignal?.timeout?.(15000)}),
    saveSettings: (payload) =>
      request("/api/settings", { method: "POST", body: JSON.stringify(payload) }),
    getStats: () => request("/api/data/stats"),
    clearDemo: () => request("/api/data/clear-demo", { method: "POST" }),
    restoreDemo: () => request("/api/data/restore-demo", { method: "POST" }),
    pruneOld: (days) =>
      request(`/api/data/prune-old${days !== undefined ? `?days=${days}` : ""}`, {
        method: "POST",
      }),

    // Flights
    getPopularFlights: (includeDemo) =>
      request(`/api/flights/popular?include_demo=${includeDemo}`),
    getFlightPattern: (flightNo, days, includeDemo, leg) =>
      request(`/api/flights/${encodeURIComponent(flightNo)}?${new URLSearchParams({days, include_demo: includeDemo, ...leg})}`),
    probeFlightLive: (flightNo) =>
      request(`/api/flights/${encodeURIComponent(flightNo)}/probe-live?save_if_hit=true`, {
        method: "POST",
      }),

    // Routes
    getPopularRoutes: (includeDemo) =>
      request(`/api/routes/popular?include_demo=${includeDemo}`),
    compareRoute: (origin, dest, days, bidirectional, includeDemo, sameCity = true) =>
      request(
        `/api/routes/compare?origin=${encodeURIComponent(origin)}&destination=${encodeURIComponent(dest)}&days=${days}&bidirectional=${bidirectional}&same_city=${sameCity}&include_demo=${includeDemo}`
      ),

    // Aircraft & Liveries
    getLiveries: () => request("/api/aircraft/liveries"),
    getAircraftHistory: (reg, days, includeDemo) =>
      request(`/api/aircraft/${encodeURIComponent(reg)}?days=${days}&include_demo=${includeDemo}`),
    probeAircraftLive: (reg) =>
      request(`/api/aircraft/${encodeURIComponent(reg)}/probe-live?save_if_hit=true`, {
        method: "POST",
      }),

    // Watchlist & Collector
    getWatchlist: () => request("/api/watchlist"),
    addWatchlist: (payload) =>
      request("/api/watchlist", { method: "POST", body: JSON.stringify(payload) }),
    updateWatchlist: (id, payload) =>
      request(`/api/watchlist/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
    deleteWatchlist: (id) =>
      request(`/api/watchlist/${id}`, { method: "DELETE" }),
    collectNow: () => request("/api/watchlist/collect-now", { method: "POST" }),
    sweepRegional: (zones = null) =>
      request("/api/watchlist/sweep-regional", {
        method: "POST",
        body: JSON.stringify({ zones, max_route_lookups: 60 }),
      }),
    syncCloud: (pullGit = true, pushGit = true) =>
      request(`/api/watchlist/sync-cloud?pull_git=${pullGit}&push_git=${pushGit}`, { method: "POST" }),
    exportCloudWatchlist: () =>
      request("/api/watchlist/export-cloud-watchlist", { method: "POST" }),

    // Importer
    parseText: (payload) =>
      request("/api/import/parse-text", { method: "POST", body: JSON.stringify(payload) }),
    parseImage: (formData) =>
      request("/api/import/parse-image", { method: "POST", body: formData }),
    commitImport: (records, source) =>
      request("/api/import/commit", {
        method: "POST",
        body: JSON.stringify({ records, source }),
      }),

    // Auth & Shared Vault
    getAuthStatus: () => request("/api/auth/status"),
    registerAuth: (username, password) =>
      request("/api/auth/register", { method: "POST", body: JSON.stringify({ username, password }) }),
    loginAuth: (username, password) =>
      request("/api/auth/login", { method: "POST", body: JSON.stringify({ username, password }) }),
    logoutAuth: () => request("/api/auth/logout", { method: "POST" }),
    syncAuthVault: () => request("/api/auth/sync-vault", { method: "POST" }),

    // AI
    analyzeFlightAI: (payload) =>
      request("/api/ai/analyze-flight", { method: "POST", body: JSON.stringify(payload) }),
    analyzeRouteAI: (payload) =>
      request("/api/ai/analyze-route", { method: "POST", body: JSON.stringify(payload) }),
    chatAI: (payload) =>
      request("/api/ai/chat", { method: "POST", body: JSON.stringify(payload) }),
    testAIProvider: (providerId) =>
      request(`/api/ai/test/${encodeURIComponent(providerId)}`, { method: "POST" }),
  };
})();
