import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { toast } from "sonner";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, type Settings, type Status } from "../../api/client";
import { NETWORK_WRITE, SETTINGS_CONNECTION_WRITE, SETTINGS_WRITE } from "../../api/invalidation";
import { keys } from "../../api/keys";
import { settleConfirm } from "../../components/confirm";
import { FAILOVER_STATUS, SETTINGS, STATUS, holdWrite, mockApi } from "../../test/fixtures";
import { renderApp } from "../../test/renderApp";
import { setViewportWidth } from "../../test/viewport";
import { failoverLabel, healthState } from "./HealthStateStrip";

afterEach(() => act(() => settleConfirm(false)));

async function openHealth(options: { status?: Status; settings?: Partial<Settings>; phone?: boolean } = {}) {
  if (options.phone) setViewportWidth(390);
  const api$ = mockApi();
  api$.getStatus.mockResolvedValue(options.status ?? FAILOVER_STATUS);
  api$.getSettings.mockResolvedValue({ ...SETTINGS, ...options.settings });
  const view = renderApp("/tunnel/health");
  await screen.findByRole("region", { name: "Health checks" });
  return { api$, ...view };
}

const monitoring = () => screen.getByRole("region", { name: "Health checks" });
const failover = () => screen.getByRole("region", { name: "Auto-failover" });
const strip = () => screen.getByRole("region", { name: "Current state" });
const saveButton = () => screen.getByRole("button", { name: "Save" });

describe("Health & failover › state strip", () => {
  it("reads health, failover readiness, failovers in 24 h and the last switch from the status poll", async () => {
    await openHealth();
    await waitFor(() => expect(strip()).toHaveTextContent("Health checksOn"));
    expect(strip()).toHaveTextContent("Auto-failoverFailover ready4 eligible standby");
    expect(strip()).toHaveTextContent("Failovers · 24 h1");
    expect(strip()).toHaveTextContent("Last switch12 min ago");
  });

  it("checks off, no standby, never switched: failover names health checks as the reason", async () => {
    await openHealth({ status: { ...STATUS, health_enabled: false, failover_ready: false, eligible_standby_count: 0, failovers_24h: 0, last_failover_at: null } });
    await waitFor(() => expect(strip()).toHaveTextContent("Health checksOff"));
    expect(strip()).toHaveTextContent("Auto-failoverNeeds health checks0 eligible standby");
    expect(strip()).toHaveTextContent("Last switchnever");
  });

  it("health checks on but no standby reads No eligible standby", async () => {
    await openHealth({ status: { ...STATUS, failover_ready: false, eligible_standby_count: 0 } });
    await waitFor(() => expect(strip()).toHaveTextContent("Auto-failoverNo eligible standby0 eligible standby"));
  });

  it("failover switched off reads Off; an unreachable gateway reads unknown", async () => {
    const { api$, client } = await openHealth({ status: { ...FAILOVER_STATUS, failover_enabled: false } });
    await waitFor(() => expect(strip()).toHaveTextContent("Auto-failoverOff"));
    api$.getStatus.mockRejectedValue(new ApiError(0, "network error"));
    await act(() => client.refetchQueries({ queryKey: keys.status }));
    await waitFor(() => expect(strip()).toHaveTextContent("Health checksunknownAuto-failoverunknownFailovers · 24 hunknownLast switchunknown"));
  });
});

describe("failoverLabel", () => {
  const base = healthState({ ...STATUS });

  it("off beats every other reason", () => {
    expect(failoverLabel({ ...base, failoverEnabled: false, healthEnabled: false, failoverReady: true, standbys: 4 })).toBe("Off");
  });

  it("names health checks as the reason they are needed", () => {
    expect(failoverLabel({ ...base, failoverEnabled: true, healthEnabled: false, failoverReady: false, standbys: 4 })).toBe("Needs health checks");
  });

  it("reads ready once the backend says so", () => {
    expect(failoverLabel({ ...base, failoverEnabled: true, healthEnabled: true, failoverReady: true, standbys: 4 })).toBe("Failover ready");
  });

  it("otherwise blames the missing standby", () => {
    expect(failoverLabel({ ...base, failoverEnabled: true, healthEnabled: true, failoverReady: false, standbys: 0 })).toBe("No eligible standby");
  });
});

describe("Health & failover › form (G3, G4)", () => {
  it("shows the stored settings with the contract's words; Save is off until something changed", async () => {
    await openHealth();
    expect(within(monitoring()).getByRole("switch", { name: "Health checks" })).toHaveAttribute("aria-checked", "true");
    expect(monitoring()).toHaveTextContent("Watches whether the connected node really works. Auto-failover needs this on.");
    expect(monitoring()).toHaveTextContent("TCP + direct HTTPS across the whole pool");
    expect(within(monitoring()).getByLabelText("Server sweep interval")).toHaveValue(10);
    expect(within(monitoring()).getByLabelText("Active-server check interval")).toHaveValue(30);
    expect(within(monitoring()).getByLabelText("Probe URL")).toHaveValue("https://www.gstatic.com/generate_204");
    expect(monitoring()).toHaveTextContent("A real request through the connected server, on a separate xray, so the live connection is untouched. Auto-failover uses this check, not the sweep. Turning the sweep off keeps failover working.");
    expect(within(failover()).getByLabelText("Failed checks before switching")).toHaveValue(3);
    expect(within(failover()).getByRole("switch", { name: "Auto-failover" })).toHaveAttribute("aria-checked", "true");
    expect(within(failover()).getByLabelText("Minimum time between switches")).toHaveValue(300);
    expect(within(failover()).getByLabelText("Healthy time before switching back")).toHaveValue(20);
    expect(within(failover()).getByLabelText("Check standby nodes every")).toHaveValue(60);
    expect(within(failover()).getByLabelText("Standby nodes checked at once")).toHaveValue(3);
    expect(failover()).toHaveTextContent("A node that was just failed away from isn't picked again for 10 minutes.");
    expect(screen.getByText("Health and failover changes don't re-apply the tunnel.")).toBeInTheDocument();
    expect(saveButton()).toBeDisabled();
  });

  it("the failover order takes priority: the automatic pick is in use only while the order is empty", async () => {
    const { api$ } = await openHealth();
    const target = () => within(failover()).getByRole("group", { name: "Where failover switches to" });
    const step = (name: string) => within(target()).getByText(name).closest("li")!;
    await waitFor(() => expect(step("Healthiest server from all")).toHaveTextContent("in use"));
    expect(step("Your failover order")).not.toHaveTextContent("in use");
    expect(screen.getByRole("region", { name: "Failover order" })).toHaveTextContent("Takes priority over the automatic pick");

    api$.putFailoverOrder.mockResolvedValue({ order: [1, 2], ok_since: {}, active_node_id: null, active_on_list: false, nodes: [] });
    const order = screen.getByRole("region", { name: "Failover order" });
    await waitFor(() => expect(within(order).getByRole("button", { name: "Add nodes…" })).toBeEnabled());
    await userEvent.click(within(order).getByRole("button", { name: "Add nodes…" }));
    const sheet = await screen.findByRole("dialog", { name: "Add nodes" });
    await userEvent.click(within(sheet).getAllByRole("checkbox")[0]!);
    await userEvent.click(within(sheet).getByRole("button", { name: "Add (1)" }));
    await waitFor(() => expect(step("Your failover order")).toHaveTextContent("2 nodes, top to bottom · takes priority"));
    expect(step("Your failover order")).toHaveTextContent("in use");
    expect(step("Healthiest server from all")).not.toHaveTextContent("in use");
  });

  it("floors show under their fields and keep Save off", async () => {
    const { api$ } = await openHealth();
    const active = within(monitoring()).getByLabelText("Active-server check interval");
    await userEvent.clear(active);
    await userEvent.type(active, "5");
    expect(active).toHaveAccessibleDescription("seconds Active-server check interval must be ≥ 10 s");
    expect(saveButton()).toBeDisabled();
    await userEvent.clear(within(monitoring()).getByLabelText("Server sweep interval"));
    await userEvent.type(within(monitoring()).getByLabelText("Server sweep interval"), "0");
    expect(await within(monitoring()).findByText("Server sweep interval must be ≥ 1 min")).toBeInTheDocument();
    await userEvent.clear(within(failover()).getByLabelText("Failed checks before switching"));
    await userEvent.type(within(failover()).getByLabelText("Failed checks before switching"), "0");
    expect(await within(failover()).findByText("Failed checks before switching must be 1–1000")).toBeInTheDocument();
    await userEvent.clear(within(failover()).getByLabelText("Minimum time between switches"));
    expect(await within(failover()).findByText("Time between switches must be ≥ 0")).toBeInTheDocument();
    expect(api$.putSettings).not.toHaveBeenCalled();
  });

  it("saves only the settings that changed, in stored units, then reads as saved", async () => {
    const { api$ } = await openHealth();
    const success = vi.spyOn(toast, "success");
    await userEvent.clear(within(monitoring()).getByLabelText("Server sweep interval"));
    await userEvent.type(within(monitoring()).getByLabelText("Server sweep interval"), "30");
    await userEvent.clear(within(failover()).getByLabelText("Failed checks before switching"));
    await userEvent.type(within(failover()).getByLabelText("Failed checks before switching"), "4");
    expect(screen.getByText("● unsaved changes ·")).toBeInTheDocument();
    await userEvent.click(saveButton());
    await waitFor(() => expect(api$.putSettings).toHaveBeenCalledWith({ health_interval: 1800, health_hysteresis: 4 }));
    await waitFor(() => expect(success).toHaveBeenCalledWith("Health settings saved", { duration: 8000 }));
    await waitFor(() => expect(saveButton()).toBeDisabled());
    expect(within(monitoring()).getByLabelText("Server sweep interval")).toHaveValue(30);
    expect(screen.queryByText("● unsaved changes ·")).toBeNull();
  });

  it("with the master switch off the sweep is off-limits but keeps its values, and failover says it can never fire", async () => {
    const { api$ } = await openHealth();
    await userEvent.click(within(monitoring()).getByRole("switch", { name: "Health checks" }));
    expect(within(monitoring()).getByRole("switch", { name: "Server sweep" })).toBeDisabled();
    expect(within(monitoring()).getByLabelText("Server sweep interval")).toBeDisabled();
    expect(within(monitoring()).getByLabelText("Server sweep interval")).toHaveValue(10);
    expect(within(monitoring()).getByLabelText("Active-server check interval")).toBeDisabled();
    expect(failover()).toHaveTextContent("health checks are off, so failover can never fire");
    await userEvent.click(saveButton());
    await waitFor(() => expect(api$.putSettings).toHaveBeenCalledWith({ health_enabled: false }));
  });

  it("the sweep interval is off while the sweep is", async () => {
    await openHealth({ settings: { health_sweep_enabled: false } });
    expect(within(monitoring()).getByLabelText("Server sweep interval")).toBeDisabled();
    expect(within(monitoring()).getByLabelText("Active-server check interval")).toBeEnabled();
  });

  it("Save waits for any other settings write, and a failed save re-reads the settings and keeps the edits", async () => {
    const { api$, client } = await openHealth();
    const error = vi.spyOn(toast, "error");
    await userEvent.clear(within(failover()).getByLabelText("Minimum time between switches"));
    await userEvent.type(within(failover()).getByLabelText("Minimum time between switches"), "60");
    let release: () => void = () => {};
    const running = client.getMutationCache().build(client, { mutationKey: SETTINGS_WRITE, mutationFn: () => new Promise<void>((resolve) => { release = resolve; }) }).execute(undefined);
    await waitFor(() => expect(saveButton()).toBeDisabled());
    await act(async () => { release(); await running; });
    await waitFor(() => expect(saveButton()).toBeEnabled());

    api$.putSettings.mockRejectedValue(new ApiError(422, "failover_cooldown must be an integer"));
    const reads = api$.getSettings.mock.calls.length;
    await userEvent.click(saveButton());
    await waitFor(() => expect(error).toHaveBeenCalledWith("failover_cooldown must be an integer", { duration: 20000 }));
    await waitFor(() => expect(api$.getSettings.mock.calls.length).toBeGreaterThan(reads));
    expect(within(failover()).getByLabelText("Minimum time between switches")).toHaveValue(60);
  });

  it("Save also waits while a settings write that re-applies the tunnel runs (the gateway DNS switch)", async () => {
    const { client } = await openHealth();
    await userEvent.clear(within(failover()).getByLabelText("Minimum time between switches"));
    await userEvent.type(within(failover()).getByLabelText("Minimum time between switches"), "60");
    await waitFor(() => expect(saveButton()).toBeEnabled());
    const release = holdWrite(client, SETTINGS_CONNECTION_WRITE);
    await waitFor(() => expect(saveButton()).toBeDisabled());
    await release();
    await waitFor(() => expect(saveButton()).toBeEnabled());
  });

  it("Save waits for an Apply to host too: it holds the same lock on the gateway, for as long as three minutes", async () => {
    const { client } = await openHealth();
    await userEvent.clear(within(failover()).getByLabelText("Minimum time between switches"));
    await userEvent.type(within(failover()).getByLabelText("Minimum time between switches"), "60");
    await waitFor(() => expect(saveButton()).toBeEnabled());
    const release = holdWrite(client, NETWORK_WRITE);
    await waitFor(() => expect(saveButton()).toBeDisabled());
    await release();
    await waitFor(() => expect(saveButton()).toBeEnabled());
  });

  it("follows the gateway's settings where nothing was typed, and never sends back what it did not change", async () => {
    const { api$, client } = await openHealth();
    await userEvent.clear(within(failover()).getByLabelText("Minimum time between switches"));
    await userEvent.type(within(failover()).getByLabelText("Minimum time between switches"), "60");
    api$.getSettings.mockResolvedValue({ ...SETTINGS, health_hysteresis: 5 });
    await act(() => client.refetchQueries({ queryKey: keys.settings }));
    await waitFor(() => expect(within(failover()).getByLabelText("Failed checks before switching")).toHaveValue(5));
    expect(within(failover()).getByLabelText("Minimum time between switches")).toHaveValue(60);
    await userEvent.click(saveButton());
    await waitFor(() => expect(api$.putSettings).toHaveBeenCalledWith({ failover_cooldown: 60 }));
  });

  it("follows the gateway after a save, even for the field it just saved, and the next save sends only what changed since", async () => {
    const { api$, client } = await openHealth();
    await userEvent.clear(within(failover()).getByLabelText("Failed checks before switching"));
    await userEvent.type(within(failover()).getByLabelText("Failed checks before switching"), "4");
    await userEvent.click(saveButton());
    await waitFor(() => expect(api$.putSettings).toHaveBeenCalledWith({ health_hysteresis: 4 }));
    await waitFor(() => expect(within(failover()).getByLabelText("Failed checks before switching")).toHaveValue(4));
    // the gateway changes the field that was just saved, independently of this screen
    api$.getSettings.mockResolvedValue({ ...SETTINGS, health_hysteresis: 7 });
    await act(() => client.refetchQueries({ queryKey: keys.settings }));
    await waitFor(() => expect(within(failover()).getByLabelText("Failed checks before switching")).toHaveValue(7));
    await userEvent.clear(within(failover()).getByLabelText("Minimum time between switches"));
    await userEvent.type(within(failover()).getByLabelText("Minimum time between switches"), "60");
    await userEvent.click(saveButton());
    await waitFor(() => expect(api$.putSettings).toHaveBeenLastCalledWith({ failover_cooldown: 60 }));
  });

  it("keeps a value typed while the save that included other fields is still running", async () => {
    const { api$ } = await openHealth();
    await userEvent.clear(within(failover()).getByLabelText("Failed checks before switching"));
    await userEvent.type(within(failover()).getByLabelText("Failed checks before switching"), "4");
    let release: (saved: Settings) => void = () => {};
    api$.putSettings.mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
    // grab the button now: once the save starts, its own label changes to "Saving…"
    const button = saveButton();
    await userEvent.click(button);
    await waitFor(() => expect(button).toBeDisabled());
    // typed into another field while the save above is still in flight
    await userEvent.clear(within(failover()).getByLabelText("Minimum time between switches"));
    await userEvent.type(within(failover()).getByLabelText("Minimum time between switches"), "60");
    await act(async () => release({ ...SETTINGS, health_hysteresis: 4 }));
    await waitFor(() => expect(within(failover()).getByLabelText("Failed checks before switching")).toHaveValue(4));
    expect(within(failover()).getByLabelText("Minimum time between switches")).toHaveValue(60);
    await waitFor(() => expect(saveButton()).toBeEnabled());
    await userEvent.click(saveButton());
    await waitFor(() => expect(api$.putSettings).toHaveBeenLastCalledWith({ failover_cooldown: 60 }));
  });

  it("leaving with unsaved settings asks first", async () => {
    const { router } = await openHealth();
    await userEvent.click(within(failover()).getByRole("switch", { name: "Auto-failover" }));
    act(() => void router.navigate({ to: "/tunnel/routing" }));
    const ask = await screen.findByRole("dialog", { name: "Confirm" });
    expect(ask).toHaveTextContent("Discard unsaved changes and leave this screen?");
    await userEvent.click(within(ask).getByRole("button", { name: "Cancel" }));
    expect(router.state.location.pathname).toBe("/tunnel/health");
  });

  it("loading is a skeleton; a failed load is an error with Retry", async () => {
    const api$ = mockApi();
    api$.getSettings.mockRejectedValue(new ApiError(500, "boom"));
    renderApp("/tunnel/health");
    await screen.findByRole("region", { name: "Current state" });
    expect(document.querySelector("[aria-busy]")).not.toBeNull();
    expect(screen.queryByRole("region", { name: "Health checks" })).toBeNull();
    const error = await screen.findByRole("alert", {}, { timeout: 3000 });
    expect(error).toHaveTextContent("Health settings did not load");
    api$.getSettings.mockResolvedValue(SETTINGS);
    await userEvent.click(within(error).getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("region", { name: "Health checks" })).toBeInTheDocument();
  });

  it("on a phone the cards stack and Save sticks above the tab bar", async () => {
    await openHealth({ phone: true });
    expect(saveButton().parentElement).toHaveClass("max-md:sticky");
  });
});
