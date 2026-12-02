import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { mockApi, mockSystem } from "../test/fixtures";
import { renderApp } from "../test/renderApp";
import { LEGACY_REDIRECTS, SECTIONS, isTabActive, sectionForPath, titleForPath } from "./nav";

// The shell needs the query client, auth context and a backend; System's screens read their own routes.
function renderAt(path: string) {
  mockSystem(mockApi());
  return renderApp(path).router;
}

const TABS = SECTIONS.flatMap((s) => s.tabs.map((t) => [s.label, t.label, t.to] as const));

describe("navigation model", () => {
  it("has 15 uniquely named tabs in the five approved sections", () => {
    expect(SECTIONS.map((s) => s.label)).toEqual(["Home", "Nodes", "Tunnel", "Gateway", "System"]);
    expect(TABS).toHaveLength(15);
    expect(new Set(TABS.map(([, label]) => label)).size).toBe(15);
  });

  it("treats a node detail as the Servers tab of Nodes, and titles every tab", () => {
    expect(isTabActive("/nodes", "/nodes/12")).toBe(true);
    expect(isTabActive("/nodes", "/nodes/subscriptions")).toBe(false);
    expect(sectionForPath("/nodes/12").id).toBe("nodes");
    expect(sectionForPath("/traffic").id).toBe("home");
    expect(titleForPath("/nodes/12")).toBe("Node");
    expect(titleForPath("/tunnel/health")).toBe("Health & failover");
    expect(isTabActive("/gateway/networks", "/gateway/networks/2")).toBe(true);
    expect(titleForPath("/gateway/networks/2")).toBe("Network");
  });
});

// Rebuilt screens show a card of their own instead of the placeholder.
const BUILT: Readonly<Record<string, string>> = {
  "/": "Status", "/traffic": "Failover history", "/nodes": "Servers toolbar", "/nodes/subscriptions": "Subscription fetching",
  "/tunnel/routing": "Rules", "/tunnel/anti-dpi": "Anti-DPI profiles", "/tunnel/health": "Current state", "/tunnel/failover": "Switching rules", "/gateway/networks": "Client networks", "/gateway/network": "Gateway Segment",
  "/gateway/remote-access": "Remote Access Inbound", "/system/backups": "Backup & restore", "/system/access": "Password", "/system/logs": "Logs", "/system/panel": "Traffic stats",
};

describe("router", () => {
  it.each(TABS)("%s › %s renders at %s", async (section, tab, path) => {
    renderAt(path);
    const card = BUILT[path];
    if (card) expect(await screen.findByRole("region", { name: card })).toBeInTheDocument();
    else expect(await screen.findByText(`${section} › ${tab}`)).toBeInTheDocument();
  });

  it("renders a node detail, while the static subscriptions route wins over the node id", async () => {
    renderAt("/nodes/2");
    expect(await screen.findByRole("dialog", { name: "de-fra-01" })).toBeInTheDocument();
    const router = renderAt("/nodes/subscriptions");
    await waitFor(() => expect(router.state.matches.at(-1)?.routeId).toBe("/nodes/subscriptions"));
  });

  it.each(Object.entries(LEGACY_REDIRECTS))("old bookmark %s lands on %s", async (from, to) => {
    const router = renderAt(from);
    await waitFor(() => expect(router.state.location.pathname).toBe(to));
  });

  it("starts loading a section's screens when its link is hovered or focused", async () => {
    const router = renderAt("/nodes");
    expect(router.options.defaultPreload).toBe("intent");
    const preload = vi.spyOn(router, "preloadRoute");
    await userEvent.hover(await screen.findByRole("link", { name: "Anti-DPI" }));
    await waitFor(() => expect(preload).toHaveBeenCalledWith(expect.objectContaining({ to: "/tunnel/anti-dpi" })));
  });

  it("sends an unknown screen to Home", async () => {
    const router = renderAt("/no-such-screen");
    await waitFor(() => expect(router.state.location.pathname).toBe("/"));
  });
});
