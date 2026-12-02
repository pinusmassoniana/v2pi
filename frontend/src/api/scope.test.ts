import { describe, expect, it } from "vitest";
import { getScope, scopedPath, setScope } from "./scope";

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

  it("follows the current scope by default", () => {
    setScope(3);
    expect(getScope()).toBe(3);
    expect(scopedPath("/status")).toBe("/status?network=3");
    setScope(1);
    expect(scopedPath("/status")).toBe("/status");
  });
});
