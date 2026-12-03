import { t } from "../i18n";

export type AppPath =
  | "/" | "/traffic"
  | "/nodes" | "/nodes/subscriptions"
  | "/tunnel/routing" | "/tunnel/anti-dpi" | "/tunnel/health"
  | "/gateway/networks" | "/gateway/network" | "/gateway/remote-access"
  | "/system/backups" | "/system/access" | "/system/logs" | "/system/panel";

export type SectionId = "home" | "nodes" | "tunnel" | "gateway" | "system";

export interface Tab { label: string; to: AppPath }
export interface Section { id: SectionId; label: string; tabs: [Tab, ...Tab[]] }

export const SECTIONS: readonly Section[] = [
  { id: "home", label: t("Home"), tabs: [{ label: t("Overview"), to: "/" }, { label: t("Traffic"), to: "/traffic" }] },
  { id: "nodes", label: t("Nodes"), tabs: [{ label: t("Servers"), to: "/nodes" }, { label: t("Subscriptions"), to: "/nodes/subscriptions" }] },
  {
    id: "tunnel", label: t("Tunnel"),
    tabs: [{ label: t("Routing"), to: "/tunnel/routing" }, { label: t("Anti-DPI"), to: "/tunnel/anti-dpi" }, { label: t("Health & failover"), to: "/tunnel/health" }],
  },
  { id: "gateway", label: t("Gateway"), tabs: [{ label: t("Networks"), to: "/gateway/networks" }, { label: t("Remote access"), to: "/gateway/remote-access" }] },
  {
    id: "system", label: t("System"),
    tabs: [
      { label: t("Backups"), to: "/system/backups" }, { label: t("Access"), to: "/system/access" },
      { label: t("Logs"), to: "/system/logs" }, { label: t("Panel"), to: "/system/panel" },
    ],
  },
];

/** Bookmarks from the Svelte panel's `#/<view>` URLs. `#/nodes` keeps its meaning, so it is not here. */
export const LEGACY_REDIRECTS: Readonly<Record<string, AppPath>> = {
  "/dashboard": "/",
  "/health": "/traffic",
  "/tuning": "/tunnel/anti-dpi",
  "/routing": "/tunnel/routing",
  "/network": "/gateway/networks",
  "/roadwarrior": "/gateway/remote-access",
  "/operations": "/system/backups",
  "/settings": "/system/panel",
  "/tunnel/failover": "/tunnel/health",
};

const NODE_DETAIL = /^\/nodes\/(?!subscriptions$)[^/]+$/;

export function isNodeDetail(pathname: string): boolean {
  return NODE_DETAIL.test(pathname);
}

const NETWORK_DETAIL = /^\/gateway\/networks\/[^/]+$/;

export function isTabActive(to: AppPath, pathname: string): boolean {
  if (to === "/nodes" && isNodeDetail(pathname)) return true;
  if (to === "/gateway/networks" && NETWORK_DETAIL.test(pathname)) return true;
  return pathname === to;
}

export function sectionForPath(pathname: string): Section {
  return SECTIONS.find((section) => section.tabs.some((tab) => isTabActive(tab.to, pathname))) ?? SECTIONS[0]!;
}

export function titleForPath(pathname: string): string {
  if (isNodeDetail(pathname)) return t("Node");
  if (NETWORK_DETAIL.test(pathname)) return t("Network");
  for (const section of SECTIONS) {
    for (const tab of section.tabs) if (tab.to === pathname) return tab.label;
  }
  return t("Overview");
}
