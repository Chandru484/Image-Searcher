/**
 * Resolve the backend base URL.
 *
 * Local development defaults to the local backend. Production builds set
 * VITE_API_BASE at build time (e.g. https://storeimage-finder-api.onrender.com).
 * A trailing slash is stripped so `${API_BASE}/api/...` never doubles it.
 */
export const DEFAULT_API_BASE = "http://127.0.0.1:8001";

export const resolveApiBase = (env) => {
  const raw = env && env.VITE_API_BASE;
  const value = typeof raw === "string" ? raw.trim() : "";
  if (!value) return DEFAULT_API_BASE;
  return value.replace(/\/+$/, "");
};
