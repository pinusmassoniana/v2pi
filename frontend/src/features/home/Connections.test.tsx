import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { STATUS, mockApi } from "../../test/fixtures";
import { renderApp } from "../../test/renderApp";

const brief = (id: number, name: string, active: number | null) => ({
  id, name, accent: "g2", vlan_id: id + 1, state: active ? "connected" as const : "disconnected" as const,
  active_node_id: active, active_since: null, failover_enabled: true, xray_running: active !== null,
});

describe("Overview › Connections", () => {
  it("shows every network and the node it uses", async () => {
    const api$ = mockApi();
    api$.getStatus.mockResolvedValue({ ...STATUS, networks: [brief(1, "Home", 1), brief(2, "IoT", null)] });
    renderApp("/");
    const card = await screen.findByRole("region", { name: "Connections" });
    expect(await within(card).findByText("nl-ams-03")).toBeInTheDocument();
    expect(within(card).getByText("IoT")).toBeInTheDocument();
    expect(within(card).getByText("not connected")).toBeInTheDocument();
    expect(within(card).getByText("down")).toBeInTheDocument();
  });

  it("is absent with one network", async () => {
    mockApi();
    renderApp("/");
    await screen.findByRole("region", { name: "Status" });
    expect(screen.queryByRole("region", { name: "Connections" })).toBeNull();
  });
});
