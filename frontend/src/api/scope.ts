import { useSyncExternalStore } from "react";

/**
 * Which client network the panel is looking at. Network 1 is the default and sends no parameter;
 * any other id rides on every network-scoped request as `?network=<id>`. Read once from `?net=`
 * (a shared link) or localStorage, and kept in localStorage.
 */
const STORAGE_KEY = "v2pi:network";

// Mirrors the backend's _NETWORK_SCOPED (api/deps.py): any other endpoint refuses `network`.
const SCOPED = /^\/(nodes\/\d+\/(apply|disconnect)|xray\/(start|stop)|rollback|connect-best|routing(\/.*)?|failover(\/.*)?|settings(\/reset)?|profiles\/default|profiles\/\d+\/apply-active|traffic\/.*|events|logs|diagnostics|status)$/;

function initial(): number {
  const parse = (raw: string | null | undefined) => (raw && /^\d+$/.test(raw) ? Number(raw) : null);
  try {
    const fromUrl = typeof location !== "undefined" ? parse(new URLSearchParams(location.search).get("net")) : null;
    return fromUrl ?? parse(localStorage.getItem(STORAGE_KEY)) ?? 1;
  } catch {
    return 1;
  }
}

let current = initial();
const listeners = new Set<() => void>();

export function getScope(): number {
  return current;
}

export function setScope(net: number): void {
  if (net === current) return;
  current = net;
  try { localStorage.setItem(STORAGE_KEY, String(net)); } catch { /* private mode */ }
  listeners.forEach((fn) => fn());
}

export function subscribeScope(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function useNetworkScope(): [number, (net: number) => void] {
  return [useSyncExternalStore(subscribeScope, getScope), setScope];
}

/** `path` aimed at network `net` (default: the current scope) when the endpoint is network-scoped. */
export function scopedPath(path: string, net: number = current): string {
  if (net === 1 || path.includes("network=") || !SCOPED.test(path.split("?")[0]!)) return path;
  return `${path}${path.includes("?") ? "&" : "?"}network=${net}`;
}
