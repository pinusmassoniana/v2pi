import { partialMatchKey, useIsMutating, useQueryClient, type Mutation, type QueryClient, type QueryKey } from "@tanstack/react-query";
import { useCallback } from "react";
import { ApiError, SETTINGS_REAPPLY_KEYS, api, type Settings } from "./client";
import { keys } from "./keys";
import { t } from "../i18n";

const NODE_LIST = [keys.nodes, keys.nodeHealth, keys.profiles, keys.subs];
const CONNECTION = [keys.status, keys.nodes, keys.nodeHealth, keys.network];
const SUBSCRIPTION = [keys.subs, keys.nodes, keys.nodeHealth];
// refreshSub / refreshAllSubs can restart the active tunnel (subs/service.py:_restart_active ->
// apply_node -> apply_net) and give new nodes the subscription's default profile on merge
// (subs/reconcile.py: reconcile), so a refresh reaches further than a plain edit of the
// subscription row does.
const SUBSCRIPTION_REFRESH = [...SUBSCRIPTION, keys.status, keys.network, keys.profiles];
// Every profile write can end up re-applying the active node when it turns out to use the
// profile being changed (add can't; the other four can, conditionally — routes.py:
// set_default_profile:899, update_profile:918, delete_profile:954, apply_profile_active:938
// unconditionally). One group, one cheap extra GET on addProfile, no per-row special case.
const PROFILE = [keys.profiles, keys.nodes, keys.status, keys.network];
// Every remote-access write reaches reapply_active_node, either through _rw_apply (grants) or
// _rw_revoke -> _rw_revoke_apply (revocations) — routes.py:1783,2618.
const RW = [keys.rw, keys.status, keys.network];

/**
 * What each write changes, named after its api method. "all" invalidates every query: a restore
 * replaces the whole configuration. Preview / validate / preset / short-id reads are absent on
 * purpose — invalidating after them would overwrite the form their reply was staged into.
 *
 * Several groups reach further than their own resource because the backend re-applies the live
 * tunnel as a side effect (reapply_active_node -> apply_node -> apply_net, routes.py): see the
 * PROFILE, RW and SUBSCRIPTION_REFRESH comments above, plus putRouting/putSettings/resetSettings
 * below, which reapply unconditionally or conditionally on their own.
 */
const CLIENT_NETWORKS = [keys.networks, keys.access, keys.status, keys.network] as const;

export const INVALIDATES = {
  addNode: NODE_LIST, updateNode: NODE_LIST, deleteNode: NODE_LIST,
  importNodes: NODE_LIST, detachNodes: NODE_LIST, reorderNodes: NODE_LIST,
  apply: CONNECTION, disconnect: CONNECTION, connectBest: CONNECTION,
  rollback: CONNECTION, xrayStart: CONNECTION, xrayStop: CONNECTION,
  probeTcp: [keys.nodeHealth], probeHttp: [keys.nodeHealth], probeNode: [keys.nodeHealth],
  addSub: SUBSCRIPTION, updateSub: SUBSCRIPTION, deleteSub: SUBSCRIPTION,
  refreshSub: SUBSCRIPTION_REFRESH, refreshAllSubs: SUBSCRIPTION_REFRESH,
  addProfile: PROFILE, updateProfile: PROFILE, deleteProfile: PROFILE,
  setDefaultProfile: PROFILE, applyProfileActive: PROFILE,
  putRouting: [keys.routing, keys.status, keys.network],
  // routed_nets on the remote-access read derive from the segment (routes.py _rw_default_nets).
  putNetwork: [keys.network, keys.status, keys.rw],
  // Each re-provisions the host and re-applies every network's xray; status carries every network's brief.
  createNetwork: CLIENT_NETWORKS, patchNetwork: CLIENT_NETWORKS, deleteNetwork: CLIENT_NETWORKS, putAccess: CLIENT_NETWORKS,
  putRw: RW, addRwClient: RW, setRwClientEnabled: RW, deleteRwClient: RW,
  putSettings: [keys.settings, keys.status, keys.network],
  putFailoverOrder: [keys.failover],
  checkUpdates: [keys.diagnostics],
  // A question, not a change: it reads the live router and writes nothing.
  testRoute: [],
  // The same: a diagnosis measures one node and keeps nothing, so nothing is re-read after it.
  diagnoseNode: [],
  // A geo swap reloads xray, so the connection state and the routing screen both re-read.
  updateGeo: [keys.geo, keys.status, keys.routing],
  // Pinning re-renders dnsmasq and the ruleset, so the network card's lease view changes too.
  addReservation: [keys.reservations, keys.network],
  renameReservation: [keys.reservations],
  setReservationExceptions: [keys.reservations, keys.status],
  deleteReservation: [keys.reservations, keys.network],
  revertGeo: [keys.geo, keys.status, keys.routing],
  resetSettings: [keys.settings, keys.status, keys.network],
  createToken: [keys.tokens], deleteToken: [keys.tokens],
  // The rotation deletes every API token row (auth/service.py change_password): require_auth
  // short-circuits on a Bearer token and never consults the session epoch, so the tokens themselves
  // have to go. The list is on the same screen as the form — it must be re-read.
  changePassword: [keys.tokens],
  restore: "all",
  // The undo is a restore of the pre-restore snapshot, and replaces the configuration the same way.
  undoRestore: "all",
} satisfies Record<string, readonly QueryKey[] | "all">;

export type MutationName = keyof typeof INVALIDATES;

export async function invalidate(client: QueryClient, name: MutationName): Promise<void> {
  const targets: readonly QueryKey[] | "all" = INVALIDATES[name];
  if (targets === "all") {
    await client.invalidateQueries();
    return;
  }
  await Promise.all(targets.map((queryKey) => client.invalidateQueries({ queryKey })));
}

type Api = typeof api;

/**
 * The mutation key shared by every write that changes what carries the tunnel — connect / reload config (apply),
 * connect best, roll back, disconnect, xray-core start / stop — so each of their controls stays disabled while any
 * of them runs, and two never overlap.
 */
export const CONNECTION_WRITE = ["connection"] as const;

/** TCP or HTTP ping of a group (Servers) or of every node (⌘K): one sweep at a time; the variables say which kind. */
export const PING_KEY = ["nodes", "ping"] as const;

/** Test all (real) over a group's rows: one run at a time, however many screens show the button. */
export const TEST_ALL_KEY = ["nodes", "testAll"] as const;

/** A bulk assign, detach or delete over the selected nodes: one at a time. */
export const BULK_KEY = ["nodes", "bulk"] as const;

/** Refresh of one subscription or of all of them (Subscriptions, ⌘K): they block each other. */
export const SUBS_REFRESH_KEY = ["subs", "refresh"] as const;

/** A gateway settings write that re-applies nothing: one at a time, so a rollback or a re-read only ever reasons about one. */
export const SETTINGS_WRITE = ["settings-write"] as const;

/**
 * A settings write that re-applies the live tunnel: PUT /settings re-applies inside its own transaction whenever the
 * patch holds one of SETTINGS_REAPPLY_KEYS (routes.py _SETTINGS_CONFIG_KEYS), so it is a connection write too — its key
 * starts with CONNECTION_WRITE. The gateway DNS toggle and the tunneled subscription fetch save under it.
 */
export const SETTINGS_CONNECTION_WRITE = [...CONNECTION_WRITE, "settings"] as const;

/**
 * The mutation key a settings PATCH saves under: a connection write when the patch holds a re-apply key. A reset is
 * not a patch and must not be classified here — it carries no keys at all, so it would come back SETTINGS_WRITE:
 * use RESET_WRITE_KEY.
 */
export function settingsWriteKey(patch: Partial<Settings>): typeof SETTINGS_WRITE | typeof SETTINGS_CONNECTION_WRITE {
  return SETTINGS_REAPPLY_KEYS.some((key) => key in patch) ? SETTINGS_CONNECTION_WRITE : SETTINGS_WRITE;
}

/**
 * The mutation key a settings RESET saves under. `resetSettings` writes every re-apply key back to its default, so it
 * re-applies the live tunnel whatever the gateway currently holds — which is why `api.resetSettings` takes the
 * re-apply timeout unconditionally. It is always a connection write.
 */
export const RESET_WRITE_KEY = SETTINGS_CONNECTION_WRITE;

/**
 * Routing Save. It always re-applies the tunnel (put_routing -> reapply_active_node), so it is a connection write: its
 * key starts with CONNECTION_WRITE, and every filter on that key — useConnectionBusy, isConnectionBusy — counts it.
 */
export const ROUTING_WRITE = [...CONNECTION_WRITE, "routing"] as const;

/** A tuning-profile write that leaves the live tunnel alone: create, or update / delete of a profile the tunnel is not on. */
export const PROFILE_WRITE = ["profiles", "write"] as const;

/**
 * A tuning-profile write that moves the live tunnel: apply to the active node, make default, or update / delete of the
 * profile the tunnel runs on (`is_active`). A connection write too — its key starts with CONNECTION_WRITE.
 */
export const PROFILE_CONNECTION_WRITE = [...CONNECTION_WRITE, "profile"] as const;

/** Matches a mutation whose key starts with any of `keys` (TanStack's own partial key match). */
function writingAny(keys: readonly QueryKey[]) {
  return (mutation: Mutation<unknown, Error, unknown, unknown>) => {
    const key = mutation.options.mutationKey;
    return key !== undefined && keys.some((prefix) => partialMatchKey(key, prefix));
  };
}

/** A write under any of `keys` (each a key or a key prefix) is running. Every busy flag below is this. */
export function useWriting(...keys: readonly QueryKey[]): boolean {
  return useIsMutating({ predicate: writingAny(keys) }) > 0;
}

/**
 * A write under any of `keys` is running right now. For code that awaited something first (a confirmation): the busy
 * flag it rendered with may be out of date, so it checks again before starting its own write.
 */
export function isWriting(client: QueryClient, ...keys: readonly QueryKey[]): boolean {
  return client.isMutating({ predicate: writingAny(keys) }) > 0;
}

/** Apply to host (PUT /network): it re-provisions the host and re-syncs the net rules, so it is a connection write. */
export const NETWORK_WRITE = [...CONNECTION_WRITE, "network"] as const;

/** Every remote-access write: each re-applies, reloads or stops xray, so each is a connection write. */
export const RW_WRITE = [...CONNECTION_WRITE, "rw"] as const;

/**
 * A restore (POST /restore): it stops xray, installs the fail-closed guard and re-provisions the host, so it is a
 * connection write — every Connect control in the app waits while it runs, for up to three minutes.
 */
export const RESTORE_WRITE = [...CONNECTION_WRITE, "restore"] as const;

/** Creating or revoking an API token: one at a time. Neither moves the runtime, so this is not a connection write. */
export const TOKEN_WRITE = ["tokens", "write"] as const;

/** The password rotation: one at a time. It changes no setting and no runtime, so it is not a connection write. */
export const PASSWORD_WRITE = ["password"] as const;

/**
 * What a Gateway write that was refused (502) or never answered can have moved: a failed re-apply rolls the store back
 * but may reload the previous config, stop xray or assert the guard. useApiWrite invalidates only on success, so these
 * are invalidated explicitly.
 */
export const GATEWAY_REFUSED = [keys.network, keys.status, keys.rw] as const;

/** Re-read GATEWAY_REFUSED, plus any `extra` keys (the settings a gateway DNS flip wrote). */
export function invalidateRefused(client: QueryClient, ...extra: readonly QueryKey[]): Promise<unknown> {
  return Promise.all([...GATEWAY_REFUSED, ...extra].map((queryKey) => client.invalidateQueries({ queryKey })));
}

/** A connection write (CONNECTION_WRITE) is running. */
export function useConnectionBusy(): boolean {
  return useWriting(CONNECTION_WRITE);
}

/** Any tuning-profile write (PROFILE_WRITE or PROFILE_CONNECTION_WRITE) is running: the Anti-DPI screen's one busy flag. */
export function useProfileBusy(): boolean {
  return useWriting(PROFILE_WRITE, PROFILE_CONNECTION_WRITE);
}

/** Any tuning-profile write is running right now (for code that awaited a question first). */
export function isProfileBusy(client: QueryClient): boolean {
  return isWriting(client, PROFILE_WRITE, PROFILE_CONNECTION_WRITE);
}

/** Any settings write (SETTINGS_WRITE or SETTINGS_CONNECTION_WRITE) is running: one settings write at a time. */
export function useSettingsBusy(): boolean {
  return useWriting(SETTINGS_WRITE, SETTINGS_CONNECTION_WRITE);
}

/** Any settings write is running right now (for code that awaited a question first). */
export function isSettingsBusy(client: QueryClient): boolean {
  return isWriting(client, SETTINGS_WRITE, SETTINGS_CONNECTION_WRITE);
}

/** An API-token write (create or revoke) is running: one token write at a time. */
export function useTokenBusy(): boolean {
  return useWriting(TOKEN_WRITE);
}

/** An API-token write is running right now (for code that awaited a question first). */
export function isTokenBusy(client: QueryClient): boolean {
  return isWriting(client, TOKEN_WRITE);
}

/** The password rotation is running. */
export function usePasswordBusy(): boolean {
  return useWriting(PASSWORD_WRITE);
}

/** Said when another connection write started while a confirmation was open, so nothing was sent. */
export const CONNECTION_BUSY = t("Another connection change is still running. Try again when it finishes");

/** Said when another profile write started while a question was open, so nothing was sent. */
export const PROFILE_BUSY = t("Another profile change is still running. Try again when it finishes");

/** Said when another settings write started while a question was open, so nothing was sent. */
export const SETTINGS_BUSY = t("Another settings change is still running. Try again when it finishes");

/** Said when a token write started while a question was open, so nothing was sent. */
export const TOKEN_BUSY = t("Another token change is still running. Try again when it finishes");

/**
 * A 502 on a connection write: the write and its re-apply run in one store transaction (spec §13.2), so a failed
 * apply rolls the write back too — the gateway still holds what it had before the write was sent. Shared by Routing
 * (`useRoutingActions.ts`), the Anti-DPI profile editor (`ProfileEditor.tsx`) and the profile row actions
 * (`useProfileActions.ts`), so each shows this instead of the raw apply error; `outcome` names what did not happen
 * ("not applied", "default not changed", "not deleted").
 */
export function saveRefusedMessage(error: ApiError, outcome = t("not saved")): string {
  return t("{outcome}, but applying to the tunnel failed: {error}", { outcome, error: error.message });
}

/** A connection write is running right now (for code that awaited something first, as isWriting). */
export function isConnectionBusy(client: QueryClient): boolean {
  return isWriting(client, CONNECTION_WRITE);
}

/**
 * The api write `name`, bound to its invalidation: call it like `api[name]`; once it succeeds, the
 * queries it changes are invalidated. Refetching is started, not awaited, so a success message
 * does not wait for the screens to reload.
 */
export function useApiWrite<N extends MutationName>(name: N) {
  const queryClient = useQueryClient();
  return useCallback(
    async (...args: Parameters<Api[N]>): Promise<Awaited<ReturnType<Api[N]>>> => {
      const write = api[name] as (...params: Parameters<Api[N]>) => ReturnType<Api[N]>;
      const result = await write(...args);
      void invalidate(queryClient, name);
      return result;
    },
    [queryClient, name],
  );
}
