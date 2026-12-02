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
// Only the screens that show the switcher (Shell sets this from the route) talk to the scoped network;
// every other screen, and every write it makes, is network 1's.
let screenScoped = false;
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

export function setScreenScoped(scoped: boolean): void {
  screenScoped = scoped;
}

/** The network this screen's requests go to. */
export function effectiveScope(): number {
  return screenScoped ? current : 1;
}

export function subscribeScope(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function useNetworkScope(): [number, (net: number) => void] {
  return [useSyncExternalStore(subscribeScope, getScope), setScope];
}

/** `path` aimed at network `net` (default: this screen's) when the endpoint is network-scoped. */
export function scopedPath(path: string, net: number = effectiveScope()): string {
  if (net === 1 || path.includes("network=") || !SCOPED.test(path.split("?")[0]!)) return path;
  return withNetwork(path, net);
}

/** `path` aimed at exactly network `net`, 1 included: it wins over the screen's scope. */
export function withNetwork(path: string, net: number): string {
  return `${path}${path.includes("?") ? "&" : "?"}network=${net}`;
}
