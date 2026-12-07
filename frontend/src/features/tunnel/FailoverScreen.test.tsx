import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { NODES, NODE_HEALTH, NOW_SEC, SUBS, mockApi } from "../../test/fixtures";
import { renderApp } from "../../test/renderApp";
import type { Node } from "../../api/client";
import { countryCounts, failoverRows, flagCountry, fmtHealthy, moved, pickerGroups, pickerNodes } from "./failoverList";

const NO_NODES = { active_node_id: null, active_on_list: false, nodes: [] };

describe("failoverList", () => {
  it("joins the order with nodes, source, health and the healthy run, skipping deleted nodes", () => {
    const rows = failoverRows({ order: [2, 99, 1], ok_since: { "2": NOW_SEC - 900 } }, NODES, NODE_HEALTH, SUBS, 1, NOW_SEC * 1000);
    expect(rows.map((r) => [r.rank, r.name, r.source, r.active, r.healthyFor])).toEqual([
      [1, "de-fra-01", "work", false, 900],
      [2, "nl-ams-03", "work", true, null],
    ]);
    expect(rows[0]!.state).toBe("up · 58 ms");
  });

  it("moves within bounds and formats durations", () => {
    expect(moved([1, 2, 3], 3, -1)).toEqual([1, 3, 2]);
    expect(moved([1, 2, 3], 1, -1)).toEqual([1, 2, 3]);
    expect([fmtHealthy(30), fmtHealthy(720), fmtHealthy(3900)]).toEqual(["< 1 min", "12 min", "1 h 5 min"]);
  });
});

describe("add-nodes picker", () => {
  const node = (id: number, name: string, subscription_id: number | null) => ({ ...NODES[0]!, id, name, subscription_id }) as Node;
  const nodes = [node(10, "🇩🇪DE5-Основной", 1), node(11, "Germany 92 🇩🇪 → relay", 2), node(12, "🇸🇪 Стокгольм, Швеция", 1),
    node(13, "AI-bot", null)];
  const picker = pickerNodes(nodes, [], SUBS);
  const all = { query: "", sub: "all" as const, country: "all" as const };

  it("reads the country from the flag anywhere in the name, else from the last egress check", () => {
    expect([flagCountry("🇩🇪DE5"), flagCountry("Spain 2 🇪🇸 → x"), flagCountry("AI-bot")]).toEqual(["DE", "ES", null]);
    expect(pickerNodes([node(1, "nl-ams-03", 1)], NODE_HEALTH, SUBS)[0]!.country).toBe("NL");
  });

  it("groups by country, unknown last, and narrows by search, subscription and country", () => {
    expect(pickerGroups(picker, all, "en").map((g) => [g.label, g.nodes.length])).toEqual([["Germany", 2], ["Sweden", 1], ["unknown country", 1]]);
    expect(pickerGroups(picker, { ...all, query: "стокгольм" }, "en").map((g) => g.label)).toEqual(["Sweden"]);
    expect(pickerGroups(picker, { ...all, sub: "manual" }, "en").flatMap((g) => g.nodes.map((n) => n.id))).toEqual([13]);
    expect(pickerGroups(picker, { ...all, country: null }, "en").flatMap((g) => g.nodes.map((n) => n.id))).toEqual([13]);
    expect(countryCounts(picker, all, "en").map((c) => [c.country, c.n])).toEqual([["DE", 2], ["SE", 1], [null, 1]]);
  });
});

describe("Tunnel › Health & failover › failover order", () => {
  it("adds, reorders and removes nodes through PUT /failover/order", async () => {
    const api$ = mockApi();
    api$.getFailover.mockResolvedValue({ order: [1, 2], ok_since: {}, ...NO_NODES });
    renderApp("/tunnel/health");
    const list = await screen.findByRole("list", { name: "Failover order" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(2);

    await userEvent.click(screen.getByRole("button", { name: "Add nodes…" }));
    const sheet = await screen.findByRole("dialog", { name: "Add nodes" });
    await userEvent.type(within(sheet).getByRole("searchbox", { name: "Search nodes" }), "fi-hel");
    await userEvent.click(within(sheet).getByRole("checkbox", { name: /fi-hel-02/ }));
    await userEvent.click(within(sheet).getByRole("button", { name: "Add (1)" }));
    await waitFor(() => expect(api$.putFailoverOrder).toHaveBeenLastCalledWith([1, 2, 3]));

    await userEvent.click(await screen.findByRole("button", { name: "Move fi-hel-02 up" }));
    await waitFor(() => expect(api$.putFailoverOrder).toHaveBeenLastCalledWith([1, 3, 2]));

    await userEvent.click(screen.getByRole("button", { name: "Remove nl-ams-03" }));
    await waitFor(() => expect(api$.putFailoverOrder).toHaveBeenLastCalledWith([3, 2]));
  });

  it("saves only the changed switching rule", async () => {
    const api$ = mockApi();
    renderApp("/tunnel/health");
    const rules = await screen.findByRole("region", { name: "Auto-failover" });
    const field = within(rules).getByLabelText(/Healthy time before switching back/);
    await userEvent.clear(field);
    await userEvent.type(field, "30");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api$.putSettings).toHaveBeenCalledWith({ failback_minutes: 30 }));
  });

  it("replaces the upstream-health card on the Overview once the list has nodes", async () => {
    const api$ = mockApi();
    api$.getFailover.mockResolvedValue({ order: [2, 1], ok_since: {}, ...NO_NODES });
    renderApp("/");
    const card = await screen.findByRole("region", { name: "Failover list" });
    expect(within(card).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      expect.stringContaining("de-fra-01"), expect.stringContaining("nl-ams-03"),
    ]);
    expect(screen.queryByRole("region", { name: "Upstream health" })).toBeNull();
  });
});
