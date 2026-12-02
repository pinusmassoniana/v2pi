import { describe, expect, it, vi } from "vitest";
import { getScope, scopedPath, setScope, setScreenScoped } from "./scope";

describe("scopedPath", () => {
  it("adds the network only to network-scoped endpoints", () => {
    expect(scopedPath("/routing", 2)).toBe("/routing?network=2");
    expect(scopedPath("/nodes/5/apply", 3)).toBe("/nodes/5/apply?network=3");
    expect(scopedPath("/logs?source=app&lines=5", 2)).toBe("/logs?source=app&lines=5&network=2");
    expect(scopedPath("/nodes", 2)).toBe("/nodes");
    expect(scopedPath("/networks", 2)).toBe("/networks");
    expect(scopedPath("/routing", 1)).toBe("/routing");
    expect(scopedPath("/status?network=4", 2)).toBe("/status?network=4");
  });

  it("follows the current scope on a scoped screen", () => {
    setScreenScoped(true);
    setScope(3);
    expect(getScope()).toBe(3);
    expect(scopedPath("/status")).toBe("/status?network=3");
    setScope(1);
    expect(scopedPath("/status")).toBe("/status");
  });
});

describe("scope boundaries", () => {
  it("an explicit network always rides, even network 1 while another is in scope", async () => {
    const { withNetwork, setScreenScoped } = await import("./scope");
    setScreenScoped(true);
    setScope(2);
    expect(withNetwork("/nodes/5/apply", 1)).toBe("/nodes/5/apply?network=1");
    expect(scopedPath(withNetwork("/nodes/5/apply", 1))).toBe("/nodes/5/apply?network=1");
    setScope(1);
  });

  it("screens without the switcher talk to network 1", async () => {
    const { setScreenScoped } = await import("./scope");
    setScope(2);
    setScreenScoped(false);
    expect(scopedPath("/settings")).toBe("/settings");
    setScreenScoped(true);
    expect(scopedPath("/settings")).toBe("/settings?network=2");
    setScope(1);
  });

  it("a deleted network in scope falls back to network 1 and the request is retried", async () => {
    const { api } = await import("./client");
    const { setScreenScoped } = await import("./scope");
    setScreenScoped(true);
    setScope(7);
    const seen: string[] = [];
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      seen.push(String(url));
      return String(url).includes("network=7")
        ? new Response(JSON.stringify({ detail: "no network 7" }), { status: 404 })
        : new Response(JSON.stringify({ rules: [] }), { status: 200 });
    });
    await api.getRouting();
    expect(seen).toEqual(["/api/routing?network=7", "/api/routing"]);
    expect(getScope()).toBe(1);
    fetchMock.mockRestore();
  });
});
