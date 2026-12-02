import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { STATUS, SUBS, mockApi } from "../../test/fixtures";
import { renderApp } from "../../test/renderApp";

const brief = (id: number, name: string) => ({
  id, name, accent: "g2", vlan_id: id + 1, state: "connected" as const,
  active_node_id: 1, active_since: null, failover_enabled: true, xray_running: true,
});

describe("Subscriptions › per network", () => {
  it("turns on per-network fetching and changes one network's route", async () => {
    const api$ = mockApi();
    const sub = { ...SUBS[0]!, per_network: true, networks: [
      { network_id: 1, enabled: true, injection: null, fetch_via: "own" as const, node_count: 6, last_error: "" },
      { network_id: 2, enabled: true, injection: null, fetch_via: "own" as const, node_count: 4, last_error: "" }] };
    api$.listSubs.mockResolvedValue([sub, ...SUBS.slice(1)]);
    api$.getStatus.mockResolvedValue({ ...STATUS, networks: [brief(1, "Home"), brief(2, "IoT")] });
    renderApp("/nodes/subscriptions");
    const list = await screen.findByRole("list", { name: `${sub.name} per network` });
    expect(within(list).getByText("4 nodes")).toBeInTheDocument();
    await userEvent.selectOptions(within(list).getByLabelText("IoT fetches through"), "direct");
    await waitFor(() => expect(api$.updateSub).toHaveBeenCalledWith(sub.id, {
      networks: [{ network_id: 2, enabled: true, fetch_via: "direct", injection: null }] }));
  });
});
