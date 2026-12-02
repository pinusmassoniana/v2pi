import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { settleConfirm } from "../../components/confirm";
import { STATUS, mockApi, mockNodeGroups } from "../../test/fixtures";
import { renderApp } from "../../test/renderApp";

afterEach(() => { act(() => settleConfirm(false)); localStorage.clear(); });

const brief = (id: number, name: string, active: number | null) => ({
  id, name, accent: "g2", vlan_id: id + 1, state: active ? "connected" as const : "disconnected" as const,
  active_node_id: active, active_since: null, failover_enabled: true, xray_running: true,
});

async function openServers() {
  const api$ = mockNodeGroups(mockApi());
  api$.getStatus.mockResolvedValue({ ...STATUS, networks: [brief(1, "Home", 1), brief(2, "IoT", null)] });
  renderApp("/nodes");
  await waitFor(() => expect(document.querySelector('[data-node-name="de-fra-01"]')).not.toBeNull());
  return api$;
}

describe("Servers › Connect in a network", () => {
  it("connects a node in the picked network only", async () => {
    const api$ = await openServers();
    const row = document.querySelector<HTMLElement>('tr[data-node-name="de-fra-01"]')!;
    await userEvent.click(await within(row).findByRole("button", { name: "Connect de-fra-01" }));
    await userEvent.click(await screen.findByRole("menuitem", { name: /IoT/ }));
    await waitFor(() => expect(api$.apply).toHaveBeenCalledWith(2, 2));
  });

  it("a network already on the node disconnects it, after asking", async () => {
    const api$ = await openServers();
    const row = document.querySelector<HTMLElement>('tr[data-node-name="nl-ams-03"]')!;
    expect(within(row).getByText("Home")).toBeInTheDocument();          // used-by chip
    await userEvent.click(within(row).getByRole("button", { name: "Connect nl-ams-03" }));
    await userEvent.click(await screen.findByRole("menuitem", { name: /Home/ }));
    await act(() => settleConfirm(true));
    await waitFor(() => expect(api$.disconnect).toHaveBeenCalledWith(1, 1));
  });
});
