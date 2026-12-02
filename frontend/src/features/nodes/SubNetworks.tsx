import { useMutation, useQuery } from "@tanstack/react-query";
import type { SubNetwork, SubscriptionPatch, Subscription } from "../../api/client";
import { useApiWrite } from "../../api/invalidation";
import { queries } from "../../api/keys";
import { NetDot } from "../../components/data/NetDot";
import { Select } from "../../components/ui/Select";
import { Toggle } from "../../components/ui/Toggle";
import { notifyError } from "../../components/ui/Toaster";
import { cn } from "../../lib/cn";

/**
 * Fetch one subscription separately for each network: its own HWID (salted per network on the gateway) and its own
 * node list. Shown once there are several networks.
 * ponytail: per-network headers (User-Agent etc.) stay the subscription's own; the API takes them when needed.
 */
export function SubNetworks({ sub }: { sub: Subscription }) {
  const networks = useQuery(queries.status()).data?.networks ?? [];   // the shell polls status; this reads the cache
  const update = useApiWrite("updateSub");
  const save = useMutation({
    mutationFn: (patch: SubscriptionPatch) => update(sub.id, patch),
    onError: (error) => notifyError(error, `could not change ${sub.name}`),
  });
  if (networks.length < 2) return null;
  const split = !!sub.per_network;
  const cfg = (id: number): SubNetwork =>
    sub.networks?.find((n) => n.network_id === id) ?? { network_id: id, enabled: true, injection: null, fetch_via: "own", node_count: 0, last_error: "" };
  const saveRow = (row: SubNetwork, change: Partial<SubNetwork>) =>
    save.mutate({ networks: [{ network_id: row.network_id, enabled: row.enabled, fetch_via: row.fetch_via, injection: row.injection, ...change }] });

  return (
    <div className="flex flex-col gap-2 border-t border-line pt-2.5">
      <div className="flex items-center justify-between gap-3">
        <div className="min-w-0">
          <p className="text-sm font-semibold text-t1">Fetch separately for each network</p>
          <p className="text-caption text-t3">
            {split ? "Each network fetches with its own identity and gets its own node list." : "Off: one fetch, one node list shared by every network."}
          </p>
        </div>
        <Toggle label="Fetch separately for each network" checked={split} disabled={save.isPending} onCheckedChange={(on) => save.mutate({ per_network: on })} />
      </div>
      {split ? (
        <ul aria-label={`${sub.name} per network`} className="flex flex-col gap-1.5">
          {networks.map((n) => {
            const row = cfg(n.id);
            return (
              <li key={n.id} className={cn("flex flex-wrap items-center gap-2 rounded-xl border border-line bg-glass px-3 py-2", !row.enabled && "opacity-60")}>
                <NetDot accent={n.accent} />
                <span className="text-sm font-semibold text-t1">{n.name}</span>
                <span className="text-caption text-t3">{row.enabled ? `${row.node_count} nodes` : "not used here"}</span>
                {row.last_error ? <span className="truncate text-caption text-bad" title={row.last_error}>{row.last_error}</span> : null}
                <span className="ml-auto flex items-center gap-2">
                  {row.enabled ? (
                    <Select aria-label={`${n.name} fetches through`} value={row.fetch_via} disabled={save.isPending}
                      onChange={(e) => saveRow(row, { fetch_via: e.target.value as SubNetwork["fetch_via"] })}>
                      <option value="own">via its tunnel</option>
                      <option value="direct">direct</option>
                    </Select>
                  ) : null}
                  <Toggle label={`Use in ${n.name}`} checked={row.enabled} disabled={save.isPending} onCheckedChange={(on) => saveRow(row, { enabled: on })} />
                </span>
              </li>
            );
          })}
        </ul>
      ) : null}
    </div>
  );
}
