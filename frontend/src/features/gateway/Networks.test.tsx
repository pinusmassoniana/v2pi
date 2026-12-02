import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { settleConfirm } from "../../components/confirm";
import { ACCESS, CLIENT_NETWORKS, STATUS, clientNetwork, mockApi } from "../../test/fixtures";
import { renderApp } from "../../test/renderApp";
import { flipped, suggestedPrefix } from "./NetworksScreen";

afterEach(() => act(() => settleConfirm(false)));

const TWO = [...CLIENT_NETWORKS, clientNetwork({ id: 2, name: "IoT", accent: "g3", vlan_id: 3, iface: "eth0.3", segment_ip: "192.168.20.1" })];
const BRIEFS = TWO.map((n) => ({ id: n.id, name: n.name, accent: n.accent, vlan_id: n.vlan_id, state: "connected" as const,
  active_node_id: null, active_since: null, failover_enabled: true, xray_running: true }));

function open(path = "/gateway/networks") {
  const api$ = mockApi();
  api$.listNetworks.mockResolvedValue(TWO);
  api$.getStatus.mockResolvedValue({ ...STATUS, networks: BRIEFS });
  return { api$, ...renderApp(path) };
}

describe("access helpers", () => {
  it("flips one directed cell and the gateway flag", () => {
    expect(flipped(ACCESS, 2, "lan").rows).toEqual([[1, "lan"], [2, "lan"]]);
    expect(flipped(ACCESS, 1, "lan").rows).toEqual([]);
    expect(flipped(ACCESS, 2, "gateway").gateway).toEqual({ "1": true, "2": true });
    expect(suggestedPrefix(3)).toBe("192.168.20");
  });
});

describe("Gateway › Networks", () => {
  it("lists every network and writes one matrix cell", async () => {
    const { api$ } = open();
    const list = await screen.findByRole("region", { name: "Client networks" });
    await within(list).findByText("IoT");
    await userEvent.click(await screen.findByRole("button", { name: "IoT to home LAN: blocked" }));
    await waitFor(() => expect(api$.putAccess).toHaveBeenCalledWith({ rows: [[1, "lan"], [2, "lan"]], gateway: { "1": true } }));
    expect(await screen.findByRole("button", { name: "IoT to home LAN: allowed" })).toBeInTheDocument();
  });

  it("asks before closing a network's gateway access", async () => {
    const { api$ } = open();
    await userEvent.click(await screen.findByRole("button", { name: "Home to gateway: allowed" }));
    expect(await screen.findByText(/Close the gateway to Home\?/)).toBeInTheDocument();
    await act(() => settleConfirm(false));
    expect(api$.putAccess).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Home to gateway: allowed" }));
    await act(() => settleConfirm(true));
    await waitFor(() => expect(api$.putAccess).toHaveBeenCalledWith({ rows: [[1, "lan"]], gateway: { "1": false } }));
  });

  it("creates a network with the suggested addressing", async () => {
    const { api$ } = open();
    await userEvent.click(await screen.findByRole("button", { name: /Add network/ }));
    await userEvent.type(screen.getByLabelText("Name", { selector: "input" }), "Guests");
    await userEvent.click(screen.getByRole("button", { name: "Create network" }));
    await waitFor(() => expect(api$.createNetwork).toHaveBeenCalledWith(expect.objectContaining({
      name: "Guests", vlan_id: 4, segment_ip: "192.168.30.1", gateway_access: false, copy_from: null })));
  });

  it("deletes a network after asking, never network 1", async () => {
    const { api$ } = open("/gateway/networks/2");
    await userEvent.click(await screen.findByRole("button", { name: "Delete" }));
    await act(() => settleConfirm(true));
    await waitFor(() => expect(api$.deleteNetwork).toHaveBeenCalledWith(2));
  });

  it("network 1 cannot be deleted", async () => {
    open("/gateway/networks/1");
    expect(await screen.findByRole("button", { name: "Delete" })).toBeDisabled();
  });
});
